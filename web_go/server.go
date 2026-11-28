package main

import (
	"crypto/rand"
	_ "embed"
	"encoding/base64"
	"encoding/binary"
	"encoding/json"
	"errors"
	"io"
	"log"
	"math"
	"net/http"
	"net/url"
	"os"
	"strconv"
	"strings"
	"time"
)

//go:embed static/dashboard.html
var dashboardHTML string

type Server struct {
	source *Hub
	token  string
	rawIQ  *RawIQCapture
}

func NewServer(source *Hub, token string, rawIQCapture ...*RawIQCapture) (*Server, error) {
	if source == nil {
		return nil, errors.New("source is required")
	}
	if len(rawIQCapture) > 1 {
		return nil, errors.New("at most one raw-IQ capture may be configured")
	}
	if token == "" {
		b := make([]byte, 24)
		if _, err := rand.Read(b); err != nil {
			return nil, err
		}
		token = base64.RawURLEncoding.EncodeToString(b)
	} else if len(token) > 128 || strings.Trim(token, "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789_-") != "" {
		return nil, errors.New("token must contain only URL-safe characters")
	}
	s := &Server{source: source, token: token}
	if len(rawIQCapture) == 1 {
		s.rawIQ = rawIQCapture[0]
	}
	return s, nil
}
func (s *Server) Handler() http.Handler {
	mux := http.NewServeMux()
	mux.HandleFunc("/", s.root)
	mux.HandleFunc("/api/updates", s.updates)
	mux.HandleFunc("/api/history", s.history)
	mux.HandleFunc("/api/live", s.live)
	mux.HandleFunc("/api/live-stream", s.liveStream)
	mux.HandleFunc("/api/channel-stream", s.channelStream)
	mux.HandleFunc("/api/recording", s.recording)
	mux.HandleFunc("/api/squelch", s.squelch)
	if s.rawIQ != nil {
		mux.HandleFunc("/api/raw-iq", s.rawIQDownload)
	}
	return securityHeaders(mux)
}
func securityHeaders(next http.Handler) http.Handler {
	return http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		w.Header().Set("X-Content-Type-Options", "nosniff")
		next.ServeHTTP(w, r)
	})
}
func (s *Server) authorized(w http.ResponseWriter, r *http.Request) bool {
	if r.URL.Query().Get("token") != s.token {
		writeBytes(w, http.StatusForbidden, "text/plain", []byte("Invalid dashboard token"))
		return false
	}
	return true
}
func (s *Server) root(w http.ResponseWriter, r *http.Request) {
	if r.Method != http.MethodGet {
		methodNotAllowed(w)
		return
	}
	if !s.authorized(w, r) {
		return
	}
	if r.URL.Path != "/" {
		writeBytes(w, http.StatusNotFound, "text/plain", []byte("Not found"))
		return
	}
	snap := s.source.Summary()
	label, _ := json.Marshal(snap.SessionLabel)
	body := strings.NewReplacer("__TOKEN__", s.token, "__CENTER__", strconv.FormatInt(snap.CenterHz, 10), "__RATE__", strconv.Itoa(snap.SampleRate), "__AUDIO_RATE__", strconv.Itoa(snap.AudioRate), "__ARCHIVED__", strconv.FormatBool(snap.Archived), "__ALIGNMENT_APPROXIMATE__", strconv.FormatBool(snap.AlignmentApproximate), "__SESSION_LABEL__", string(label)).Replace(dashboardHTML)
	writeBytes(w, http.StatusOK, "text/html; charset=utf-8", []byte(body))
}
func (s *Server) updates(w http.ResponseWriter, r *http.Request) {
	if r.Method != http.MethodGet {
		methodNotAllowed(w)
		return
	}
	if !s.authorized(w, r) {
		return
	}
	q := r.URL.Query()
	after, e1 := parseInt(q, "after", 0)
	since, e2 := parseFloat(q, "since", 0)
	if e1 != nil || e2 != nil || after < 0 {
		writeBytes(w, 400, "text/plain", []byte("Invalid history cursor"))
		return
	}
	framesData, recordsData, timeline := s.source.Updates(after, since)
	frames := make([][]any, 0, len(framesData))
	records := make([]map[string]any, 0, len(recordsData))
	for _, f := range framesData {
		frames = append(frames, []any{f.Seq, f.Time, base64.StdEncoding.EncodeToString(f.Row)})
	}
	for _, rec := range recordsData {
		records = append(records, publicRecord(rec))
	}
	writeJSON(w, 200, map[string]any{"frames": frames, "records": records, "timeline": timeline})
}
func (s *Server) history(w http.ResponseWriter, r *http.Request) {
	if r.Method != http.MethodGet {
		methodNotAllowed(w)
		return
	}
	if !s.authorized(w, r) {
		return
	}
	q := r.URL.Query()
	before, e1 := parseFloatRequired(q, "before")
	limit, e2 := parseInt(q, "limit", 900)
	if e1 != nil || e2 != nil || limit < 1 || limit > 1600 {
		writeBytes(w, 400, "text/plain", []byte("Invalid history window"))
		return
	}
	selected, recordsData, more, timeline := s.source.History(before, int(limit))
	frames := make([][]any, 0, len(selected))
	records := make([]map[string]any, 0, len(recordsData))
	for _, f := range selected {
		frames = append(frames, []any{f.Seq, f.Time, base64.StdEncoding.EncodeToString(f.Row)})
	}
	for _, rec := range recordsData {
		records = append(records, publicRecord(rec))
	}
	writeJSON(w, 200, map[string]any{"frames": frames, "records": records, "more_before": more, "timeline": timeline})
}
func (s *Server) live(w http.ResponseWriter, r *http.Request) {
	if r.Method != http.MethodGet {
		methodNotAllowed(w)
		return
	}
	if !s.authorized(w, r) {
		return
	}
	after, err := parseInt(r.URL.Query(), "after", 0)
	if err != nil || after < 0 {
		writeBytes(w, 400, "text/plain", []byte("Invalid audio cursor"))
		return
	}
	data, latest := s.source.LiveAfter(after)
	chunks := make([][]any, 0, len(data))
	for _, c := range data {
		chunks = append(chunks, []any{c.Seq, base64.StdEncoding.EncodeToString(c.PCM)})
	}
	writeJSON(w, 200, map[string]any{"chunks": chunks, "latest": latest})
}
func (s *Server) liveStream(w http.ResponseWriter, r *http.Request) {
	if r.Method != http.MethodGet {
		methodNotAllowed(w)
		return
	}
	if !s.authorized(w, r) {
		return
	}
	w.Header().Set("Content-Type", "application/octet-stream")
	w.Header().Set("Cache-Control", "no-store")
	w.Header().Set("Connection", "close")
	audioRate := s.source.Summary().AudioRate
	w.Header().Set("X-Audio-Chunk-Bytes", strconv.Itoa(audioRate/50*2))
	w.WriteHeader(200)
	flusher, _ := w.(http.Flusher)
	seq := int64(0)
	if _, latest := s.source.LiveAfter(0); latest > 0 {
		seq = latest
	}
	pending := make([][]byte, 0, 5)
	for {
		if r.Context().Err() != nil {
			return
		}
		for _, c := range s.source.AudioAfter(seq) {
			seq = c.Seq
			pending = append(pending, c.PCM)
		}
		for len(pending) >= 5 {
			for _, pcm := range pending[:5] {
				if _, err := w.Write(pcm); err != nil {
					return
				}
			}
			pending = pending[5:]
			if flusher != nil {
				flusher.Flush()
			}
		}
		select {
		case <-r.Context().Done():
			return
		case <-s.source.closeCh:
			return
		case <-time.After(50 * time.Millisecond):
		}
	}
}
func (s *Server) channelStream(w http.ResponseWriter, r *http.Request) {
	if r.Method != http.MethodGet {
		methodNotAllowed(w)
		return
	}
	if !s.authorized(w, r) {
		return
	}
	q := r.URL.Query()
	channel, e1 := parseInt(q, "channel", 0)
	start, e2 := parseFloatRequired(q, "start")
	if e1 != nil || e2 != nil || channel < 1 || channel > 22 {
		writeBytes(w, 400, "text/plain", []byte("Invalid channel timeline"))
		return
	}
	w.Header().Set("Content-Type", "application/octet-stream")
	w.Header().Set("Cache-Control", "no-store")
	w.Header().Set("Connection", "close")
	audioRate := s.source.Summary().AudioRate
	w.Header().Set("X-Audio-Chunk-Bytes", strconv.Itoa(audioRate/10*2))
	w.WriteHeader(200)
	flusher, _ := w.(http.Flusher)
	origin := time.Now()
	segment := 0
	for {
		snap := s.source.Summary()
		timeline := start + float64(segment)*.1
		if snap.Archived && timeline > snap.Timeline.End {
			return
		}
		pcm := s.renderPCM(int(channel), timeline, snap.AudioRate/10, snap.AudioRate, s.source.ChannelRecords(int(channel)), s.source.ChannelAudioBetween(int(channel), timeline, timeline+0.1))
		if _, err := w.Write(pcm); err != nil {
			return
		}
		if flusher != nil {
			flusher.Flush()
		}
		segment++
		delay := origin.Add(time.Duration(segment) * 100 * time.Millisecond).Sub(time.Now())
		if delay > 0 {
			timer := time.NewTimer(delay)
			select {
			case <-r.Context().Done():
				timer.Stop()
				return
			case <-s.source.closeCh:
				timer.Stop()
				return
			case <-timer.C:
			}
		}
	}
}
func (s *Server) recording(w http.ResponseWriter, r *http.Request) {
	if r.Method != http.MethodGet {
		methodNotAllowed(w)
		return
	}
	if !s.authorized(w, r) {
		return
	}
	q := r.URL.Query()
	id, e1 := parseInt(q, "id", -1)
	offset, e2 := parseFloat(q, "offset", 0)
	if e1 != nil || e2 != nil || id < 0 || offset < 0 {
		writeBytes(w, 400, "text/plain", []byte("Invalid recording request"))
		return
	}
	rec, found := s.source.FindRecord(id)
	if !found || !rec.AudioAvailable || rec.Path == "" {
		writeBytes(w, 404, "text/plain", []byte("Recording unavailable"))
		return
	}
	if rec.End == nil {
		writeBytes(w, 409, "text/plain", []byte("Recording still active"))
		return
	}
	f, err := os.Open(rec.Path)
	if err != nil {
		writeBytes(w, 404, "text/plain", []byte("Recording unavailable"))
		return
	}
	defer f.Close()
	stat, err := f.Stat()
	if err != nil {
		writeBytes(w, 404, "text/plain", []byte("Recording unavailable"))
		return
	}
	info, err := inspectWAV(f, stat.Size())
	if err != nil {
		writeBytes(w, 404, "text/plain", []byte("Recording unavailable"))
		return
	}
	totalFrames := info.dataSize / 2
	frameOffset := totalFrames
	requestedOffset := math.RoundToEven(offset * float64(info.rate))
	if requestedOffset < float64(totalFrames) {
		frameOffset = int64(requestedOffset)
	}
	remainingBytes := (totalFrames - frameOffset) * 2
	// A RIFF/WAVE response has a 32-bit size field. Valid input RIFF files
	// already satisfy this, but keep the output invariant explicit.
	if remainingBytes < 0 || remainingBytes > int64(^uint32(0))-36 {
		writeBytes(w, 416, "text/plain", []byte("Recording is too large for RIFF/WAVE"))
		return
	}
	header := wavHeader(uint32(remainingBytes), info.rate)
	w.Header().Set("Content-Type", "audio/wav")
	w.Header().Set("Content-Length", strconv.FormatInt(int64(len(header))+remainingBytes, 10))
	w.Header().Set("Cache-Control", "no-store")
	w.WriteHeader(http.StatusOK)
	_, _ = w.Write(header)
	if remainingBytes > 0 {
		_, _ = io.CopyN(w, io.NewSectionReader(f, info.dataOffset+frameOffset*2, remainingBytes), remainingBytes)
	}
}

