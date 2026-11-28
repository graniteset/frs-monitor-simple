package main

import (
	"encoding/binary"
	"errors"
	"fmt"
	"io"
	"math"
	"time"
)

const (
	// iqWaterfallWindow is deliberately the same as the dashboard's fixed row
	// width, giving a direct one-FFT-bin-to-one-waterfall-bin mapping.
	iqWaterfallWindow = defaultFFTBins
	iqMaxFramesPerSec = 50
	iqPowerFloorDBFS  = -120.0
)

// IQWaterfallConfig describes the raw-IQ stream and bounded periodogram rate.
// FullScale is the positive code magnitude used to normalize each I/Q
// component. AD936x 12-bit two's-complement codes sign-extended to int16 use
// 2048; already-scaled signed-int16 IQ may use 32768.
type IQWaterfallConfig struct {
	CenterHz     int64
	SampleRate   int
	HopSamples   int
	FullScale    float64
	CaptureStart time.Time // Optional shared sample-clock origin for audio/FFT alignment.
}

// DefaultIQWaterfallConfig matches the receiver profile used by the FRS RTL:
// LO 465.125 MHz, 6.4 MS/s complex IQ, 12-bit ADC codes in signed int16 slots,
// and 20 spectrum snapshots per second.
func DefaultIQWaterfallConfig() IQWaterfallConfig {
	return IQWaterfallConfig{
		CenterHz:   defaultCenterHz,
		SampleRate: frsReceiverSampleRate,
		HopSamples: frsReceiverSampleRate / 20,
		FullScale:  2048,
	}
}

// IQWaterfallIngestor turns interleaved signed-16LE I,Q pairs into 4096-bin
// FFT power rows and publishes them to the normal Hub timeline. It is a
// single-consumer streaming component: call Ingest once per instance.
//
// Processing uses a 4096-sample Hann window and one snapshot per HopSamples.
// At the default 6.4 MS/s profile this is a 0.64 ms view every 50 ms (20 Hz),
// not a continuous spectrogram: short bursts between windows can be missed.
type IQWaterfallIngestor struct {
	hub         *Hub
	cfg         IQWaterfallConfig
	start       time.Time
	started     bool
	lastTime    float64
	seq         int64
	seen        int64
	untilFrame  int
	write       int
	ringIQ      []int16
	work        []complex128
	window      []float64
	twiddle     []complex128
	bitrev      []int
	row         []byte
	windowPower float64
}

func NewIQWaterfallIngestor(h *Hub, cfg IQWaterfallConfig) (*IQWaterfallIngestor, error) {
	if h == nil {
		return nil, errors.New("Hub is required")
	}
	if cfg.CenterHz <= 0 {
		return nil, errors.New("center frequency must be positive")
	}
	if cfg.SampleRate <= 0 {
		return nil, errors.New("sample rate must be positive")
	}
	if cfg.HopSamples == 0 {
		cfg.HopSamples = cfg.SampleRate / 20
		if cfg.HopSamples < 1 {
			cfg.HopSamples = 1
		}
	}
	minHop := cfg.SampleRate / iqMaxFramesPerSec
	if cfg.SampleRate%iqMaxFramesPerSec != 0 {
		minHop++
	}
	if minHop < 1 {
		minHop = 1
	}
	if cfg.HopSamples < minHop {
		return nil, fmt.Errorf("hop %d would exceed %d waterfall frames/s", cfg.HopSamples, iqMaxFramesPerSec)
	}
	if cfg.FullScale == 0 {
		cfg.FullScale = 2048
	}
	if !finite(cfg.FullScale) || cfg.FullScale <= 0 {
		return nil, errors.New("full-scale code magnitude must be finite and positive")
	}

	n := iqWaterfallWindow
	i := &IQWaterfallIngestor{
		hub: h, cfg: cfg, ringIQ: make([]int16, 2*n), work: make([]complex128, n),
		window: make([]float64, n), twiddle: make([]complex128, n/2), untilFrame: n,
		bitrev: make([]int, n), row: make([]byte, defaultFFTBins),
	}
	if !cfg.CaptureStart.IsZero() {
		i.start = cfg.CaptureStart
		i.started = true
	}
	for k := 0; k < n; k++ {
		w := 0.5 - 0.5*math.Cos(2*math.Pi*float64(k)/float64(n-1))
		i.window[k] = w
		i.windowPower += w * w
	}
	for k := range i.twiddle {
		i.twiddle[k] = cmplxFromPolar(1, -2*math.Pi*float64(k)/float64(n))
	}
	bits := 12 // log2(4096), kept explicit so bit-reversal is computed once.
	for x := 0; x < n; x++ {
		i.bitrev[x] = reverseBits(x, bits)
	}
	h.mu.Lock()
	if count := len(h.frames); count > 0 {
		latest := h.frameAtLocked(count - 1)
		if !cfg.CaptureStart.IsZero() {
			firstFrameTime := float64(cfg.CaptureStart.UnixNano())/1e9 +
				float64(iqWaterfallWindow-1)/(2*float64(cfg.SampleRate))
			if firstFrameTime < latest.Time {
				h.mu.Unlock()
				return nil, fmt.Errorf("capture start would append an out-of-order waterfall frame (first %.9f, latest %.9f)", firstFrameTime, latest.Time)
			}
		}
		i.seq = latest.Seq
		i.lastTime = latest.Time
	}
	h.centerHz = cfg.CenterHz
	h.sampleRate = cfg.SampleRate
	h.sessionLabel = "Raw IQ RF spectrum (FFT snapshots)"
	h.archived = false
	h.mu.Unlock()
	return i, nil
}

