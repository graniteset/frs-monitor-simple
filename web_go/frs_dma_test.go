package main

import (
	"bytes"
	"encoding/binary"
	"encoding/json"
	"io"
	"math"
	"os"
	"path/filepath"
	"testing"
	"time"
)

func packedTestWord(a, b FRSRecord) []byte {
	w := uint64(2) << 62
	w |= uint64(uint16(a.Sample)) | uint64(a.Channel)<<16
	w |= (uint64(uint16(b.Sample)) | uint64(b.Channel)<<16) << 21
	out := make([]byte, 8)
	binary.LittleEndian.PutUint64(out, w)
	return out
}

func TestDecodeFRSDMAWord(t *testing.T) {
	// Fixed cross-language ABI vector, written as bytes rather than produced by
	// packedTestWord so the test can catch a shared encoder/decoder bit-order bug.
	// RTL word: {count=2, reserved=0, rec1={22,32767}, rec0={3,-12345}}.
	golden := []byte{0xc7, 0xcf, 0xe3, 0xff, 0xcf, 0x02, 0x00, 0x80}
	if encoded := packedTestWord(FRSRecord{Channel: 3, Sample: -12345}, FRSRecord{Channel: 22, Sample: 32767}); !bytes.Equal(encoded, golden) {
		t.Fatalf("test encoder bytes=% x want ABI golden=% x", encoded, golden)
	}
	got, err := DecodeFRSDMAWord(golden)
	if err != nil {
		t.Fatal(err)
	}
	if got[0] != (FRSRecord{Channel: 3, Sample: -12345}) || got[1] != (FRSRecord{Channel: 22, Sample: 32767}) {
		t.Fatalf("decoded %#v", got)
	}
	for name, data := range map[string][]byte{
		"short": {1, 2, 3},
		"count": func() []byte {
			b := packedTestWord(FRSRecord{Channel: 1}, FRSRecord{Channel: 2})
			binary.LittleEndian.PutUint64(b, binary.LittleEndian.Uint64(b)&^(uint64(3)<<62))
			return b
		}(),
		"reserved": func() []byte {
			b := packedTestWord(FRSRecord{Channel: 1}, FRSRecord{Channel: 2})
			binary.LittleEndian.PutUint64(b, binary.LittleEndian.Uint64(b)|(1<<42))
			return b
		}(),
		"tag": packedTestWord(FRSRecord{Channel: 0}, FRSRecord{Channel: 2}),
	} {
		t.Run(name, func(t *testing.T) {
			if _, err := DecodeFRSDMAWord(data); err == nil {
				t.Fatal("expected malformed word rejection")
			}
		})
	}
}

func TestFRSDMAIngestProducesTaggedAudioActivityAndMix(t *testing.T) {
	h := NewHub()
	var stream bytes.Buffer
	// Interleave all 22 channels at equal per-channel rates. Only channel 3
	// carries a tone; this is independent record-level fixture data, not RTL output.
	for sample := 0; sample < frsDMASamplesPerChunk; sample++ {
		for ch := 1; ch <= 22; ch += 2 {
			a := int16(0)
			if ch == 3 {
				a = 2400
			}
			b := int16(0)
			if ch+1 == 3 {
				b = 2400
			}
			stream.Write(packedTestWord(FRSRecord{Channel: ch, Sample: a}, FRSRecord{Channel: ch + 1, Sample: b}))
		}
	}
	if err := NewFRSDMAIngestor(h).Ingest(&stream); err != nil {
		t.Fatal(err)
	}
	snap := h.Snapshot()
	if len(snap.Frames) != 1 || len(snap.Audio) != 1 || len(snap.Records) != 1 {
		t.Fatalf("frames/audio/records=%d/%d/%d", len(snap.Frames), len(snap.Audio), len(snap.Records))
	}
	if snap.SessionLabel != "FPGA audio activity (not RF spectrum)" {
		t.Fatalf("misleading mode label %q", snap.SessionLabel)
	}
	if snap.CenterHz != defaultCenterHz || snap.SampleRate != frsReceiverSampleRate {
		t.Fatalf("FRS receiver profile center/rate=%d/%d want %d/%d", snap.CenterHz, snap.SampleRate, defaultCenterHz, frsReceiverSampleRate)
	}
	r := snap.Records[0]
	if r.Channel != 3 || r.End == nil {
		t.Fatalf("record %#v", r)
	}
	bin := int(math.Round(float64(r.Frequency-(snap.CenterHz-int64(snap.SampleRate/2))) * float64(defaultFFTBins) / float64(snap.SampleRate)))
	if snap.Frames[0].Row[bin] < 90 {
		t.Fatalf("channel 3 activity marker=%d", snap.Frames[0].Row[bin])
	}
	if len(h.ChannelAudioBetween(3, r.Start, *r.End+0.02)) != 1 || len(h.ChannelAudioBetween(4, r.Start, *r.End+0.02)) != 0 {
		t.Fatal("gated per-channel audio retention does not match active channels")
	}
	if got := int16(binary.LittleEndian.Uint16(snap.Audio[0].PCM)); got != 2400 {
		t.Fatalf("mixed first sample=%d", got)
	}
	server, err := NewServer(h, "dma-test")
	if err != nil {
		t.Fatal(err)
	}
	updates := request(t, server.Handler(), "GET", "/api/updates?after=0&since=0&token=dma-test")
	if updates.Code != 200 || !bytes.Contains(updates.Body.Bytes(), []byte(`"channel":3`)) {
		t.Fatalf("dashboard activity response status=%d body=%s", updates.Code, updates.Body.String())
	}
	live := request(t, server.Handler(), "GET", "/api/live?after=0&token=dma-test")
	if live.Code != 200 || !bytes.Contains(live.Body.Bytes(), []byte(`"latest":1`)) {
		t.Fatalf("live audio response status=%d body=%s", live.Code, live.Body.String())
	}
	channelPCM := server.renderPCM(3, r.Start, frsDMASamplesPerChunk, defaultAudioRate, h.ChannelRecords(3), h.ChannelAudioBetween(3, r.Start, r.Start+0.02))
	if got := int16(binary.LittleEndian.Uint16(channelPCM)); got != 2400 {
		t.Fatalf("channel playback sample=%d", got)
	}
}

