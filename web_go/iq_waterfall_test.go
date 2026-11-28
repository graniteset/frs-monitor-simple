package main

import (
	"bytes"
	"encoding/binary"
	"math"
	"math/rand"
	"strconv"
	"testing"
	"time"
)

func iqTestConfig() IQWaterfallConfig {
	cfg := DefaultIQWaterfallConfig()
	cfg.HopSamples = cfg.SampleRate / 50
	cfg.FullScale = 32768 // Exercise full signed-int16 samples in the test stream.
	return cfg
}

func encodeIQTone(samples, sampleRate int, bin int, amplitude int16, noise int, seed int64) []byte {
	out := make([]byte, samples*4)
	rng := rand.New(rand.NewSource(seed))
	for n := 0; n < samples; n++ {
		phase := 2 * math.Pi * float64(bin*n%iqWaterfallWindow) / iqWaterfallWindow
		i := int(math.Round(float64(amplitude) * math.Cos(phase)))
		q := int(math.Round(float64(amplitude) * math.Sin(phase)))
		if noise != 0 {
			i += rng.Intn(2*noise+1) - noise
			q += rng.Intn(2*noise+1) - noise
		}
		binary.LittleEndian.PutUint16(out[n*4:], uint16(int16(i)))
		binary.LittleEndian.PutUint16(out[n*4+2:], uint16(int16(q)))
	}
	return out
}

func encodeIQToneBurst(samples, start, length, bin int, amplitude int16) []byte {
	out := make([]byte, samples*4)
	end := start + length
	if start < 0 || length < 0 || end > samples {
		panic("invalid IQ burst bounds")
	}
	for n := start; n < end; n++ {
		phase := 2 * math.Pi * float64(bin*n%iqWaterfallWindow) / iqWaterfallWindow
		i := int16(math.Round(float64(amplitude) * math.Cos(phase)))
		q := int16(math.Round(float64(amplitude) * math.Sin(phase)))
		binary.LittleEndian.PutUint16(out[n*4:], uint16(i))
		binary.LittleEndian.PutUint16(out[n*4+2:], uint16(q))
	}
	return out
}

func peakBin(row []byte) (int, byte) {
	peakAt, peak := 0, byte(0)
	for n, v := range row {
		if v > peak {
			peakAt, peak = n, v
		}
	}
	return peakAt, peak
}

func TestIQWaterfallDefaultFRSProfileMapsInBandTones(t *testing.T) {
	for channel := 1; channel <= len(frsChannelHz); channel++ {
		t.Run(strconv.Itoa(channel), func(t *testing.T) {
			cfg := DefaultIQWaterfallConfig()
			centerOffset := frsChannelHz[channel-1] - cfg.CenterHz
			bin := int(centerOffset * iqWaterfallWindow / int64(cfg.SampleRate))
			if centerOffset*iqWaterfallWindow%int64(cfg.SampleRate) != 0 {
				t.Fatalf("FRS channel %d is not coherent with test FFT profile", channel)
			}
			want := (bin + iqWaterfallWindow/2 + iqWaterfallWindow) % iqWaterfallWindow
			h := NewHub()
			defer h.Close()
			// ADC-format examples are signed 12-bit values sign-extended into
			// int16 containers; full-scale code magnitude is 2048 by default.
			cfg.FullScale = 2048
			ingestor, err := NewIQWaterfallIngestor(h, cfg)
			if err != nil {
				t.Fatal(err)
			}
			if err := ingestor.Ingest(bytes.NewReader(encodeIQTone(iqWaterfallWindow, cfg.SampleRate, bin, 1024, 0, 1))); err != nil {
				t.Fatal(err)
			}
			snap := h.Snapshot()
			if snap.CenterHz != 465125000 || snap.SampleRate != 6400000 {
				t.Fatalf("profile center/rate %d/%d, want 465125000/6400000", snap.CenterHz, snap.SampleRate)
			}
			if len(snap.Frames) != 1 {
				t.Fatalf("got %d frames, want 1", len(snap.Frames))
			}
			got, power := peakBin(snap.Frames[0].Row)
			if got != want {
				t.Fatalf("channel %d frequency %d Hz offset mapped to bin %d, want %d", channel, frsChannelHz[channel-1], got, want)
			}
			if power < 180 {
				t.Fatalf("unexpectedly low calibrated tone power %d", power)
			}
		})
	}
}

