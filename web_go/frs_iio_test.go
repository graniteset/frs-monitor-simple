package main

import (
	"bytes"
	"context"
	"os"
	"path/filepath"
	"runtime"
	"strings"
	"testing"
	"time"
)

func TestIIOConfigDefaultsToProtocolSpecificFRSScan(t *testing.T) {
	cfg := IIOConfig{URI: "ip:192.168.2.1", BufferSize: 256}
	got, err := cfg.args()
	if err != nil {
		t.Fatal(err)
	}
	want := []string{"-u", "ip:192.168.2.1", "-b", "256", "-s", "0", "frs-audio", "data0"}
	if strings.Join(got, " ") != strings.Join(want, " ") {
		t.Fatalf("args=%q want=%q", got, want)
	}
	for _, bad := range []IIOConfig{{BufferSize: 256}, {URI: "ip:test", BufferSize: 0}, {URI: "ip:test", BufferSize: 1 << 21}} {
		if _, err := bad.args(); err == nil {
			t.Errorf("accepted invalid config %#v", bad)
		}
	}

	cfg.Device = "cf-ad9361-lpc"
	cfg.ScanElements = []string{"voltage0", "voltage1", "voltage2", "voltage3"}
	got, err = cfg.args()
	if err != nil {
		t.Fatal(err)
	}
	want = []string{"-u", "ip:192.168.2.1", "-b", "256", "-s", "0", "cf-ad9361-lpc", "voltage0", "voltage1", "voltage2", "voltage3"}
	if strings.Join(got, " ") != strings.Join(want, " ") {
		t.Fatalf("explicit legacy transport-shim args=%q want=%q", got, want)
	}
	for _, bad := range []IIOConfig{
		{URI: "ip:test", BufferSize: 1, Device: "frs-audio;sh"},
		{URI: "ip:test", BufferSize: 1, ScanElements: []string{"data0,voltage0"}},
		{URI: "ip:test", BufferSize: 1, ScanElements: []string{""}},
	} {
		if _, err := bad.args(); err == nil {
			t.Errorf("accepted invalid device/scan config %#v", bad)
		}
	}
}

func TestRunFRSIIOFakeExecutableStreamsWordsAndReportsExit(t *testing.T) {
	if runtime.GOOS != "linux" {
		t.Skip("test fake command uses a POSIX shell")
	}
	dir := t.TempDir()
	dataPath := filepath.Join(dir, "capture.bin")
	argsPath := filepath.Join(dir, "args.txt")
	script := filepath.Join(dir, "iio_readdev")
	if err := os.WriteFile(script, []byte("#!/bin/sh\nprintf '%s\\n' \"$@\" > \"$IIO_TEST_ARGS\"\ncat \"$IIO_TEST_DATA\"\necho deliberate-test-error >&2\nexit 7\n"), 0700); err != nil {
		t.Fatal(err)
	}
	var capture bytes.Buffer
	for n := 0; n < frsDMASamplesPerChunk; n++ {
		for ch := 1; ch <= 22; ch += 2 {
			a, b := int16(0), int16(0)
			if ch == 3 {
				a = 2200
			}
			if ch+1 == 3 {
				b = 2200
			}
			capture.Write(packedTestWord(FRSRecord{Channel: ch, Sample: a}, FRSRecord{Channel: ch + 1, Sample: b}))
		}
	}
	if err := os.WriteFile(dataPath, capture.Bytes(), 0600); err != nil {
		t.Fatal(err)
	}
	t.Setenv("IIO_TEST_DATA", dataPath)
	t.Setenv("IIO_TEST_ARGS", argsPath)
	h := NewHub()
	err := RunFRSIIO(context.Background(), IIOConfig{
		Binary: script, URI: "ip:192.168.2.1", BufferSize: 256,
		Device: "frs-audio", ScanElements: []string{"data0"},
	}, h)
	if err == nil || !strings.Contains(err.Error(), "exit status 7") || !strings.Contains(err.Error(), "deliberate-test-error") {
		t.Fatalf("unexpected process error: %v", err)
	}
	args, err := os.ReadFile(argsPath)
	if err != nil {
		t.Fatal(err)
	}
	if string(args) != "-u\nip:192.168.2.1\n-b\n256\n-s\n0\nfrs-audio\ndata0\n" {
		t.Fatalf("child args=%q", args)
	}
	snap := h.Snapshot()
	if len(snap.Frames) != 1 || len(snap.Records) != 1 || snap.Records[0].Channel != 3 {
		t.Fatalf("stdout not consumed by DMA decoder: frames=%d records=%#v", len(snap.Frames), snap.Records)
	}
}

