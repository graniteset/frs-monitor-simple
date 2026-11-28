package main

import (
	"bytes"
	"context"
	"encoding/binary"
	"errors"
	"math"
	"os"
	"path/filepath"
	"reflect"
	"runtime"
	"strings"
	"testing"
	"time"
)

func TestMakeIIOCaptureConfigsKeepAudioAndIQBuffersSeparate(t *testing.T) {
	audio, iq := makeIIOCaptureConfigs("iio_readdev", "local:", 256, 4096,
		"frs-audio", "data0", "cf-ad9361-lpc", "voltage0,voltage1")
	audioArgs, err := audio.args()
	if err != nil {
		t.Fatal(err)
	}
	iqArgs, err := iq.args()
	if err != nil {
		t.Fatal(err)
	}
	if !reflect.DeepEqual(audioArgs, []string{"-u", "local:", "-b", "256", "-s", "0", "frs-audio", "data0"}) {
		t.Fatalf("audio args=%q", audioArgs)
	}
	if !reflect.DeepEqual(iqArgs, []string{"-u", "local:", "-b", "4096", "-s", "0", "cf-ad9361-lpc", "voltage0", "voltage1"}) {
		t.Fatalf("raw-IQ args=%q", iqArgs)
	}
}

func TestFRSDualIIOPublishesRealIQWaterfallAndAudioOnOneTimeline(t *testing.T) {
	if runtime.GOOS != "linux" {
		t.Skip("fake IIO command uses a POSIX shell")
	}
	dir := t.TempDir()
	audioFile := filepath.Join(dir, "audio.bin")
	iqFile := filepath.Join(dir, "iq.bin")
	script := filepath.Join(dir, "iio_readdev")

	var audio bytes.Buffer
	for sample := 0; sample < frsDMASamplesPerChunk; sample++ {
		for ch := 1; ch <= 22; ch += 2 {
			a, b := int16(0), int16(0)
			if ch == 3 {
				a = 5000
			}
			if ch+1 == 3 {
				b = 5000
			}
			audio.Write(packedTestWord(FRSRecord{Channel: ch, Sample: a}, FRSRecord{Channel: ch + 1, Sample: b}))
		}
	}
	if err := os.WriteFile(audioFile, audio.Bytes(), 0600); err != nil {
		t.Fatal(err)
	}
	// Put a coherent +16-bin complex tone at FRS channel 3's known offset.
	const toneBin = 16
	// Fill one reusable IQ reader block so the fake continuous device can keep
	// its pipe open after the sample vector without blocking io.ReadFull.
	const fftSamples = 1 << 14
	iq := make([]byte, fftSamples*4)
	for n := 0; n < fftSamples; n++ {
		phase := 2 * math.Pi * toneBin * float64(n) / iqWaterfallWindow
		binary.LittleEndian.PutUint16(iq[n*4:], uint16(int16(math.Round(1024*math.Cos(phase)))))
		binary.LittleEndian.PutUint16(iq[n*4+2:], uint16(int16(math.Round(1024*math.Sin(phase)))))
	}
	if err := os.WriteFile(iqFile, iq, 0600); err != nil {
		t.Fatal(err)
	}
	rawCapturePath := filepath.Join(dir, "parallel-raw-iq.bin")
	rawCapture, err := NewRawIQCapture(rawCapturePath, 8195, RawIQCaptureMetadata{
		SampleRate: frsReceiverSampleRate, CenterHz: defaultCenterHz, FullScale: 2048,
	})
	if err != nil {
		t.Fatal(err)
	}
	command := "#!/bin/sh\n" +
		"case \" $* \" in\n" +
		"  *' frs-audio data0 '*) cat \"$FRS_TEST_AUDIO\";;\n" +
		"  *) cat \"$FRS_TEST_IQ\";;\n" +
		"esac\nexec sleep 30\n"
	if err := os.WriteFile(script, []byte(command), 0700); err != nil {
		t.Fatal(err)
	}
	t.Setenv("FRS_TEST_AUDIO", audioFile)
	t.Setenv("FRS_TEST_IQ", iqFile)

	h := NewHub()
	defer h.Close()
	ctx, cancel := context.WithCancel(context.Background())
	defer cancel()
	cfg := FRSDualIIOConfig{
		Audio: IIOConfig{Binary: script, URI: "ip:test", BufferSize: 256, Device: "frs-audio", ScanElements: []string{"data0"}},
		IQ:    IIOConfig{Binary: script, URI: "ip:test", BufferSize: 256, Device: "cf-ad9361-lpc", ScanElements: []string{"voltage0", "voltage1"}},
		FFT:   DefaultIQWaterfallConfig(), RawIQCapture: rawCapture,
	}
	done := make(chan error, 1)
	go func() { done <- RunFRSDualIIO(ctx, cfg, h) }()

	deadline := time.Now().Add(5 * time.Second)
	var snapshot Snapshot
	for time.Now().Before(deadline) {
		snapshot = h.Snapshot()
		if len(snapshot.Frames) > 0 && len(snapshot.Audio) > 0 && len(snapshot.Records) > 0 {
			break
		}
		time.Sleep(10 * time.Millisecond)
	}
	if len(snapshot.Frames) != 1 || len(snapshot.Audio) != 1 || len(snapshot.Records) != 1 {
		t.Fatalf("dual ingest frames/audio/records=%d/%d/%d", len(snapshot.Frames), len(snapshot.Audio), len(snapshot.Records))
	}
	if snapshot.SessionLabel != "Raw IQ RF spectrum (FFT snapshots)" {
		t.Fatalf("session label=%q", snapshot.SessionLabel)
	}
	if !snapshot.AlignmentApproximate {
		t.Fatal("dual-IIO snapshot must flag software-clock alignment as approximate")
	}
	peak, _ := peakBin(snapshot.Frames[0].Row)
	if peak != iqWaterfallWindow/2+toneBin {
		t.Fatalf("spectrum peak=%d want centered tone bin %d", peak, iqWaterfallWindow/2+toneBin)
	}
	if snapshot.Records[0].Channel != 3 {
		t.Fatalf("audio record came from channel %d, want 3", snapshot.Records[0].Channel)
	}
	server, err := NewServer(h, "dual-iio-test")
	if err != nil {
		t.Fatal(err)
	}
	page := request(t, server.Handler(), "GET", "/?token=dual-iio-test")
	if page.Code != 200 || !strings.Contains(page.Body.String(), "ALIGNMENT_APPROXIMATE=true") || !strings.Contains(page.Body.String(), "Audio/spectrum alignment is approximate") {
		t.Fatalf("dual-IIO dashboard did not show alignment notice (status %d)", page.Code)
	}
	cancel()
	select {
	case err := <-done:
		if err != nil {
			t.Fatalf("dual capture cancellation returned error: %v", err)
		}
	case <-time.After(5 * time.Second):
		t.Fatal("dual IIO captures did not stop on cancellation")
	}
	gotIQ, err := os.ReadFile(rawCapturePath)
	if err != nil {
		t.Fatal(err)
	}
	if !bytes.Equal(gotIQ, iq[:8192]) {
		t.Fatalf("dual-IIO saved raw IQ differs from exact capped input prefix: bytes=%d", len(gotIQ))
	}
	if len(gotIQ)%int(rawIQSampleBytes) != 0 || len(gotIQ) > 8195 {
		t.Fatalf("dual-IIO saved %d bytes, not sample aligned and within limit", len(gotIQ))
	}
}