func TestIQWaterfallNoiseToneScalingAndTimeProgression(t *testing.T) {
	cfg := iqTestConfig()
	const toneBin = 317
	inputSamples := iqWaterfallWindow + 2*cfg.HopSamples
	measure := func(amplitude int16) ([]Frame, error) {
		h := NewHub()
		ingestor, err := NewIQWaterfallIngestor(h, cfg)
		if err != nil {
			return nil, err
		}
		err = ingestor.Ingest(bytes.NewReader(encodeIQTone(inputSamples, cfg.SampleRate, toneBin, amplitude, 32, 991)))
		frames := h.Snapshot().Frames
		h.Close()
		return frames, err
	}
	quiet, err := measure(0)
	if err != nil {
		t.Fatal(err)
	}
	low, err := measure(8192)
	if err != nil {
		t.Fatal(err)
	}
	high, err := measure(16384)
	if err != nil {
		t.Fatal(err)
	}
	if len(quiet) != 3 || len(low) != 3 || len(high) != 3 {
		t.Fatalf("frame counts noise/low/high=%d/%d/%d, want 3", len(quiet), len(low), len(high))
	}
	bin := (iqWaterfallWindow/2 + toneBin) % iqWaterfallWindow
	_, noisePower := peakBin(quiet[0].Row)
	if low[0].Row[bin] < noisePower+80 {
		t.Fatalf("tone bin %d not clearly above synthetic noise: tone=%d noise peak=%d", bin, low[0].Row[bin], noisePower)
	}
	if delta := int(high[0].Row[bin]) - int(low[0].Row[bin]); delta < 11 || delta > 15 {
		t.Fatalf("doubling tone amplitude changed calibrated row by %d levels, want about 13", delta)
	}
	for frame := range low {
		if len(low[frame].Row) != defaultFFTBins {
			t.Fatalf("row %d has %d bins, want %d", frame, len(low[frame].Row), defaultFFTBins)
		}
		if peakAt, peak := peakBin(low[frame].Row); peakAt != bin || peak == 0 {
			t.Fatalf("frame %d has invalid power output: peak bin/value %d/%d", frame, peakAt, peak)
		}
	}
	wantStep := float64(cfg.HopSamples) / float64(cfg.SampleRate)
	for n := 1; n < len(low); n++ {
		if got := low[n].Time - low[n-1].Time; math.Abs(got-wantStep) > 1e-6 {
			t.Fatalf("frame time step %.9f s, want %.9f s", got, wantStep)
		}
		if low[n].Seq != low[n-1].Seq+1 {
			t.Fatalf("non-contiguous frame sequences: %d then %d", low[n-1].Seq, low[n].Seq)
		}
	}
}

func TestIQWaterfallDocumentsShortBurstBlindGap(t *testing.T) {
	cfg := DefaultIQWaterfallConfig()
	cfg.FullScale = 32768
	const bin = 317
	hop := cfg.HopSamples
	burstLength := cfg.SampleRate / 100 // 10 ms, shorter than the 50 ms hop.
	samples := 2*hop + iqWaterfallWindow
	measure := func(start int) []Frame {
		h := NewHub()
		defer h.Close()
		ingestor, err := NewIQWaterfallIngestor(h, cfg)
		if err != nil {
			t.Fatal(err)
		}
		input := encodeIQToneBurst(samples, start, burstLength, bin, 16000)
		if err := ingestor.Ingest(bytes.NewReader(input)); err != nil {
			t.Fatal(err)
		}
		return h.Snapshot().Frames
	}

	// This burst lies entirely between the 0 ms and 50 ms FFT windows. It is
	// intentionally invisible to the 20 fps sampled spectrum.
	missed := measure(hop / 2)
	if len(missed) != 3 {
		t.Fatalf("mid-hop burst produced %d rows, want three scheduled rows", len(missed))
	}
	shifted := (iqWaterfallWindow/2 + bin) % iqWaterfallWindow
	if missed[0].Row[shifted] != 0 || missed[1].Row[shifted] != 0 {
		t.Fatalf("burst outside both windows unexpectedly appeared: bins=%d,%d", missed[0].Row[shifted], missed[1].Row[shifted])
	}

	// Aligning the same-length burst to the second window makes its carrier
	// visible, proving the missed case is window cadence rather than FFT mapping.
	captured := measure(hop)
	if got := captured[1].Row[shifted]; got < 200 {
		t.Fatalf("window-aligned burst has power %d, want a clearly visible tone", got)
	}
}