// Ingest consumes signed 16-bit little-endian I,Q pairs until EOF. A trailing
// partial pair is rejected. The read buffer and FFT scratch are reused; no
// allocation occurs for each individual IQ sample.
func (i *IQWaterfallIngestor) Ingest(r io.Reader) error {
	if r == nil {
		return errors.New("IQ reader is required")
	}
	const readBytes = 64 * 1024
	buf := make([]byte, readBytes)
	for {
		n, err := io.ReadFull(r, buf)
		aligned := n - n%4
		for off := 0; off < aligned; off += 4 {
			i.processSample(int16(binary.LittleEndian.Uint16(buf[off:])), int16(binary.LittleEndian.Uint16(buf[off+2:])))
		}
		if n != aligned {
			return fmt.Errorf("raw IQ stream ended with %d trailing byte(s); expected complete I,Q pairs", n-aligned)
		}
		if err == nil {
			continue
		}
		if err == io.EOF || err == io.ErrUnexpectedEOF {
			return nil
		}
		return fmt.Errorf("read raw IQ stream: %w", err)
	}
}

func (i *IQWaterfallIngestor) processSample(iv, qv int16) {
	if !i.started {
		i.start = time.Now()
		if i.lastTime > float64(i.start.UnixNano())/1e9 {
			i.start = time.Unix(0, int64(i.lastTime*1e9))
		}
		i.started = true
	}
	// Retain raw ADC codes rather than converting every incoming sample to
	// complex128. At the default profile only 4096 of each 320,000 samples are
	// transformed; normalization is therefore deferred until an FFT window is
	// actually assembled.
	ringIndex := 2 * i.write
	i.ringIQ[ringIndex] = iv
	i.ringIQ[ringIndex+1] = qv
	i.write++
	if i.write == iqWaterfallWindow {
		i.write = 0
	}
	i.seen++
	i.untilFrame--
	if i.untilFrame > 0 {
		return
	}
	i.publishFrame()
	i.untilFrame = i.cfg.HopSamples
}

func (i *IQWaterfallIngestor) publishFrame() {
	n := iqWaterfallWindow
	for k := 0; k < n; k++ {
		ringIndex := 2 * ((i.write + k) % n)
		iSample := float64(i.ringIQ[ringIndex]) / i.cfg.FullScale
		qSample := float64(i.ringIQ[ringIndex+1]) / i.cfg.FullScale
		i.work[k] = complex(iSample, qSample) * complex(i.window[k], 0)
	}
	fft4096(i.work, i.twiddle, i.bitrev)
	// Parseval-normalized per-bin power: summing all bins approximates mean
	// complex input power in units of FullScale^2. A full-scale complex tone
	// therefore peaks just below 0 dBFS because Hann energy spans adjacent bins.
	denom := float64(n) * i.windowPower
	for fftBin := 0; fftBin < n; fftBin++ {
		v := i.work[fftBin]
		p := (real(v)*real(v) + imag(v)*imag(v)) / denom
		if p <= 0 || !finite(p) {
			i.row[(fftBin+n/2)%n] = 0
			continue
		}
		db := 10 * math.Log10(p)
		i.row[(fftBin+n/2)%n] = dbfsByte(db)
	}
	i.seq++
	// Label each row at the center of its time window (not when the batch was
	// delivered), keeping timestamps stable if transport reads arrive in bursts.
	centerSample := float64(i.seen) - float64(n+1)/2
	stamp := float64(i.start.UnixNano())/1e9 + centerSample/float64(i.cfg.SampleRate)
	_ = i.hub.AddFrame(Frame{Seq: i.seq, Time: stamp, Row: i.row})
}

func dbfsByte(db float64) byte {
	if !finite(db) || db <= iqPowerFloorDBFS {
		return 0
	}
	if db >= 0 {
		return 255
	}
	v := (db - iqPowerFloorDBFS) * (255 / -iqPowerFloorDBFS)
	if v < 0 {
		return 0
	}
	if v > 255 {
		return 255
	}
	return byte(math.Round(v))
}

func fft4096(data, twiddle []complex128, bitrev []int) {
	n := len(data)
	for i, j := range bitrev {
		if j > i {
			data[i], data[j] = data[j], data[i]
		}
	}
	for size := 2; size <= n; size <<= 1 {
		half := size / 2
		stride := n / size
		for base := 0; base < n; base += size {
			for j := 0; j < half; j++ {
				u := data[base+j]
				v := data[base+j+half] * twiddle[j*stride]
				data[base+j] = u + v
				data[base+j+half] = u - v
			}
		}
	}
}

func reverseBits(x, count int) int {
	y := 0
	for n := 0; n < count; n++ {
		y = (y << 1) | (x & 1)
		x >>= 1
	}
	return y
}

func cmplxFromPolar(radius, phase float64) complex128 {
	return complex(radius*math.Cos(phase), radius*math.Sin(phase))
}