func TestFRSDMAStoresOnlyOpenAudioAndRecoversAfterSilentGap(t *testing.T) {
	h := NewHub()
	defer h.Close()
	anchor := time.Unix(1_700_000_100, 0)
	ingestor := NewFRSDMAIngestorAt(h, anchor, false)
	var stream bytes.Buffer
	appendSample := func(channel3 int16) {
		for channel := 1; channel <= 22; channel += 2 {
			a, b := int16(0), int16(0)
			if channel == 3 {
				a = channel3
			}
			if channel+1 == 3 {
				b = channel3
			}
			stream.Write(packedTestWord(FRSRecord{Channel: channel, Sample: a}, FRSRecord{Channel: channel + 1, Sample: b}))
		}
	}
	appendChunk := func(level int16) {
		for sample := 0; sample < frsDMASamplesPerChunk; sample++ {
			appendSample(level)
		}
	}
	for range 3 {
		appendChunk(2400)
	}
	for range 16 { // 200 ms gate hold, then a longer closed-gate gap.
		appendChunk(0)
	}
	for range 3 {
		appendChunk(2400)
	}
	if err := ingestor.Ingest(&stream); err != nil {
		t.Fatal(err)
	}

	base := float64(anchor.UnixNano()) / 1e9
	all := h.ChannelAudioBetween(3, base, base+1)
	// Three voiced chunks, ten 20 ms hang-time chunks, and three recovered
	// voiced chunks. Closed-gate silence is not retained.
	if len(all) != 16 {
		t.Fatalf("retained channel-3 chunks=%d, want 16 gated-open chunks", len(all))
	}
	if len(h.ChannelAudioBetween(2, base, base+1)) != 0 {
		t.Fatal("inactive channel unexpectedly retained audio")
	}
	if len(h.ChannelAudioBetween(3, base+0.26, base+0.38)) != 0 {
		t.Fatal("closed-gate gap was retained")
	}
	if len(all[0].PCM) != frsDMASamplesPerChunk*2 || int16(binary.LittleEndian.Uint16(all[0].PCM)) != 2400 {
		t.Fatal("initial gated speech chunk was not retained intact")
	}
	if len(all[len(all)-1].PCM) != frsDMASamplesPerChunk*2 || int16(binary.LittleEndian.Uint16(all[len(all)-1].PCM)) != 2400 {
		t.Fatal("audio did not recover after the silent gap")
	}

	server, err := NewServer(h, "gate-test")
	if err != nil {
		t.Fatal(err)
	}
	gapStart := base + 0.26
	gapChunks := h.ChannelAudioBetween(3, gapStart, gapStart+0.12)
	gapPCM := server.renderPCM(3, gapStart, 1500, defaultAudioRate, h.ChannelRecords(3), gapChunks)
	for n, value := range gapPCM {
		if value != 0 {
			t.Fatalf("rendered closed-gate gap has nonzero byte at offset %d", n)
		}
	}
	recoveryStart := base + 0.38
	recovered := h.ChannelAudioBetween(3, recoveryStart, recoveryStart+0.02)
	if len(recovered) != 1 || int16(binary.LittleEndian.Uint16(recovered[0].PCM)) != 2400 {
		t.Fatal("playback lookup did not recover the later speech chunk")
	}
	if len(h.channelAudio[2])-h.channelAudioHead[2] != h.channelAudioCount || h.channelAudioCount != 16 {
		t.Fatalf("global retained count=%d channel-3 active count=%d", h.channelAudioCount, len(h.channelAudio[2])-h.channelAudioHead[2])
	}
}

