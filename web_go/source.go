package main

import (
	"encoding/json"
	"errors"
	"fmt"
	"math"
	"os"
	"sort"
	"sync"
	"time"
)

const (
	defaultAudioRate       = 12500
	defaultSampleRate      = 8000000
	defaultCenterHz        = 465125000
	defaultFFTBins         = 4096
	maxFrames              = 12000
	maxAudioChunks         = 400
	maxHistoryRows         = 1600
	maxChannelChunks       = 32000 // Approximately 29 s across 22 channels at 20 ms/chunk.
	maxConversationRecords = 16000
)

// Source is the seam between the HTTP/dashboard layer and each receiver.
// Synthetic/fixture sources and the FPGA DMA/IIO adapter publish through the
// same dashboard contract.
type Source interface {
	Summary() Snapshot
	Updates(after int64, since float64) ([]Frame, []Record, Timeline)
	History(before float64, limit int) ([]Frame, []Record, bool, Timeline)
	LiveAfter(after int64) ([]Chunk, int64)
	AudioAfter(after int64) []Chunk
	ChannelRecords(channel int) []Record
	FindRecord(id int64) (Record, bool)
	SetSquelch(float64) error
	Squelch() float64
}

type Frame struct {
	Seq  int64   `json:"seq"`
	Time float64 `json:"time"`
	Row  []byte  `json:"row"`
}

type Chunk struct {
	Seq int64  `json:"seq"`
	PCM []byte `json:"pcm"`
}

// ChannelChunk is a short signed-16LE mono segment from one hardware channel.
// Start is Unix time; samples are at Hub.AudioRate.
type ChannelChunk struct {
	Seq     int64
	Channel int
	Start   float64
	PCM     []byte
}

type Record struct {
	ID              int64    `json:"id"`
	Channel         int      `json:"channel"`
	Frequency       int64    `json:"frequency"`
	Start           float64  `json:"start"`
	End             *float64 `json:"end"`
	Path            string   `json:"path,omitempty"`
	AudioAvailable  bool     `json:"-"`
	audioWAVBacked  bool
	audioWasEvicted bool
}

type Timeline struct {
	Start        float64 `json:"start"`
	End          float64 `json:"end"`
	Live         bool    `json:"live"`
	CanLiveAudio bool    `json:"can_live_audio"`
}

type Snapshot struct {
	CenterHz             int64
	SampleRate           int
	AudioRate            int
	Archived             bool
	AlignmentApproximate bool
	SessionLabel         string
	Frames               []Frame
	Records              []Record
	Audio                []Chunk
	Timeline             Timeline
}

type Fixture struct {
	CenterHz     int64    `json:"center_hz"`
	SampleRate   int      `json:"sample_rate"`
	AudioRate    int      `json:"audio_rate"`
	Archived     bool     `json:"archived"`
	SessionLabel string   `json:"session_label"`
	Frames       []Frame  `json:"frames"`
	Records      []Record `json:"records"`
	Audio        []Chunk  `json:"audio"`
	Squelch      float64  `json:"squelch"`
}

// Hub is an in-memory, bounded timeline and a deterministic fixture target.
// Production source adapters may publish through the same Add* methods.
type Hub struct {
	mu                    sync.RWMutex
	cond                  *sync.Cond
	centerHz              int64
	sampleRate, audioRate int
	archived              bool
	alignmentApproximate  bool
	sessionLabel          string
	frames                []Frame
	frameHead             int // Oldest row when frames has reached maxFrames.
	records               []Record
	audio                 []Chunk
	channelAudio          [22][]ChannelChunk
	channelAudioHead      [22]int
	channelAudioCount     int
	squelch               float64
	closed                bool
	started               time.Time
	closeCh               chan struct{}
}

func NewHub() *Hub {
	h := &Hub{centerHz: defaultCenterHz, sampleRate: defaultSampleRate, audioRate: defaultAudioRate,
		squelch: -55, started: time.Now(), closeCh: make(chan struct{})}
	h.cond = sync.NewCond(&h.mu)
	return h
}

