package main

import (
	"context"
	"errors"
	"fmt"
	"strings"
	"time"
)

// FRSDualIIOConfig describes two independent IIO streams: decoded per-channel
// FRS audio from the custom FPGA DMA, plus unmodified AD936x raw I/Q from the
// stock capture DMA. The latter drives the RF-spectrum waterfall.
type FRSDualIIOConfig struct {
	Audio        IIOConfig
	IQ           IIOConfig
	FFT          IQWaterfallConfig
	RawIQCapture *RawIQCapture
}

// makeIIOCaptureConfigs keeps the low-latency audio buffer independent from
// the larger raw-IQ buffer used to reduce per-buffer CPU/driver overhead.
func makeIIOCaptureConfigs(binary, uri string, audioBuffer, iqBuffer int,
	audioDevice, audioElements, iqDevice, iqElements string) (IIOConfig, IIOConfig) {
	return IIOConfig{Binary: binary, URI: uri, BufferSize: audioBuffer,
			Device: audioDevice, ScanElements: strings.Split(audioElements, ",")},
		IIOConfig{Binary: binary, URI: uri, BufferSize: iqBuffer,
			Device: iqDevice, ScanElements: strings.Split(iqElements, ",")}
}

// RunFRSDualIIO captures RF I/Q and FRS audio concurrently into one timeline.
// Only the FFT publishes waterfall frames; the audio stream adds playback and
// conversation records without inventing spectrum rows. Both are anchored to
// a shared software epoch, so relative alignment is approximate (the hardware
// DMAs do not currently expose a shared timestamp/counter).
func RunFRSDualIIO(ctx context.Context, cfg FRSDualIIOConfig, h *Hub) error {
	if h == nil {
		return errors.New("Hub is required")
	}
	if _, err := cfg.Audio.args(); err != nil {
		return fmt.Errorf("audio IIO config: %w", err)
	}
	if _, err := cfg.IQ.args(); err != nil {
		return fmt.Errorf("raw-IQ IIO config: %w", err)
	}

	captureStart := time.Now()
	// Suppress the legacy channel-activity rows: the raw-IQ FFT is the sole
	// waterfall publisher in dual mode, which keeps frame IDs unambiguous.
	audio := NewFRSDMAIngestorAt(h, captureStart, false)
	cfg.FFT.CaptureStart = captureStart
	fft, err := NewIQWaterfallIngestor(h, cfg.FFT)
	if err != nil {
		return fmt.Errorf("raw-IQ waterfall config: %w", err)
	}
	h.mu.Lock()
	h.alignmentApproximate = true
	h.mu.Unlock()

	childCtx, cancel := context.WithCancel(ctx)
	defer cancel()
	errs := make(chan error, 2)
	go func() { errs <- runIIOCapture(childCtx, cfg.Audio, "FRS audio", audio.Ingest) }()
	go func() { errs <- RunRawIQIIOWithCapture(childCtx, cfg.IQ, fft, cfg.RawIQCapture) }()

	var first error
	select {
	case <-ctx.Done():
		cancel()
		first := <-errs
		second := <-errs
		return errors.Join(first, second)
	case first = <-errs:
	}
	cancel()
	second := <-errs
	if first != nil && second != nil {
		return errors.Join(first, second)
	}
	if first != nil {
		return first
	}
	return second
}