func TestRunRawIQIIOFeedsFFTFromSelectedIAndQScan(t *testing.T) {
	if runtime.GOOS != "linux" {
		t.Skip("fake IIO command uses a POSIX shell")
	}
	dir := t.TempDir()
	dataPath := filepath.Join(dir, "capture-iq.bin")
	argsPath := filepath.Join(dir, "args.txt")
	script := filepath.Join(dir, "iio_readdev")
	const toneBin = 37
	if err := os.WriteFile(dataPath, encodeIQTone(1<<14, frsReceiverSampleRate, toneBin, 1024, 0, 7), 0600); err != nil {
		t.Fatal(err)
	}
	if err := os.WriteFile(script, []byte("#!/bin/sh\nprintf '%s\\n' \"$@\" > \"$IIO_TEST_ARGS\"\ncat \"$IIO_TEST_IQ\"\n"), 0700); err != nil {
		t.Fatal(err)
	}
	t.Setenv("IIO_TEST_IQ", dataPath)
	t.Setenv("IIO_TEST_ARGS", argsPath)
	h := NewHub()
	defer h.Close()
	fft, err := NewIQWaterfallIngestor(h, DefaultIQWaterfallConfig())
	if err != nil {
		t.Fatal(err)
	}
	cfg := IIOConfig{Binary: script, URI: "usb:", BufferSize: 256, Device: "cf-ad9361-lpc", ScanElements: []string{"voltage0", "voltage1"}}
	err = RunRawIQIIO(context.Background(), cfg, fft)
	if err == nil || !strings.Contains(err.Error(), "ended unexpectedly") {
		t.Fatalf("finite test stream should report an unexpected end, got %v", err)
	}
	args, err := os.ReadFile(argsPath)
	if err != nil {
		t.Fatal(err)
	}
	wantArgs := "-u\nusb:\n-b\n256\n-s\n0\ncf-ad9361-lpc\nvoltage0\nvoltage1\n"
	if string(args) != wantArgs {
		t.Fatalf("iio_readdev args=%q want %q", args, wantArgs)
	}
	snapshot := h.Snapshot()
	if len(snapshot.Frames) != 1 || snapshot.SessionLabel != "Raw IQ RF spectrum (FFT snapshots)" {
		t.Fatalf("raw IQ waterfall frames/label=%d/%q", len(snapshot.Frames), snapshot.SessionLabel)
	}
	peak, _ := peakBin(snapshot.Frames[0].Row)
	if want := iqWaterfallWindow/2 + toneBin; peak != want {
		t.Fatalf("measured RF tone peak bin=%d want %d", peak, want)
	}
}