func LoadFixture(path string) (*Hub, error) {
	b, err := os.ReadFile(path)
	if err != nil {
		return nil, err
	}
	var f Fixture
	if err := json.Unmarshal(b, &f); err != nil {
		return nil, fmt.Errorf("decode fixture: %w", err)
	}
	h := NewHub()
	h.archived = f.Archived
	h.sessionLabel = f.SessionLabel
	if f.CenterHz != 0 {
		h.centerHz = f.CenterHz
	}
	if f.SampleRate != 0 {
		h.sampleRate = f.SampleRate
	}
	if f.AudioRate != 0 {
		h.audioRate = f.AudioRate
	}
	if f.Squelch != 0 {
		h.squelch = f.Squelch
	}
	for _, row := range f.Frames {
		if err := h.AddFrame(row); err != nil {
			return nil, err
		}
	}
	for _, rec := range f.Records {
		if err := h.AddRecord(rec); err != nil {
			return nil, err
		}
	}
	for _, chunk := range f.Audio {
		if err := h.AddAudio(chunk); err != nil {
			return nil, err
		}
	}
	return h, nil
}

func (h *Hub) AddFrame(frame Frame) error {
	if frame.Seq < 1 || !finite(frame.Time) || len(frame.Row) != defaultFFTBins {
		return errors.New("invalid frame: seq/time/4096-bin row required")
	}
	h.mu.Lock()
	defer h.mu.Unlock()
	copy := cloneFrame(frame)
	if len(h.frames) < maxFrames {
		h.frames = append(h.frames, copy)
	} else {
		// Once full, overwrite the oldest slot in-place instead of allocating
		// and copying 12,000 Frame headers on every 50 ms FFT update.
		h.frames[h.frameHead] = copy
		h.frameHead = (h.frameHead + 1) % maxFrames
	}
	return nil
}

// frameAtLocked returns a frame by chronological offset. The caller must hold
// h.mu for reading or writing. Before the ring fills, frameHead remains zero.
func (h *Hub) frameAtLocked(offset int) Frame {
	return h.frames[(h.frameHead+offset)%len(h.frames)]
}
func (h *Hub) AddRecord(r Record) error {
	if r.ID < 0 || r.Channel < 1 || r.Channel > 22 || !finite(r.Start) || (r.End != nil && (!finite(*r.End) || *r.End < r.Start)) {
		return errors.New("invalid conversation record")
	}
	// A path alone does not make a recording playable. Validate fixture/WAV
	// references once when the record enters the store; retained live PCM is
	// tracked separately and can later be invalidated by ring eviction.
	if r.Path != "" {
		r.audioWAVBacked = validWAVPath(r.Path)
		r.AudioAvailable = r.audioWAVBacked
	}
	h.mu.Lock()
	defer h.mu.Unlock()
	if !r.AudioAvailable && h.recordHasRetainedAudioLocked(r) {
		r.AudioAvailable = true
	}
	if n := len(h.records); n > 0 && h.records[n-1].Start > r.Start {
		h.records = append(h.records, r)
		sort.SliceStable(h.records, func(i, j int) bool { return h.records[i].Start < h.records[j].Start })
	} else {
		h.records = append(h.records, r)
	}
	if len(h.records) > maxConversationRecords {
		h.records = append([]Record(nil), h.records[len(h.records)-maxConversationRecords:]...)
	}
	return nil
}
func (h *Hub) EndRecord(id int64, end float64) {
	if !finite(end) {
		return
	}
	h.mu.Lock()
	defer h.mu.Unlock()
	for n := range h.records {
		if h.records[n].ID == id && h.records[n].End == nil && end >= h.records[n].Start {
			v := end
			h.records[n].End = &v
			return
		}
	}
}
func (h *Hub) AddAudio(c Chunk) error {
	if c.Seq < 1 || len(c.PCM) == 0 || len(c.PCM)%2 != 0 {
		return errors.New("invalid PCM chunk")
	}
	h.mu.Lock()
	defer h.mu.Unlock()
	h.audio = append(h.audio, Chunk{Seq: c.Seq, PCM: append([]byte(nil), c.PCM...)})
	if len(h.audio) > maxAudioChunks {
		h.audio = append([]Chunk(nil), h.audio[len(h.audio)-maxAudioChunks:]...)
	}
	h.cond.Broadcast()
	return nil
}