func TestIQWaterfallRawIQRingPreservesComplexRingOutputExactly(t *testing.T) {
	cfg := iqTestConfig()
	inputSamples := iqWaterfallWindow + 2*cfg.HopSamples
	input := encodeIQTone(inputSamples, cfg.SampleRate, 317, 12_000, 47, 8821)

	h := NewHub()
	defer h.Close()
	ingestor, err := NewIQWaterfallIngestor(h, cfg)
	if err != nil {
		t.Fatal(err)
	}
	if err := ingestor.Ingest(bytes.NewReader(input)); err != nil {
		t.Fatal(err)
	}
	got := h.Snapshot().Frames
	want := referenceRowsComplexRing(input, cfg)
	if len(got) != len(want) {
		t.Fatalf("got %d optimized rows, reference produced %d", len(got), len(want))
	}
	for n := range want {
		if !bytes.Equal(got[n].Row, want[n]) {
			t.Fatalf("FFT row %d changed after raw-IQ ring optimization", n)
		}
	}
}

// referenceRowsComplexRing preserves the previous per-sample complex128 ring
// path as a test oracle. Sharing the FFT and dBFS helpers keeps this focused on
// proving the storage/normalization deferral is byte-identical.
func referenceRowsComplexRing(input []byte, cfg IQWaterfallConfig) [][]byte {
	rows := make([][]byte, 0, 3)
	referenceComplexRingIngest(input, cfg, func(_ int64, row []byte) {
		rows = append(rows, append([]byte(nil), row...))
	})
	return rows
}

type complexRingReferenceState struct {
	cfg         IQWaterfallConfig
	ring        []complex128
	work        []complex128
	window      []float64
	twiddle     []complex128
	bitrev      []int
	row         []byte
	readBuffer  []byte
	write       int
	seen        int
	seq         int64
	windowPower float64
	publish     func(int64, []byte)
}

// Keep the old reference state heap-resident like the production ingestor's
// fields so the side-by-side benchmark compares equivalent working sets.
var complexRingReferenceSink *complexRingReferenceState

func referenceComplexRingIngest(input []byte, cfg IQWaterfallConfig, publish func(int64, []byte)) {
	const n = iqWaterfallWindow
	state := &complexRingReferenceState{
		cfg:  cfg,
		ring: make([]complex128, n), work: make([]complex128, n),
		window: make([]float64, n), twiddle: make([]complex128, n/2),
		bitrev: make([]int, n), row: make([]byte, n), readBuffer: make([]byte, 64*1024),
	}
	complexRingReferenceSink = state
	windowPower := 0.0
	for k := range state.window {
		state.window[k] = 0.5 - 0.5*math.Cos(2*math.Pi*float64(k)/float64(n-1))
		windowPower += state.window[k] * state.window[k]
	}
	for k := range state.twiddle {
		state.twiddle[k] = cmplxFromPolar(1, -2*math.Pi*float64(k)/float64(n))
	}
	for k := range state.bitrev {
		state.bitrev[k] = reverseBits(k, 12)
	}
	state.windowPower = windowPower
	state.publish = publish

	for inputOffset := 0; inputOffset < len(input); {
		readCount := copy(state.readBuffer, input[inputOffset:])
		inputOffset += readCount
		aligned := readCount - readCount%4
		for off := 0; off < aligned; off += 4 {
			iv := int16(binary.LittleEndian.Uint16(state.readBuffer[off:]))
			qv := int16(binary.LittleEndian.Uint16(state.readBuffer[off+2:]))
			state.processSample(iv, qv)
		}
	}
}

func (s *complexRingReferenceState) processSample(iv, qv int16) {
	const n = iqWaterfallWindow
	s.ring[s.write] = complex(float64(iv)/s.cfg.FullScale, float64(qv)/s.cfg.FullScale)
	s.write++
	if s.write == n {
		s.write = 0
	}
	s.seen++
	if s.seen < n || (s.seen-n)%s.cfg.HopSamples != 0 {
		return
	}
	for k := 0; k < n; k++ {
		s.work[k] = s.ring[(s.write+k)%n] * complex(s.window[k], 0)
	}
	fft4096(s.work, s.twiddle, s.bitrev)
	denom := float64(n) * s.windowPower
	for fftBin, value := range s.work {
		power := (real(value)*real(value) + imag(value)*imag(value)) / denom
		if power <= 0 || !finite(power) {
			s.row[(fftBin+n/2)%n] = 0
			continue
		}
		s.row[(fftBin+n/2)%n] = dbfsByte(10 * math.Log10(power))
	}
	s.seq++
	s.publish(s.seq, s.row)
}