func (s *Server) rawIQDownload(w http.ResponseWriter, r *http.Request) {
	if r.Method != http.MethodGet {
		methodNotAllowed(w)
		return
	}
	if !s.authorized(w, r) {
		return
	}
	snapshot, err := s.rawIQ.Snapshot()
	if err != nil {
		log.Printf("raw-IQ download snapshot failed: %v", err)
		writeBytes(w, http.StatusInternalServerError, "text/plain", []byte("Raw-IQ capture is unavailable"))
		return
	}
	f, err := os.Open(snapshot.Path)
	if err != nil {
		log.Printf("raw-IQ download open failed: %v", err)
		writeBytes(w, http.StatusInternalServerError, "text/plain", []byte("Raw-IQ capture is unavailable"))
		return
	}
	defer f.Close()
	info, err := f.Stat()
	if err != nil || info.Size() < snapshot.Bytes {
		log.Printf("raw-IQ download file changed or shortened: expected at least %d bytes: %v", snapshot.Bytes, err)
		writeBytes(w, http.StatusInternalServerError, "text/plain", []byte("Raw-IQ capture changed during download setup"))
		return
	}
	state := "capturing"
	if snapshot.Closed {
		state = "stopped"
	}
	if snapshot.LimitReached {
		state = "limit-reached"
	}
	if snapshot.PersistenceError != "" {
		state = "persistence-error"
	}
	w.Header().Set("Content-Type", "application/octet-stream")
	w.Header().Set("Content-Disposition", `attachment; filename="raw-iq-s16le-iq.bin"`)
	w.Header().Set("Content-Length", strconv.FormatInt(snapshot.Bytes, 10))
	w.Header().Set("Cache-Control", "no-store")
	w.Header().Set("X-IQ-Sample-Format", rawIQCaptureSampleFormat)
	w.Header().Set("X-IQ-Sample-Rate-Hz", snapshot.sampleRateHeader())
	w.Header().Set("X-IQ-Center-Frequency-Hz", snapshot.centerHeader())
	w.Header().Set("X-IQ-Full-Scale", snapshot.fullScaleHeader())
	w.Header().Set("X-IQ-Capture-Max-Bytes", strconv.FormatInt(snapshot.MaxBytes, 10))
	w.Header().Set("X-IQ-Capture-State", state)
	w.Header().Set("X-IQ-Capture-Limit-Reached", strconv.FormatBool(snapshot.LimitReached))
	w.Header().Set("X-IQ-Capture-Trailing-Bytes-Discarded", strconv.Itoa(snapshot.TailDiscarded))
	w.Header().Set("X-IQ-Capture-Pending-Tail-Bytes", strconv.Itoa(snapshot.PendingTail))
	w.Header().Set("X-IQ-Capture-Error", snapshot.PersistenceError)
	w.WriteHeader(http.StatusOK)
	if snapshot.Bytes > 0 {
		if _, err := io.CopyN(w, io.NewSectionReader(f, 0, snapshot.Bytes), snapshot.Bytes); err != nil {
			log.Printf("raw-IQ download stream ended early: %v", err)
		}
	}
}