func (h *Hub) AddChannelAudio(c ChannelChunk) error {
	if c.Seq < 1 || c.Channel < 1 || c.Channel > 22 || !finite(c.Start) || len(c.PCM) == 0 || len(c.PCM)%2 != 0 || len(c.PCM) > frsDMASamplesPerChunk*2 {
		return errors.New("invalid channel PCM chunk")
	}
	h.mu.Lock()
	channel := c.Channel - 1
	bucket := h.channelAudio[channel]
	head := h.channelAudioHead[channel]
	if len(bucket) > head {
		last := bucket[len(bucket)-1]
		lastEnd := last.Start + float64(len(last.PCM)/2)/float64(h.audioRate)
		if c.Start < lastEnd {
			h.mu.Unlock()
			return errors.New("channel PCM chunks must be chronological and non-overlapping")
		}
	}
	h.channelAudio[channel] = append(bucket, ChannelChunk{Seq: c.Seq, Channel: c.Channel, Start: c.Start, PCM: append([]byte(nil), c.PCM...)})
	h.channelAudioCount++
	h.markRecordsAudioAvailableLocked(c)
	for h.channelAudioCount > maxChannelChunks {
		oldestChannel, oldestTime := -1, math.Inf(1)
		for n := range h.channelAudio {
			if h.channelAudioHead[n] >= len(h.channelAudio[n]) {
				continue
			}
			if start := h.channelAudio[n][h.channelAudioHead[n]].Start; start < oldestTime {
				oldestChannel, oldestTime = n, start
			}
		}
		if oldestChannel < 0 {
			break
		}
		chunks := h.channelAudio[oldestChannel]
		head := h.channelAudioHead[oldestChannel]
		h.markRecordsAudioEvictedLocked(chunks[head])
		chunks[head] = ChannelChunk{} // Release the expired PCM allocation.
		head++
		h.channelAudioHead[oldestChannel] = head
		h.channelAudioCount--
		if head == len(chunks) {
			h.channelAudio[oldestChannel] = nil
			h.channelAudioHead[oldestChannel] = 0
		} else if head > 1024 && head*2 >= len(chunks) {
			chunks = append([]ChannelChunk(nil), chunks[head:]...)
			h.channelAudio[oldestChannel] = chunks
			h.channelAudioHead[oldestChannel] = 0
		}
	}
	h.cond.Broadcast()
	h.mu.Unlock()
	return nil
}

func channelChunkEnd(c ChannelChunk, rate int) float64 {
	return c.Start + float64(len(c.PCM)/2)/float64(rate)
}

func recordsOverlapAudio(r Record, start, end float64) bool {
	return r.Start < end && (r.End == nil || *r.End > start)
}

func (h *Hub) recordHasRetainedAudioLocked(r Record) bool {
	chunks := h.channelAudio[r.Channel-1]
	for n := h.channelAudioHead[r.Channel-1]; n < len(chunks); n++ {
		c := chunks[n]
		if recordsOverlapAudio(r, c.Start, channelChunkEnd(c, h.audioRate)) {
			return true
		}
	}
	return false
}

func (h *Hub) markRecordsAudioAvailableLocked(c ChannelChunk) {
	end := channelChunkEnd(c, h.audioRate)
	for n := range h.records {
		r := &h.records[n]
		if r.Channel == c.Channel && !r.audioWasEvicted && recordsOverlapAudio(*r, c.Start, end) {
			r.AudioAvailable = true
		}
	}
}