func TestChannelAudioLookupIsPerChannelAndGloballyBounded(t *testing.T) {
	h := NewHub()
	defer h.Close()
	const perChannel = maxChannelChunks/2 + 17
	base := float64(time.Unix(1_700_000_200, 0).UnixNano()) / 1e9
	step := 2 / float64(defaultAudioRate) // Leave non-overlapping single-sample chunks.
	pcm := []byte{0x34, 0x12}
	for n := 0; n < perChannel; n++ {
		start := base + float64(n)*step
		if err := h.AddChannelAudio(ChannelChunk{Seq: int64(2*n + 1), Channel: 1, Start: start, PCM: pcm}); err != nil {
			t.Fatal(err)
		}
		if err := h.AddChannelAudio(ChannelChunk{Seq: int64(2*n + 2), Channel: 2, Start: start, PCM: pcm}); err != nil {
			t.Fatal(err)
		}
	}
	if h.channelAudioCount != maxChannelChunks {
		t.Fatalf("retained chunks=%d, want global cap %d", h.channelAudioCount, maxChannelChunks)
	}
	activeCount := 0
	for channel := range h.channelAudio {
		activeCount += len(h.channelAudio[channel]) - h.channelAudioHead[channel]
	}
	if activeCount != maxChannelChunks {
		t.Fatalf("active per-channel chunks sum=%d, want global cap %d", activeCount, maxChannelChunks)
	}
	windowStart := base + float64(perChannel-5)*step
	got := h.ChannelAudioBetween(2, windowStart, windowStart+5*step)
	if len(got) != 5 {
		t.Fatalf("per-channel indexed lookup returned %d chunks, want 5", len(got))
	}
	for n, chunk := range got {
		if chunk.Channel != 2 || chunk.Seq != int64(2*(perChannel-5+n)+2) {
			t.Fatalf("lookup chunk %d is channel=%d seq=%d", n, chunk.Channel, chunk.Seq)
		}
	}
}

func TestRecordPlaybackAvailabilityTracksPCMAndValidWAV(t *testing.T) {
	h := NewHub()
	defer h.Close()
	base := float64(time.Unix(1_700_000_300, 0).UnixNano()) / 1e9
	chunk := []byte{0x34, 0x12}
	if err := h.AddChannelAudio(ChannelChunk{Seq: 1, Channel: 1, Start: base, PCM: chunk}); err != nil {
		t.Fatal(err)
	}
	end := base + 1/float64(defaultAudioRate)
	if err := h.AddRecord(Record{ID: 1, Channel: 1, Start: base, End: &end}); err != nil {
		t.Fatal(err)
	}
	wavPath := filepath.Join(t.TempDir(), "fixture.wav")
	if err := os.WriteFile(wavPath, wavBytes(chunk, defaultAudioRate), 0600); err != nil {
		t.Fatal(err)
	}
	if err := h.AddRecord(Record{ID: 2, Channel: 1, Start: base, End: &end, Path: wavPath}); err != nil {
		t.Fatal(err)
	}
	if err := h.AddRecord(Record{ID: 3, Channel: 2, Start: base, End: &end, Path: filepath.Join(t.TempDir(), "missing.wav")}); err != nil {
		t.Fatal(err)
	}
	if rec, _ := h.FindRecord(1); !rec.AudioAvailable {
		t.Fatal("retained PCM-backed conversation was not marked playable")
	}
	if rec, _ := h.FindRecord(2); !rec.AudioAvailable {
		t.Fatal("valid WAV-backed fixture was not marked playable")
	}
	if rec, _ := h.FindRecord(3); rec.AudioAvailable {
		t.Fatal("non-empty but missing WAV path was incorrectly marked playable")
	}

	step := 2 / float64(defaultAudioRate)
	for n := 1; n <= maxChannelChunks; n++ {
		if err := h.AddChannelAudio(ChannelChunk{Seq: int64(n + 1), Channel: 1, Start: base + float64(n)*step, PCM: chunk}); err != nil {
			t.Fatalf("append chunk %d: %v", n, err)
		}
	}
	if h.channelAudioCount != maxChannelChunks {
		t.Fatalf("retained chunk count=%d want bounded cap %d", h.channelAudioCount, maxChannelChunks)
	}
	if rec, _ := h.FindRecord(1); rec.AudioAvailable {
		t.Fatal("PCM-backed conversation remained playable after its backing PCM was evicted")
	}
	if rec, _ := h.FindRecord(2); !rec.AudioAvailable {
		t.Fatal("valid WAV-backed fixture became unavailable when unrelated RAM PCM was evicted")
	}
	if rec, _ := h.FindRecord(3); rec.AudioAvailable {
		t.Fatal("invalid WAV path was later treated as playable without retained PCM")
	}
	server, err := NewServer(h, "availability-test")
	if err != nil {
		t.Fatal(err)
	}
	response := request(t, server.Handler(), "GET", "/api/updates?after=0&since=0&token=availability-test")
	var payload struct {
		Records []struct {
			ID             int64 `json:"id"`
			AudioAvailable bool  `json:"audio_available"`
		} `json:"records"`
	}
	if response.Code != 200 || json.Unmarshal(response.Body.Bytes(), &payload) != nil {
		t.Fatalf("availability API response status=%d body=%s", response.Code, response.Body.String())
	}
	for _, rec := range payload.Records {
		if rec.ID == 1 && rec.AudioAvailable {
			t.Fatal("API advertised an evicted conversation as playable")
		}
		if rec.ID == 2 && !rec.AudioAvailable {
			t.Fatal("API hid a valid WAV-backed fixture after RAM eviction")
		}
	}
}