func (s *Server) squelch(w http.ResponseWriter, r *http.Request) {
	if r.Method != http.MethodPost {
		methodNotAllowed(w)
		return
	}
	if !s.authorized(w, r) {
		return
	}
	value, err := parseFloatRequired(r.URL.Query(), "value")
	if err != nil || value < -120 || value > 0 {
		writeBytes(w, 400, "text/plain", []byte("Invalid squelch threshold"))
		return
	}
	if s.source.Summary().Archived {
		writeBytes(w, 409, "text/plain", []byte("Saved session is read-only"))
		return
	}
	if err := s.source.SetSquelch(value); err != nil {
		writeBytes(w, 400, "text/plain", []byte("Invalid squelch threshold"))
		return
	}
	writeBytes(w, 204, "text/plain", nil)
}

func (s *Server) renderPCM(channel int, start float64, n, rate int, records []Record, captured ...[]ChannelChunk) []byte {
	out := make([]byte, n*2)
	if rate < 8000 || rate > 48000 {
		return out
	}
	end := start + float64(n)/float64(rate)
	for _, r := range records {
		rend := end
		if r.End != nil {
			rend = *r.End
		}
		a := math.Max(start, r.Start)
		b := math.Min(end, rend)
		if r.Channel != channel || b <= a || r.Path == "" {
			continue
		}
		f, err := os.Open(r.Path)
		if err != nil {
			continue
		}
		stat, err := f.Stat()
		if err != nil {
			f.Close()
			continue
		}
		info, err := inspectWAV(f, stat.Size())
		if err != nil {
			f.Close()
			continue
		}
		first := max(0, int(math.RoundToEven((a-start)*float64(rate))))
		last := min(n, int(math.RoundToEven((b-start)*float64(rate))))
		if last <= first {
			f.Close()
			continue
		}
		firstPos := (start + float64(first)/float64(rate) - r.Start) * float64(info.rate)
		lastPos := (start + float64(last-1)/float64(rate) - r.Start) * float64(info.rate)
		windowFirst := int64(math.Floor(math.Min(firstPos, lastPos)))
		if windowFirst < 0 {
			windowFirst = 0
		}
		windowEnd := int64(math.Floor(math.Max(firstPos, lastPos))) + 2 // Include interpolation's high sample.
		totalFrames := info.dataSize / 2
		if windowEnd > totalFrames {
			windowEnd = totalFrames
		}
		if windowEnd < windowFirst {
			windowEnd = windowFirst
		}
		data, err := readWAVRangeAt(f, info, windowFirst, windowEnd-windowFirst)
		f.Close()
		if err != nil {
			continue
		}
		for dst := first; dst < last; dst++ {
			srcPos := (start + float64(dst)/float64(rate) - r.Start) * float64(info.rate)
			lo := int(math.Floor(srcPos))
			hi := lo + 1
			if lo < 0 {
				lo = 0
			}
			if int64(hi) >= totalFrames {
				hi = lo
			}
			if int64(lo) >= totalFrames {
				continue
			}
			localLo, localHi := int64(lo)-windowFirst, int64(hi)-windowFirst
			if localLo < 0 || localHi < 0 || localLo*2+1 >= int64(len(data)) || localHi*2+1 >= int64(len(data)) {
				continue
			}
			v0 := float64(int16(binary.LittleEndian.Uint16(data[localLo*2:])))
			v1 := float64(int16(binary.LittleEndian.Uint16(data[localHi*2:])))
			v := int16(math.RoundToEven(v0 + (v1-v0)*(srcPos-float64(lo))))
			binary.LittleEndian.PutUint16(out[dst*2:], uint16(v))
		}
	}
	// Live FPGA DMA audio is retained in timestamped channel chunks instead of
	// WAV files. Overlay it on any archived recordings for the requested window.
	for _, group := range captured {
		for _, c := range group {
			first := max(0, int(math.Floor((c.Start-start)*float64(rate))))
			last := min(n, int(math.Ceil((c.Start+float64(len(c.PCM)/2)/float64(rate)-start)*float64(rate))))
			for dst := first; dst < last; dst++ {
				src := int(math.RoundToEven((start + float64(dst)/float64(rate) - c.Start) * float64(rate)))
				if src < 0 || src*2+1 >= len(c.PCM) {
					continue
				}
				v := int16(binary.LittleEndian.Uint16(c.PCM[src*2:]))
				binary.LittleEndian.PutUint16(out[dst*2:], uint16(v))
			}
		}
	}
	return out
}