func (h *Hub) markRecordsAudioEvictedLocked(c ChannelChunk) {
	end := channelChunkEnd(c, h.audioRate)
	for n := range h.records {
		r := &h.records[n]
		if r.Channel == c.Channel && !r.audioWAVBacked && recordsOverlapAudio(*r, c.Start, end) {
			r.audioWasEvicted = true
			r.AudioAvailable = false
		}
	}
}

// ChannelAudioBetween returns retained channel chunks overlapping [start,end).
func (h *Hub) ChannelAudioBetween(channel int, start, end float64) []ChannelChunk {
	if channel < 1 || channel > len(h.channelAudio) || !finite(start) || !finite(end) || end <= start {
		return nil
	}
	h.mu.RLock()
	defer h.mu.RUnlock()
	index := channel - 1
	chunks := h.channelAudio[index]
	head := h.channelAudioHead[index]
	chunks = chunks[head:]
	first := sort.Search(len(chunks), func(n int) bool {
		c := chunks[n]
		chunkEnd := c.Start + float64(len(c.PCM)/2)/float64(h.audioRate)
		return chunkEnd > start
	})
	out := make([]ChannelChunk, 0)
	for _, c := range chunks[first:] {
		if c.Start >= end {
			break
		}
		if c.Start < end {
			out = append(out, ChannelChunk{Seq: c.Seq, Channel: c.Channel, Start: c.Start, PCM: append([]byte(nil), c.PCM...)})
		}
	}
	return out
}
func (h *Hub) SetSquelch(v float64) error {
	if !finite(v) || v < -120 || v > 0 {
		return errors.New("squelch must be in [-120, 0]")
	}
	h.mu.Lock()
	h.squelch = v
	h.mu.Unlock()
	return nil
}
func (h *Hub) Squelch() float64 { h.mu.RLock(); defer h.mu.RUnlock(); return h.squelch }
func (h *Hub) Snapshot() Snapshot {
	h.mu.RLock()
	defer h.mu.RUnlock()
	frames := make([]Frame, len(h.frames))
	for i := range frames {
		frames[i] = cloneFrame(h.frameAtLocked(i))
	}
	records := make([]Record, len(h.records))
	copy(records, h.records)
	audio := make([]Chunk, len(h.audio))
	for i, v := range h.audio {
		audio[i] = Chunk{Seq: v.Seq, PCM: append([]byte(nil), v.PCM...)}
	}
	start, end := h.timelineBoundsLocked()
	return Snapshot{CenterHz: h.centerHz, SampleRate: h.sampleRate, AudioRate: h.audioRate, Archived: h.archived, AlignmentApproximate: h.alignmentApproximate, SessionLabel: h.sessionLabel,
		Frames: frames, Records: records, Audio: audio, Timeline: Timeline{Start: start, End: end, Live: !h.archived, CanLiveAudio: !h.archived}}
}

// Summary returns metadata and timeline bounds without copying retained rows.
func (h *Hub) Summary() Snapshot {
	h.mu.RLock()
	defer h.mu.RUnlock()
	start, end := h.timelineBoundsLocked()
	return Snapshot{CenterHz: h.centerHz, SampleRate: h.sampleRate, AudioRate: h.audioRate, AlignmentApproximate: h.alignmentApproximate, SessionLabel: h.sessionLabel,
		Archived: h.archived, Timeline: Timeline{Start: start, End: end, Live: !h.archived, CanLiveAudio: !h.archived}}
}