func TestRunRawIQIIOCapturesExactBoundedBytesWhileFFTConsumesFullStream(t *testing.T) {
	if runtime.GOOS != "linux" {
		t.Skip("fake IIO command uses a POSIX shell")
	}
	dir := t.TempDir()
	inputPath := filepath.Join(dir, "capture-input.bin")
	capturePath := filepath.Join(dir, "saved-iq.bin")
	script := filepath.Join(dir, "iio_readdev")
	input := encodeIQTone(1<<14, frsReceiverSampleRate, 37, 1024, 0, 7)
	if err := os.WriteFile(inputPath, input, 0600); err != nil {
		t.Fatal(err)
	}
	if err := os.WriteFile(script, []byte("#!/bin/sh\ncat \"$RAW_IQ_CAPTURE_INPUT\"\n"), 0700); err != nil {
		t.Fatal(err)
	}
	t.Setenv("RAW_IQ_CAPTURE_INPUT", inputPath)
	capture, err := NewRawIQCapture(capturePath, 4101, RawIQCaptureMetadata{
		SampleRate: frsReceiverSampleRate, CenterHz: defaultCenterHz, FullScale: 2048,
	})
	if err != nil {
		t.Fatal(err)
	}
	h := NewHub()
	defer h.Close()
	fft, err := NewIQWaterfallIngestor(h, DefaultIQWaterfallConfig())
	if err != nil {
		t.Fatal(err)
	}
	err = RunRawIQIIOWithCapture(context.Background(), IIOConfig{
		Binary: script, URI: "ip:test", BufferSize: 64,
		Device: "cf-ad9361-lpc", ScanElements: []string{"voltage0", "voltage1"},
	}, fft, capture)
	if err == nil || !strings.Contains(err.Error(), "ended unexpectedly") {
		t.Fatalf("finite input should end as a stopped streaming capture, got %v", err)
	}
	saved, err := os.ReadFile(capturePath)
	if err != nil {
		t.Fatal(err)
	}
	if !bytes.Equal(saved, input[:4100]) {
		t.Fatalf("saved IQ is not exact sample-aligned prefix: length=%d", len(saved))
	}
	if fft.seen != 1<<14 {
		t.Fatalf("FFT consumed %d samples, want full stream %d", fft.seen, 1<<14)
	}
	snapshot := h.Snapshot()
	if len(snapshot.Frames) == 0 {
		t.Fatal("FFT stopped while raw-IQ capture reached its cap")
	}
	peak, _ := peakBin(snapshot.Frames[0].Row)
	if want := iqWaterfallWindow/2 + 37; peak != want {
		t.Fatalf("waterfall FFT peak bin=%d want %d", peak, want)
	}
}

func TestRunFRSIIOCancellationInterruptsLongRunningReader(t *testing.T) {
	if runtime.GOOS != "linux" {
		t.Skip("test fake command uses a POSIX shell")
	}
	dir := t.TempDir()
	dataPath := filepath.Join(dir, "capture.bin")
	script := filepath.Join(dir, "iio_readdev")
	if err := os.WriteFile(script, []byte("#!/bin/sh\ncat \"$IIO_TEST_DATA\"\nexec sleep 30\n"), 0700); err != nil {
		t.Fatal(err)
	}
	var capture bytes.Buffer
	for n := 0; n < frsDMASamplesPerChunk; n++ {
		for ch := 1; ch <= 22; ch += 2 {
			capture.Write(packedTestWord(FRSRecord{Channel: ch, Sample: 0}, FRSRecord{Channel: ch + 1, Sample: 0}))
		}
	}
	if err := os.WriteFile(dataPath, capture.Bytes(), 0600); err != nil {
		t.Fatal(err)
	}
	t.Setenv("IIO_TEST_DATA", dataPath)
	ctx, cancel := context.WithCancel(context.Background())
	defer cancel()
	h := NewHub()
	done := make(chan error, 1)
	go func() { done <- RunFRSIIO(ctx, IIOConfig{Binary: script, URI: "ip:test", BufferSize: 256}, h) }()
	deadline := time.Now().Add(3 * time.Second)
	for len(h.Snapshot().Frames) == 0 && time.Now().Before(deadline) {
		time.Sleep(10 * time.Millisecond)
	}
	if len(h.Snapshot().Frames) == 0 {
		cancel()
		t.Fatal("fake reader did not deliver a complete frame")
	}
	cancel()
	select {
	case err := <-done:
		if err != nil {
			t.Fatalf("normal cancellation returned error: %v", err)
		}
	case <-time.After(4 * time.Second):
		t.Fatal("iio_readdev process did not stop on cancellation")
	}
}