func TestFRSDualIIOKeepsAudioRunningAfterRawIQPersistenceFailure(t *testing.T) {
	if runtime.GOOS != "linux" {
		t.Skip("fake IIO command uses a POSIX shell")
	}
	dir := t.TempDir()
	audioPath := filepath.Join(dir, "audio.bin")
	iqPath := filepath.Join(dir, "iq.bin")
	script := filepath.Join(dir, "iio_readdev")

	var audio bytes.Buffer
	for sample := 0; sample < frsDMASamplesPerChunk; sample++ {
		for channel := 1; channel <= 22; channel += 2 {
			a, b := int16(0), int16(0)
			if channel == 3 {
				a = 5000
			}
			if channel+1 == 3 {
				b = 5000
			}
			audio.Write(packedTestWord(FRSRecord{Channel: channel, Sample: a}, FRSRecord{Channel: channel + 1, Sample: b}))
		}
	}
	if err := os.WriteFile(audioPath, audio.Bytes(), 0600); err != nil {
		t.Fatal(err)
	}
	const toneBin = 16
	const iqSamples = 1 << 14 // Exactly one 64 KiB raw-IQ reader block.
	iq := make([]byte, iqSamples*4)
	for n := 0; n < iqSamples; n++ {
		phase := 2 * math.Pi * toneBin * float64(n) / iqWaterfallWindow
		binary.LittleEndian.PutUint16(iq[n*4:], uint16(int16(math.Round(1024*math.Cos(phase)))))
		binary.LittleEndian.PutUint16(iq[n*4+2:], uint16(int16(math.Round(1024*math.Sin(phase)))))
	}
	if err := os.WriteFile(iqPath, iq, 0600); err != nil {
		t.Fatal(err)
	}
	// Delay audio delivery so the raw-IQ writer has already failed when the
	// independent FRS audio consumer begins receiving data.
	if err := os.WriteFile(script, []byte("#!/bin/sh\n"+
		"case \" $* \" in\n"+
		"  *' frs-audio data0 '*) sleep 0.2; cat \"$FRS_TEST_AUDIO\";;\n"+
		"  *) cat \"$FRS_TEST_IQ\";;\n"+
		"esac\nexec sleep 30\n"), 0700); err != nil {
		t.Fatal(err)
	}
	t.Setenv("FRS_TEST_AUDIO", audioPath)
	t.Setenv("FRS_TEST_IQ", iqPath)

	capture, err := NewRawIQCapture(filepath.Join(dir, "failed-capture.bin"), 131072,
		RawIQCaptureMetadata{SampleRate: frsReceiverSampleRate, CenterHz: defaultCenterHz, FullScale: 2048})
	if err != nil {
		t.Fatal(err)
	}
	capture.writer = &failAfterRawIQWriter{file: capture.file, remaining: 0, err: errors.New("simulated disk full")}

	h := NewHub()
	defer h.Close()
	ctx, cancel := context.WithCancel(context.Background())
	defer cancel()
	cfg := FRSDualIIOConfig{
		Audio: IIOConfig{Binary: script, URI: "ip:test", BufferSize: 256, Device: "frs-audio", ScanElements: []string{"data0"}},
		IQ:    IIOConfig{Binary: script, URI: "ip:test", BufferSize: 256, Device: "cf-ad9361-lpc", ScanElements: []string{"voltage0", "voltage1"}},
		FFT:   DefaultIQWaterfallConfig(), RawIQCapture: capture,
	}
	done := make(chan error, 1)
	go func() { done <- RunFRSDualIIO(ctx, cfg, h) }()

	deadline := time.Now().Add(5 * time.Second)
	var snapshot Snapshot
	var captureSnapshot RawIQCaptureSnapshot
	for time.Now().Before(deadline) {
		select {
		case err := <-done:
			cancel()
			t.Fatalf("dual-IIO ended on optional raw-IQ persistence failure before cancellation: %v", err)
		default:
		}
		snapshot = h.Snapshot()
		captureSnapshot, err = capture.Snapshot()
		if err == nil && captureSnapshot.PersistenceError != "" && len(snapshot.Frames) > 0 && len(snapshot.Records) > 0 {
			break
		}
		time.Sleep(10 * time.Millisecond)
	}
	if err != nil || captureSnapshot.PersistenceError == "" || captureSnapshot.Bytes != 0 || len(snapshot.Frames) == 0 || len(snapshot.Records) == 0 {
		t.Fatalf("dual-IIO did not isolate persistence failure: capture=%+v frames=%d records=%d err=%v", captureSnapshot, len(snapshot.Frames), len(snapshot.Records), err)
	}
	if snapshot.Records[0].Channel != 3 {
		t.Fatalf("independent audio consumer retained channel %d, want channel 3", snapshot.Records[0].Channel)
	}

	cancel()
	select {
	case err := <-done:
		if err != nil {
			t.Fatalf("dual-IIO shutdown after persistence failure: %v", err)
		}
	case <-time.After(5 * time.Second):
		t.Fatal("dual-IIO did not stop on context cancellation")
	}
	if err := capture.Close(); err != nil {
		t.Fatalf("close after isolated persistence error: %v", err)
	}
}