func TestConversationMetadataIsBoundedAndNewestFirst(t *testing.T) {
	h := NewHub()
	defer h.Close()
	for n := 0; n <= maxConversationRecords; n++ {
		end := float64(n) + .5
		if err := h.AddRecord(Record{ID: int64(n), Channel: 1, Start: float64(n), End: &end}); err != nil {
			t.Fatalf("add record %d: %v", n, err)
		}
	}
	records := h.ChannelRecords(1)
	if len(records) != maxConversationRecords {
		t.Fatalf("retained records=%d want cap %d", len(records), maxConversationRecords)
	}
	if records[0].ID != 1 || records[0].Start != 1 || records[len(records)-1].ID != maxConversationRecords {
		t.Fatalf("metadata cap did not retain newest chronological records: first=%#v last=%#v", records[0], records[len(records)-1])
	}
}

func TestFRSDMARejectsTruncatedCapture(t *testing.T) {
	h := NewHub()
	err := NewFRSDMAIngestor(h).Ingest(bytes.NewReader([]byte{1, 2, 3}))
	if err == nil || err == io.EOF {
		t.Fatalf("truncated word error=%v", err)
	}
}

func TestFRSDMAPartialFinalFrameEndsAtActualSampleTime(t *testing.T) {
	h := NewHub()
	const samples = frsDMASamplesPerChunk + 37
	var stream bytes.Buffer
	for n := 0; n < samples; n++ {
		for ch := 1; ch <= 22; ch += 2 {
			a, b := int16(0), int16(0)
			if ch == 3 {
				a = 2400
			}
			if ch+1 == 3 {
				b = 2400
			}
			stream.Write(packedTestWord(FRSRecord{Channel: ch, Sample: a}, FRSRecord{Channel: ch + 1, Sample: b}))
		}
	}
	if err := NewFRSDMAIngestor(h).Ingest(&stream); err != nil {
		t.Fatal(err)
	}
	snap := h.Snapshot()
	if len(snap.Frames) != 2 || len(snap.Records) != 1 || snap.Records[0].End == nil {
		t.Fatalf("frames/records=%d/%#v", len(snap.Frames), snap.Records)
	}
	gotDuration := *snap.Records[0].End - snap.Records[0].Start
	wantDuration := float64(samples) / float64(defaultAudioRate)
	if math.Abs(gotDuration-wantDuration) > 1e-6 {
		t.Fatalf("record duration=%0.8f want %0.8f", gotDuration, wantDuration)
	}
}

func TestAudioRMSGateUsesHysteresisAndHold(t *testing.T) {
	var gate audioRMSGate
	if gate.Update(99, 100, 1.00) {
		t.Fatal("opened below selected RMS floor")
	}
	if !gate.Update(100, 100, 1.02) {
		t.Fatal("did not open at floor")
	}
	if !gate.Update(72, 100, 1.04) {
		t.Fatal("closed inside 3 dB hysteresis band")
	}
	if !gate.Update(60, 100, 1.06) {
		t.Fatal("closed before 200 ms hold")
	}
	if !gate.Update(60, 100, 1.24) {
		t.Fatal("closed before hold duration elapsed")
	}
	if gate.Update(60, 100, 1.261) {
		t.Fatal("did not close after 200 ms below close threshold")
	}
	if !gate.Update(120, 100, 1.28) {
		t.Fatal("failed to reopen above floor")
	}
}