func (h *Hub) Updates(after int64, since float64) ([]Frame, []Record, Timeline) {
	h.mu.RLock()
	defer h.mu.RUnlock()
	selected := make([]Frame, 0, 800)
	for i := range h.frames {
		f := h.frameAtLocked(i)
		if f.Seq > after {
			selected = append(selected, f)
		}
	}
	maxRows := 100
	if after == 0 {
		maxRows = 800
	}
	if len(selected) > maxRows {
		selected = selected[len(selected)-maxRows:]
	}
	rowSince := since
	if after == 0 && len(selected) > 0 && selected[0].Time > rowSince {
		rowSince = selected[0].Time
	}
	records := make([]Record, 0)
	for _, rec := range h.records {
		if rec.End == nil || *rec.End >= rowSince {
			records = append(records, cloneRecord(rec))
		}
	}
	start, end := h.timelineBoundsLocked()
	return cloneFrames(selected), records, Timeline{Start: start, End: end, Live: !h.archived, CanLiveAudio: !h.archived}
}

func (h *Hub) History(before float64, limit int) ([]Frame, []Record, bool, Timeline) {
	h.mu.RLock()
	defer h.mu.RUnlock()
	selected := make([]Frame, 0)
	for i := range h.frames {
		f := h.frameAtLocked(i)
		if f.Time < before {
			selected = append(selected, f)
		}
	}
	if len(selected) > limit {
		selected = selected[len(selected)-limit:]
	}
	start, end := h.timelineBoundsLocked()
	timeline := Timeline{Start: start, End: end, Live: !h.archived, CanLiveAudio: !h.archived}
	if len(selected) == 0 {
		return nil, nil, false, timeline
	}
	floor := selected[0].Time
	records := make([]Record, 0)
	for _, rec := range h.records {
		re := before
		if rec.End != nil {
			re = *rec.End
		}
		if rec.Start <= before && re >= floor {
			records = append(records, cloneRecord(rec))
		}
	}
	return cloneFrames(selected), records, selected[0].Time > start+1e-6, timeline
}

func (h *Hub) LiveAfter(after int64) ([]Chunk, int64) {
	h.mu.RLock()
	defer h.mu.RUnlock()
	chunks := make([]Chunk, 0, 20)
	latest := int64(0)
	if len(h.audio) > 0 {
		latest = h.audio[len(h.audio)-1].Seq
	}
	for _, c := range h.audio {
		if c.Seq > after {
			chunks = append(chunks, Chunk{Seq: c.Seq, PCM: append([]byte(nil), c.PCM...)})
		}
	}
	if len(chunks) > 20 {
		chunks = chunks[len(chunks)-20:]
	}
	return chunks, latest
}

func (h *Hub) AudioAfter(after int64) []Chunk {
	h.mu.RLock()
	defer h.mu.RUnlock()
	out := make([]Chunk, 0, 5)
	for _, c := range h.audio {
		if c.Seq > after {
			out = append(out, Chunk{Seq: c.Seq, PCM: append([]byte(nil), c.PCM...)})
		}
	}
	return out
}

func (h *Hub) ChannelRecords(channel int) []Record {
	h.mu.RLock()
	defer h.mu.RUnlock()
	var out []Record
	for _, r := range h.records {
		if r.Channel == channel {
			out = append(out, cloneRecord(r))
		}
	}
	return out
}

func (h *Hub) FindRecord(id int64) (Record, bool) {
	h.mu.RLock()
	defer h.mu.RUnlock()
	for _, r := range h.records {
		if r.ID == id {
			return cloneRecord(r), true
		}
	}
	return Record{}, false
}
func (h *Hub) timelineBoundsLocked() (float64, float64) {
	if len(h.frames) > 0 {
		return h.frameAtLocked(0).Time, h.frameAtLocked(len(h.frames) - 1).Time
	}
	t := float64(h.started.UnixNano()) / 1e9
	return t, t
}
func (h *Hub) Close() {
	h.mu.Lock()
	if !h.closed {
		h.closed = true
		close(h.closeCh)
		h.cond.Broadcast()
	}
	h.mu.Unlock()
}