func publicRecord(r Record) map[string]any {
	return map[string]any{"id": r.ID, "channel": r.Channel, "frequency": r.Frequency, "start": r.Start, "end": r.End, "audio_available": r.AudioAvailable}
}
func writeBytes(w http.ResponseWriter, status int, content string, b []byte) {
	w.Header().Set("Content-Type", content)
	w.Header().Set("Content-Length", strconv.Itoa(len(b)))
	w.Header().Set("Cache-Control", "no-store")
	w.WriteHeader(status)
	if len(b) > 0 {
		_, _ = w.Write(b)
	}
}
func writeJSON(w http.ResponseWriter, status int, v any) {
	b, err := json.Marshal(v)
	if err != nil {
		writeBytes(w, 500, "text/plain", []byte("JSON encoding error"))
		return
	}
	writeBytes(w, status, "application/json", b)
}
func methodNotAllowed(w http.ResponseWriter) {
	writeBytes(w, 405, "text/plain", []byte("Method not allowed"))
}
func parseInt(q url.Values, key string, def int64) (int64, error) {
	v := q.Get(key)
	if v == "" {
		return def, nil
	}
	return strconv.ParseInt(v, 10, 64)
}
func parseFloat(q url.Values, key string, def float64) (float64, error) {
	v := q.Get(key)
	if v == "" {
		return def, nil
	}
	f, e := strconv.ParseFloat(v, 64)
	if !finite(f) {
		return 0, errors.New("non-finite number")
	}
	return f, e
}
func parseFloatRequired(q url.Values, key string) (float64, error) {
	v := q.Get(key)
	if v == "" {
		return 0, errors.New("missing value")
	}
	return parseFloat(q, key, 0)
}