func TestIQWaterfallRejectsMalformedAndOverrateStreams(t *testing.T) {
	h := NewHub()
	cfg := DefaultIQWaterfallConfig()
	cfg.HopSamples = 1
	if _, err := NewIQWaterfallIngestor(h, cfg); err == nil {
		t.Fatal("hop that exceeds the bounded frame rate was accepted")
	}
	cfg.HopSamples = cfg.SampleRate / 20
	ingestor, err := NewIQWaterfallIngestor(h, cfg)
	if err != nil {
		t.Fatal(err)
	}
	if err := ingestor.Ingest(bytes.NewReader([]byte{1, 2, 3})); err == nil {
		t.Fatal("trailing partial IQ pair was accepted")
	}
	h.Close()
}

func TestIQWaterfallUsesOptionalSharedCaptureClock(t *testing.T) {
	cfg := iqTestConfig()
	anchor := time.Unix(1_700_000_000, 123_000_000)
	cfg.CaptureStart = anchor
	h := NewHub()
	defer h.Close()
	ingestor, err := NewIQWaterfallIngestor(h, cfg)
	if err != nil {
		t.Fatal(err)
	}
	if err := ingestor.Ingest(bytes.NewReader(encodeIQTone(iqWaterfallWindow, cfg.SampleRate, 37, 8000, 0, 4))); err != nil {
		t.Fatal(err)
	}
	frames := h.Snapshot().Frames
	if len(frames) != 1 {
		t.Fatalf("got %d frames, want one", len(frames))
	}
	want := float64(anchor.UnixNano())/1e9 + float64(iqWaterfallWindow-1)/(2*float64(cfg.SampleRate))
	if math.Abs(frames[0].Time-want) > 2e-7 {
		t.Fatalf("frame time %.9f, want shared capture time %.9f", frames[0].Time, want)
	}
}

func TestIQWaterfallRejectsSharedClockBeforeExistingHistory(t *testing.T) {
	h := NewHub()
	defer h.Close()
	latest := time.Unix(1_700_000_010, 0)
	if err := h.AddFrame(Frame{Seq: 1, Time: float64(latest.UnixNano()) / 1e9, Row: make([]byte, defaultFFTBins)}); err != nil {
		t.Fatal(err)
	}
	cfg := iqTestConfig()
	cfg.CaptureStart = latest.Add(-time.Second)
	if _, err := NewIQWaterfallIngestor(h, cfg); err == nil {
		t.Fatal("capture clock that would append a frame before existing history was accepted")
	}
}

// BenchmarkIQWaterfall6p4MS compares one second of continuous 6.4 MS/s input
// through the optimized ingestor and the previous complex128-per-sample ring
// reference. Both publish the same 20 rows into Hub. Run with:
// go test -run '^$' -bench=BenchmarkIQWaterfall6p4MS -benchmem
func BenchmarkIQWaterfall6p4MS(b *testing.B) {
	const samples = frsReceiverSampleRate
	input := make([]byte, samples*4)
	// Deterministic sign-extended 12-bit noise exercises the normal nonzero
	// power/log path; an all-zero buffer understates real waterfall work.
	state := uint32(1)
	for off := 0; off < len(input); off += 4 {
		state = state*1664525 + 1013904223
		i := int16((state >> 20) & 0x0fff)
		if i >= 2048 {
			i -= 4096
		}
		state = state*1664525 + 1013904223
		q := int16((state >> 20) & 0x0fff)
		if q >= 2048 {
			q -= 4096
		}
		binary.LittleEndian.PutUint16(input[off:], uint16(i))
		binary.LittleEndian.PutUint16(input[off+2:], uint16(q))
	}
	cfg := DefaultIQWaterfallConfig()
	b.Run("raw_int16_ring", func(b *testing.B) {
		b.SetBytes(int64(len(input)))
		b.ReportAllocs()
		for n := 0; n < b.N; n++ {
			h := NewHub()
			ingestor, err := NewIQWaterfallIngestor(h, cfg)
			if err != nil {
				b.Fatal(err)
			}
			if err := ingestor.Ingest(bytes.NewReader(input)); err != nil {
				b.Fatal(err)
			}
			h.Close()
		}
	})
	b.Run("complex128_reference", func(b *testing.B) {
		b.SetBytes(int64(len(input)))
		b.ReportAllocs()
		for n := 0; n < b.N; n++ {
			h := NewHub()
			referenceComplexRingIngest(input, cfg, func(seq int64, row []byte) {
				if err := h.AddFrame(Frame{Seq: seq, Time: float64(seq) / 20, Row: row}); err != nil {
					b.Fatal(err)
				}
			})
			h.Close()
		}
	})
}
