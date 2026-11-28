package main

import (
	"context"
	"errors"
	"flag"
	"fmt"
	"io"
	"log"
	"net/http"
	"os"
	"os/signal"
	"strings"
	"syscall"
	"time"
)

func main() { os.Exit(run()) }

func run() int {
	listen := flag.String("listen", "0.0.0.0:8765", "HTTP listen address")
	token := flag.String("token", "", "dashboard access token (random if omitted)")
	sourceKind := flag.String("source", "synthetic", "input source: synthetic, fixture, frs-dma, frs-iio, iq-iio, or frs-dual-iio")
	fixture := flag.String("fixture", "", "fixture JSON file (required for -source fixture)")
	dmaFile := flag.String("dma-file", "", "FRS DMA capture file or FIFO (required for -source frs-dma; '-' reads stdin)")
	iioURI := flag.String("iio-uri", "", "libiio URI for -source frs-iio, e.g. ip:192.168.2.1 or usb:1.10.5")
	iioReaddev := flag.String("iio-readdev", "iio_readdev", "path to iio_readdev executable")
	iioBuffer := flag.Int("iio-buffer", 256, "IIO scan frames per buffer (default 256)")
	iqBuffer := flag.Int("iq-iio-buffer", 65536, "raw-IQ IIO scan frames per buffer (default ~10 ms at 6.4 MS/s)")
	iioDevice := flag.String("iio-device", "frs-audio", "IIO device for -source frs-iio; must expose custom FRS payload (default frs-audio)")
	iioElements := flag.String("iio-elements", "data0", "comma-separated scan elements forming FRS payload bytes (default data0, the generic-data channel ID)")
	iqDevice := flag.String("iq-device", "cf-ad9361-lpc", "raw-IQ IIO device for -source iq-iio or frs-dual-iio (default cf-ad9361-lpc)")
	iqElements := flag.String("iq-elements", "voltage0,voltage1", "comma-separated I,Q scan elements for -source iq-iio or frs-dual-iio")
	iqHop := flag.Int("iq-hop", frsReceiverSampleRate/20, "raw-IQ FFT hop in complex samples (default gives 20 waterfall rows/s)")
	iqFullScale := flag.Float64("iq-full-scale", 2048, "positive I/Q code full-scale for FFT calibration (12-bit AD936x is 2048)")
	iqCenterHz := flag.Int64("iq-center-hz", defaultCenterHz, "raw-IQ receiver center frequency in Hz")
	iqSampleRate := flag.Int("iq-sample-rate", frsReceiverSampleRate, "raw-IQ complex sample rate in samples/s")
	rawIQFile := flag.String("raw-iq-file", "", "optional exclusive raw-IQ capture file (only with iq-iio or frs-dual-iio)")
	rawIQMaxBytes := flag.Int64("raw-iq-max-bytes", defaultRawIQCaptureMaxBytes, "hard raw-IQ file cap in bytes (default 64 MiB; rounded down to complete I/Q samples)")
	replay := flag.Bool("fixture-replay", false, "replay seeded fixture PCM repeatedly for live-stream testing")
	flag.Parse()
	rawIQLimit, err := ValidateRawIQCaptureOptions(*sourceKind, *rawIQFile, *rawIQMaxBytes)
	if err != nil {
		log.Fatal(err)
	}

	var store *Hub
	ctx, stop := signal.NotifyContext(context.Background(), os.Interrupt, syscall.SIGTERM)
	defer stop()
	runCtx, cancel := context.WithCancel(ctx)
	defer cancel()
	var captureDone chan error
	var startCapture func(*RawIQCapture)
	audioIIO, rawIIO := makeIIOCaptureConfigs(*iioReaddev, *iioURI, *iioBuffer, *iqBuffer,
		*iioDevice, *iioElements, *iqDevice, *iqElements)
	switch *sourceKind {
	case "synthetic":
		store = NewHub()
		store.StartSynthetic()
	case "fixture":
		if *fixture == "" {
			log.Fatal("-fixture is required with -source fixture")
		}
		store, err = LoadFixture(*fixture)
		if err != nil {
			log.Fatal(err)
		}
		if *replay {
			store.StartFixtureReplay()
		}
	case "frs-dma":
		if *dmaFile == "" {
			log.Fatal("-dma-file is required for -source frs-dma")
		}
		store = NewHub()
		var input io.ReadCloser
		if *dmaFile == "-" {
			input = os.Stdin
		} else {
			input, err = os.Open(*dmaFile)
			if err != nil {
				log.Fatal(err)
			}
			defer input.Close()
		}
		go func() {
			if err := NewFRSDMAIngestor(store).Ingest(input); err != nil {
				log.Printf("FRS DMA input stopped: %v", err)
			}
		}()
	case "frs-iio":
		store = NewHub()
		if _, err := audioIIO.args(); err != nil {
			log.Fatal(err)
		}
		captureDone = make(chan error, 1)
		go func() {
			captureDone <- RunFRSIIO(runCtx, audioIIO, store)
			close(captureDone)
		}()
	case "iq-iio":
		store = NewHub()
		if _, err := rawIIO.args(); err != nil {
			log.Fatalf("raw-IQ IIO config: %v", err)
		}
		fft, err := NewIQWaterfallIngestor(store, IQWaterfallConfig{CenterHz: *iqCenterHz,
			SampleRate: *iqSampleRate, HopSamples: *iqHop, FullScale: *iqFullScale})
		if err != nil {
			log.Fatalf("raw-IQ waterfall config: %v", err)
		}
		captureDone = make(chan error, 1)
		startCapture = func(rawIQCapture *RawIQCapture) {
			go func() {
				captureDone <- RunRawIQIIOWithCapture(runCtx, rawIIO, fft, rawIQCapture)
				close(captureDone)
			}()
		}
	case "frs-dual-iio":
		store = NewHub()
		if strings.TrimSpace(*iioURI) == "" {
			log.Fatal("-iio-uri is required for -source frs-dual-iio")
		}
		cfg := FRSDualIIOConfig{
			Audio: audioIIO,
			IQ:    rawIIO,
			FFT: IQWaterfallConfig{CenterHz: *iqCenterHz, SampleRate: *iqSampleRate,
				HopSamples: *iqHop, FullScale: *iqFullScale},
		}
		if _, err := cfg.Audio.args(); err != nil {
			log.Fatalf("FRS audio IIO config: %v", err)
		}
		if _, err := cfg.IQ.args(); err != nil {
			log.Fatalf("raw-IQ IIO config: %v", err)
		}
		captureDone = make(chan error, 1)
		startCapture = func(rawIQCapture *RawIQCapture) {
			cfg.RawIQCapture = rawIQCapture
			go func() {
				captureDone <- RunFRSDualIIO(runCtx, cfg, store)
				close(captureDone)
			}()
		}
	default:
		log.Fatalf("unknown source %q", *sourceKind)
	}
	defer store.Close()

	server, err := NewServer(store, *token)
	if err != nil {
		log.Fatal(err)
	}
	var rawIQCapture *RawIQCapture
	if *rawIQFile != "" {
		rawIQCapture, err = NewRawIQCapture(*rawIQFile, rawIQLimit, RawIQCaptureMetadata{
			SampleRate: *iqSampleRate, CenterHz: *iqCenterHz, FullScale: *iqFullScale,
		})
		if err != nil {
			log.Fatal(err)
		}
		server.rawIQ = rawIQCapture
		defer func() {
			if !rawIQCapture.isClosed() {
				if err := rawIQCapture.Close(); err != nil {
					log.Printf("raw-IQ capture close failed: %v", err)
				}
			}
		}()
	}
	if startCapture != nil {
		startCapture(rawIQCapture)
	}
	log.Printf("LISTENING http://%s/?token=%s", *listen, server.token)
	httpServer := &http.Server{Addr: *listen, Handler: server.Handler(), ReadHeaderTimeout: 5 * time.Second}
	serveDone := make(chan error, 1)
	go func() { serveDone <- httpServer.ListenAndServe() }()
	var runtimeErr error
	select {
	case <-ctx.Done():
		cancel()
	case err := <-captureDone:
		runtimeErr = err
		if err != nil {
			log.Printf("FRS IIO capture stopped: %v", err)
		}
		cancel()
	case err := <-serveDone:
		if err != nil && err != http.ErrServerClosed {
			runtimeErr = err
			fmt.Fprintln(os.Stderr, err)
			cancel()
		}
	}
	shutdownCtx, shutdownCancel := context.WithTimeout(context.Background(), 5*time.Second)
	defer shutdownCancel()
	// Wake streaming HTTP handlers before waiting for graceful HTTP shutdown.
	// They watch the Hub close channel to terminate their long-lived responses.
	store.Close()
	var shutdownErr error
	if err := httpServer.Shutdown(shutdownCtx); err != nil {
		shutdownErr = err
		log.Printf("web shutdown: %v", err)
	}
	captureStopTimedOut := false
	if captureDone != nil {
		select {
		case err, ok := <-captureDone:
			if ok && err != nil {
				runtimeErr = errors.Join(runtimeErr, err)
				log.Printf("IIO capture stopped during shutdown: %v", err)
			}
		case <-time.After(3 * time.Second):
			captureStopTimedOut = true
			log.Printf("timed out waiting for IIO capture shutdown")
		}
	}
	return serviceExitCode(runtimeErr, shutdownErr, captureStopTimedOut)
}

func serviceExitCode(runtimeErr, shutdownErr error, captureStopTimedOut bool) int {
	if runtimeErr != nil || shutdownErr != nil || captureStopTimedOut {
		return 1
	}
	return 0
}