// StartSynthetic creates a low-cost, real-time dashboard fixture. It exercises
// the same source ingestion contract but is not a radio/DMA emulator.
func (h *Hub) StartSynthetic() {
	go func() {
		ticker := time.NewTicker(50 * time.Millisecond)
		audioTicker := time.NewTicker(20 * time.Millisecond)
		defer ticker.Stop()
		defer audioTicker.Stop()
		for {
			select {
			case <-h.closeCh:
				return
			case now := <-ticker.C:
				h.syntheticFrame(now)
			case now := <-audioTicker.C:
				h.syntheticAudio(now)
			}
		}
	}()
}

// StartFixtureReplay repeats the fixture's initial PCM ring as a deterministic
// live producer. It is opt-in so normal fixture API responses remain immutable.
func (h *Hub) StartFixtureReplay() {
	h.mu.RLock()
	seed := make([][]byte, len(h.audio))
	for i, c := range h.audio {
		seed[i] = append([]byte(nil), c.PCM...)
	}
	h.mu.RUnlock()
	if len(seed) == 0 {
		return
	}
	go func() {
		ticker := time.NewTicker(20 * time.Millisecond)
		defer ticker.Stop()
		i := 0
		for {
			select {
			case <-h.closeCh:
				return
			case <-ticker.C:
				h.mu.RLock()
				seq := int64(1)
				if n := len(h.audio); n > 0 {
					seq = h.audio[n-1].Seq + 1
				}
				h.mu.RUnlock()
				_ = h.AddAudio(Chunk{Seq: seq, PCM: seed[i%len(seed)]})
				i++
			}
		}
	}()
}
func (h *Hub) syntheticFrame(now time.Time) {
	seq := int64(1)
	h.mu.RLock()
	if n := len(h.frames); n > 0 {
		seq = h.frameAtLocked(n-1).Seq + 1
	}
	h.mu.RUnlock()
	row := make([]byte, defaultFFTBins)
	phase := float64(seq) * 0.17
	for i := range row {
		noise := int((math.Sin(float64(i)*.71+phase) + 1) * 4)
		row[i] = byte(20 + noise)
	}
	// Fixed narrow peaks on several channel locations create visible test bins.
	for _, bin := range []int{385, 566, 700, 1210, 1330, 1730, 2100, 2450, 2790, 3400} {
		if bin >= 0 && bin < len(row) {
			row[bin] = 210
			if bin > 0 {
				row[bin-1] = 120
			}
			if bin+1 < len(row) {
				row[bin+1] = 120
			}
		}
	}
	_ = h.AddFrame(Frame{Seq: seq, Time: float64(now.UnixNano()) / 1e9, Row: row})
}
func (h *Hub) syntheticAudio(now time.Time) {
	seq := int64(1)
	h.mu.RLock()
	if n := len(h.audio); n > 0 {
		seq = h.audio[n-1].Seq + 1
	}
	h.mu.RUnlock()
	pcm := make([]byte, h.audioRate/50*2)
	// Deterministic low-level tone, mostly silence to exercise live playback path.
	if (now.Unix()/4)%3 == 0 {
		for i := 0; i < len(pcm)/2; i++ {
			v := int16(1800 * math.Sin(2*math.Pi*440*float64(i)/float64(h.audioRate)))
			pcm[2*i] = byte(v)
			pcm[2*i+1] = byte(uint16(v) >> 8)
		}
	}
	_ = h.AddAudio(Chunk{Seq: seq, PCM: pcm})
}

func cloneFrame(f Frame) Frame {
	return Frame{Seq: f.Seq, Time: f.Time, Row: append([]byte(nil), f.Row...)}
}
func cloneFrames(frames []Frame) []Frame {
	out := make([]Frame, len(frames))
	for i, f := range frames {
		out[i] = cloneFrame(f)
	}
	return out
}
func cloneRecord(r Record) Record {
	if r.End != nil {
		v := *r.End
		r.End = &v
	}
	return r
}
func finite(v float64) bool { return !math.IsNaN(v) && !math.IsInf(v, 0) }