type wavInfo struct {
	dataOffset int64
	dataSize   int64
	rate       int
}

// inspectWAV validates the complete declared RIFF chunk area, but reads only
// chunk headers and the small fmt payload. Playback callers can then range-read
// just the samples they need rather than loading an entire session WAV.
func inspectWAV(r io.ReaderAt, fileSize int64) (wavInfo, error) {
	var out wavInfo
	var header [12]byte
	if fileSize < int64(len(header)) || readAtExactly(r, header[:], 0) != nil || string(header[:4]) != "RIFF" || string(header[8:12]) != "WAVE" {
		return out, errors.New("invalid WAV header")
	}
	riffEnd := int64(binary.LittleEndian.Uint32(header[4:8])) + 8
	if riffEnd < int64(len(header)) || riffEnd > fileSize {
		return out, errors.New("invalid RIFF bounds")
	}
	fmtFound, dataFound := false, false
	for off := int64(12); off < riffEnd; {
		if riffEnd-off < 8 {
			return out, errors.New("truncated WAV chunk header")
		}
		var chunk [8]byte
		if err := readAtExactly(r, chunk[:], off); err != nil {
			return out, errors.New("truncated WAV chunk header")
		}
		chunkSize := int64(binary.LittleEndian.Uint32(chunk[4:8]))
		payload := off + 8
		if chunkSize > riffEnd-payload {
			return out, errors.New("WAV chunk exceeds RIFF bounds")
		}
		chunkEnd := payload + chunkSize
		paddedEnd := chunkEnd + (chunkSize & 1)
		if paddedEnd > riffEnd {
			return out, errors.New("missing WAV odd-byte chunk padding")
		}
		switch string(chunk[:4]) {
		case "fmt ":
			if chunkSize < 16 {
				return out, errors.New("short WAV fmt chunk")
			}
			var format [16]byte
			if err := readAtExactly(r, format[:], payload); err != nil {
				return out, errors.New("truncated WAV fmt chunk")
			}
			formatTag := binary.LittleEndian.Uint16(format[0:2])
			channels := binary.LittleEndian.Uint16(format[2:4])
			rate := binary.LittleEndian.Uint32(format[4:8])
			byteRate := binary.LittleEndian.Uint32(format[8:12])
			blockAlign := binary.LittleEndian.Uint16(format[12:14])
			bits := binary.LittleEndian.Uint16(format[14:16])
			if formatTag != 1 || channels != 1 || rate < 8000 || rate > 48000 || byteRate != rate*2 || blockAlign != 2 || bits != 16 {
				return out, errors.New("unsupported WAV format")
			}
			out.rate = int(rate)
			fmtFound = true
		case "data":
			if dataFound || chunkSize == 0 || chunkSize&1 != 0 {
				return out, errors.New("invalid or odd-aligned WAV data chunk")
			}
			out.dataOffset = payload
			out.dataSize = chunkSize
			dataFound = true
		}
		off = paddedEnd
	}
	if !fmtFound || !dataFound {
		return wavInfo{}, errors.New("WAV requires fmt and non-empty data chunks")
	}
	return out, nil
}

func readAtExactly(r io.ReaderAt, b []byte, off int64) error {
	n, err := r.ReadAt(b, off)
	if n != len(b) {
		if err == nil {
			err = io.ErrUnexpectedEOF
		}
		return err
	}
	return nil
}

// readWAVRangeAt returns at most count mono signed-16 PCM frames beginning at
// first. Its memory and disk work are proportional to the requested interval.
func readWAVRangeAt(r io.ReaderAt, info wavInfo, first, count int64) ([]byte, error) {
	if first < 0 || count < 0 {
		return nil, errors.New("invalid WAV sample range")
	}
	frames := info.dataSize / 2
	if first >= frames || count == 0 {
		return []byte{}, nil
	}
	if count > frames-first {
		count = frames - first
	}
	maxInt := int64(^uint(0) >> 1)
	if count > maxInt/2 {
		return nil, errors.New("WAV sample range is too large")
	}
	b := make([]byte, int(count*2))
	if err := readAtExactly(r, b, info.dataOffset+first*2); err != nil {
		return nil, err
	}
	return b, nil
}

// readWAV is retained for small test/fixture callers. Runtime playback uses
// readWAVRangeAt and never allocates the full WAV payload for each poll.
func readWAV(path string) ([]byte, int, error) {
	f, err := os.Open(path)
	if err != nil {
		return nil, 0, err
	}
	defer f.Close()
	stat, err := f.Stat()
	if err != nil {
		return nil, 0, err
	}
	info, err := inspectWAV(f, stat.Size())
	if err != nil {
		return nil, 0, err
	}
	pcm, err := readWAVRangeAt(f, info, 0, info.dataSize/2)
	return pcm, info.rate, err
}

// validWAVPath checks only the RIFF/WAVE structure and format header. It skips
// audio data rather than loading potentially long fixture recordings into RAM
// just to decide whether a conversation marker can be played.
func validWAVPath(path string) bool {
	f, err := os.Open(path)
	if err != nil {
		return false
	}
	defer f.Close()
	info, err := f.Stat()
	if err != nil {
		return false
	}
	_, err = inspectWAV(f, info.Size())
	return err == nil
}

func wavBytes(pcm []byte, rate int) []byte {
	b := make([]byte, 44+len(pcm))
	copy(b, wavHeader(uint32(len(pcm)), rate))
	copy(b[44:], pcm)
	return b
}

func wavHeader(dataBytes uint32, rate int) []byte {
	b := make([]byte, 44)
	copy(b[0:4], "RIFF")
	binary.LittleEndian.PutUint32(b[4:8], 36+dataBytes)
	copy(b[8:16], "WAVEfmt ")
	binary.LittleEndian.PutUint32(b[16:20], 16)
	binary.LittleEndian.PutUint16(b[20:22], 1)
	binary.LittleEndian.PutUint16(b[22:24], 1)
	binary.LittleEndian.PutUint32(b[24:28], uint32(rate))
	binary.LittleEndian.PutUint32(b[28:32], uint32(rate*2))
	binary.LittleEndian.PutUint16(b[32:34], 2)
	binary.LittleEndian.PutUint16(b[34:36], 16)
	copy(b[36:40], "data")
	binary.LittleEndian.PutUint32(b[40:44], dataBytes)
	return b
}
