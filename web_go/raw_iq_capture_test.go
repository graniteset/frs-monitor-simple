package main

import (
	"bytes"
	"context"
	"errors"
	"net/http"
	"net/http/httptest"
	"os"
	"path/filepath"
	"runtime"
	"strings"
	"testing"
	"time"
)

func TestRawIQCaptureStoresExactSampleAlignedPrefix(t *testing.T) {
	path := filepath.Join(t.TempDir(), "raw-iq.bin")
	input := make([]byte, 24)
	for i := range input {
		input[i] = byte(i)
	}
	capture, err := NewRawIQCapture(path, 15, RawIQCaptureMetadata{
		SampleRate: 6400000, CenterHz: 465125000, FullScale: 2048,
	})
	if err != nil {
		t.Fatal(err)
	}
	for _, chunk := range [][]byte{input[:3], input[3:5], input[5:12], input[12:]} {
		if n, err := capture.Write(chunk); err != nil || n != len(chunk) {
			t.Fatalf("Write()=(%d,%v), want (%d,nil)", n, err, len(chunk))
		}
	}
	if err := capture.Close(); err != nil {
		t.Fatal(err)
	}
	got, err := os.ReadFile(path)
	if err != nil {
		t.Fatal(err)
	}
	if !bytes.Equal(got, input[:12]) {
		t.Fatalf("stored bytes=%v want exact first 12 bytes %v", got, input[:12])
	}
	if len(got)%int(rawIQSampleBytes) != 0 || len(got) > 15 {
		t.Fatalf("capture length %d is not sample aligned and within cap", len(got))
	}
	info, err := os.Stat(path)
	if err != nil {
		t.Fatal(err)
	}
	if got := info.Mode().Perm(); got != 0600 {
		t.Fatalf("capture mode=%#o want 0600", got)
	}
	snapshot, err := capture.Snapshot()
	if err != nil {
		t.Fatal(err)
	}
	if snapshot.Bytes != 12 || snapshot.MaxBytes != 12 || !snapshot.LimitReached || !snapshot.Closed {
		t.Fatalf("unexpected capture snapshot: %+v", snapshot)
	}
}

func TestRawIQCaptureExclusivelyCreatesAndNeverOverwrites(t *testing.T) {
	path := filepath.Join(t.TempDir(), "existing.bin")
	original := []byte("preserve this file")
	if err := os.WriteFile(path, original, 0644); err != nil {
		t.Fatal(err)
	}
	if _, err := NewRawIQCapture(path, 16, RawIQCaptureMetadata{SampleRate: 1, CenterHz: 1, FullScale: 1}); !errors.Is(err, os.ErrExist) {
		t.Fatalf("existing target should be refused, got %v", err)
	}
	got, err := os.ReadFile(path)
	if err != nil {
		t.Fatal(err)
	}
	if !bytes.Equal(got, original) {
		t.Fatalf("existing file changed: %q", got)
	}
}

func TestRawIQCaptureDiscardsIncompletePairAndReportsIt(t *testing.T) {
	capture, err := NewRawIQCapture(filepath.Join(t.TempDir(), "partial.bin"), 16,
		RawIQCaptureMetadata{SampleRate: 6400000, CenterHz: 465125000, FullScale: 2048})
	if err != nil {
		t.Fatal(err)
	}
	if n, err := capture.Write([]byte{1, 2, 3, 4, 5}); err != nil || n != 5 {
		t.Fatalf("Write()=(%d,%v)", n, err)
	}
	snapshot, err := capture.Snapshot()
	if err != nil {
		t.Fatal(err)
	}
	if snapshot.Bytes != 4 || snapshot.PendingTail != 1 || snapshot.TailDiscarded != 0 {
		t.Fatalf("partial tail included or not reported: %+v", snapshot)
	}
	if err := capture.Close(); err != nil {
		t.Fatal(err)
	}
	snapshot, err = capture.Snapshot()
	if err != nil || snapshot.TailDiscarded != 1 {
		t.Fatalf("closed capture did not report its discarded tail: %+v, err=%v", snapshot, err)
	}
	got, err := os.ReadFile(snapshot.Path)
	if err != nil || !bytes.Equal(got, []byte{1, 2, 3, 4}) {
		t.Fatalf("partial capture=%v, err=%v", got, err)
	}
}

func TestRawIQCaptureRejectsUnsafeLimitsAndIncompatibleSources(t *testing.T) {
	for _, limit := range []int64{0, -4, 3} {
		if _, err := ValidateRawIQCaptureOptions("iq-iio", "capture.bin", limit); err == nil {
			t.Errorf("accepted invalid byte limit %d", limit)
		}
	}
	for _, source := range []string{"synthetic", "fixture", "frs-dma", "frs-iio"} {
		if _, err := ValidateRawIQCaptureOptions(source, "capture.bin", 4096); err == nil {
			t.Errorf("accepted raw-IQ file for incompatible source %q", source)
		}
	}
	for _, source := range []string{"iq-iio", "frs-dual-iio"} {
		got, err := ValidateRawIQCaptureOptions(source, "capture.bin", 4099)
		if err != nil || got != 4096 {
			t.Errorf("source %q limit=%d err=%v; want sample-aligned 4096", source, got, err)
		}
	}
	if got, err := ValidateRawIQCaptureOptions("synthetic", "", defaultRawIQCaptureMaxBytes); err != nil || got != defaultRawIQCaptureMaxBytes {
		t.Fatalf("omitted capture should leave default limit valid, got %d, %v", got, err)
	}
}

func TestRawIQDownloadIsOptionalAuthenticatedAndCarriesMetadata(t *testing.T) {
	dir := t.TempDir()
	path := filepath.Join(dir, "download.bin")
	data := []byte{1, 2, 3, 4, 5, 6, 7, 8}
	capture, err := NewRawIQCapture(path, 16, RawIQCaptureMetadata{
		SampleRate: 6400000, CenterHz: 465125000, FullScale: 2048,
	})
	if err != nil {
		t.Fatal(err)
	}
	if _, err := capture.Write(data); err != nil {
		t.Fatal(err)
	}
	if err := capture.Close(); err != nil {
		t.Fatal(err)
	}
	hub := NewHub()
	defer hub.Close()

	withoutCapture, err := NewServer(hub, "iq-download-test")
	if err != nil {
		t.Fatal(err)
	}
	if got := request(t, withoutCapture.Handler(), http.MethodGet, "/api/raw-iq?token=iq-download-test").Code; got != http.StatusNotFound {
		t.Fatalf("raw-IQ route without configured file returned %d, want 404", got)
	}

	server, err := NewServer(hub, "iq-download-test", capture)
	if err != nil {
		t.Fatal(err)
	}
	handler := server.Handler()
	if got := request(t, handler, http.MethodGet, "/api/raw-iq").Code; got != http.StatusForbidden {
		t.Fatalf("unauthenticated raw-IQ download status=%d", got)
	}
	if got := request(t, handler, http.MethodPost, "/api/raw-iq?token=iq-download-test").Code; got != http.StatusMethodNotAllowed {
		t.Fatalf("raw-IQ download accepted non-GET with status=%d", got)
	}
	w := request(t, handler, http.MethodGet, "/api/raw-iq?token=iq-download-test")
	if w.Code != http.StatusOK || !bytes.Equal(w.Body.Bytes(), data) {
		t.Fatalf("raw-IQ body/status=%v/%d want %v/200", w.Body.Bytes(), w.Code, data)
	}
	for name, want := range map[string]string{
		"Content-Type":                          "application/octet-stream",
		"Content-Length":                        "8",
		"Content-Disposition":                   `attachment; filename="raw-iq-s16le-iq.bin"`,
		"X-IQ-Sample-Format":                    rawIQCaptureSampleFormat,
		"X-IQ-Sample-Rate-Hz":                   "6400000",
		"X-IQ-Center-Frequency-Hz":              "465125000",
		"X-IQ-Full-Scale":                       "2048",
		"X-IQ-Capture-Max-Bytes":                "16",
		"X-IQ-Capture-State":                    "stopped",
		"X-IQ-Capture-Limit-Reached":            "false",
		"X-IQ-Capture-Trailing-Bytes-Discarded": "0",
		"X-IQ-Capture-Pending-Tail-Bytes":       "0",
	} {
		if got := w.Header().Get(name); got != want {
			t.Errorf("header %s=%q want %q", name, got, want)
		}
	}
}

type appendOnHeaderRecorder struct {
	*httptest.ResponseRecorder
	append func()
}

func (w *appendOnHeaderRecorder) WriteHeader(code int) {
	if w.append != nil {
		w.append()
		w.append = nil
	}
	w.ResponseRecorder.WriteHeader(code)
}

func TestRawIQDownloadStreamsOnlyItsStableSnapshotWhileCaptureContinues(t *testing.T) {
	capture, err := NewRawIQCapture(filepath.Join(t.TempDir(), "live.bin"), 16,
		RawIQCaptureMetadata{SampleRate: 6400000, CenterHz: 465125000, FullScale: 2048})
	if err != nil {
		t.Fatal(err)
	}
	first := []byte{1, 2, 3, 4}
	second := []byte{5, 6, 7, 8}
	if _, err := capture.Write(first); err != nil {
		t.Fatal(err)
	}
	hub := NewHub()
	defer hub.Close()
	server, err := NewServer(hub, "stable-snapshot", capture)
	if err != nil {
		t.Fatal(err)
	}
	base := httptest.NewRecorder()
	w := &appendOnHeaderRecorder{ResponseRecorder: base, append: func() {
		if _, err := capture.Write(second); err != nil {
			t.Errorf("append during download: %v", err)
		}
	}}
	r := httptest.NewRequest("GET", "/api/raw-iq?token=stable-snapshot", nil)
	server.Handler().ServeHTTP(w, r)
	if w.Code != 200 || w.Header().Get("Content-Length") != "4" || !bytes.Equal(w.Body.Bytes(), first) {
		t.Fatalf("download was not bounded to pre-append snapshot: code=%d length=%q body=%v", w.Code, w.Header().Get("Content-Length"), w.Body.Bytes())
	}
	snapshot, err := capture.Snapshot()
	if err != nil || snapshot.Bytes != 8 {
		t.Fatalf("capture did not continue after snapshot: %+v err=%v", snapshot, err)
	}
	if err := capture.Close(); err != nil {
		t.Fatal(err)
	}
}

func TestRawIQDownloadPreservesPrefixWhenSnapshotSyncFails(t *testing.T) {
	capture, err := NewRawIQCapture(filepath.Join(t.TempDir(), "sync-failure.bin"), 32,
		RawIQCaptureMetadata{SampleRate: 6400000, CenterHz: 465125000, FullScale: 2048})
	if err != nil {
		t.Fatal(err)
	}
	prefix := []byte{1, 2, 3, 4, 5, 6, 7, 8}
	if _, err := capture.Write(prefix); err != nil {
		t.Fatal(err)
	}
	capture.syncFile = func() error { return errors.New("simulated sync failure") }
	hub := NewHub()
	defer hub.Close()
	server, err := NewServer(hub, "sync-failure", capture)
	if err != nil {
		t.Fatal(err)
	}
	w := request(t, server.Handler(), http.MethodGet, "/api/raw-iq?token=sync-failure")
	if w.Code != http.StatusOK || !bytes.Equal(w.Body.Bytes(), prefix) || w.Header().Get("X-IQ-Capture-State") != "persistence-error" || !strings.Contains(w.Header().Get("X-IQ-Capture-Error"), "simulated sync failure") {
		t.Fatalf("sync failure did not yield a readable prefix and error status: code=%d body=%v state=%q error=%q", w.Code, w.Body.Bytes(), w.Header().Get("X-IQ-Capture-State"), w.Header().Get("X-IQ-Capture-Error"))
	}
	if n, err := capture.Write([]byte{9, 10, 11, 12}); err != nil || n != 4 {
		t.Fatalf("stream should continue without persistence after sync failure: Write()=(%d,%v)", n, err)
	}
	snapshot, err := capture.Snapshot()
	if err != nil || snapshot.Bytes != int64(len(prefix)) || snapshot.PersistenceError == "" {
		t.Fatalf("sync-failed prefix changed or error lost: %+v err=%v", snapshot, err)
	}
}

type failAfterRawIQWriter struct {
	file      *os.File
	remaining int64
	err       error
}

func (w *failAfterRawIQWriter) Write(p []byte) (int, error) {
	if w.remaining == 0 {
		return 0, w.err
	}
	count := len(p)
	if int64(count) > w.remaining {
		count = int(w.remaining)
	}
	n, err := w.file.Write(p[:count])
	w.remaining -= int64(n)
	return n, err
}

func TestRawIQDiskWriteFailureStopsOnlyPersistenceAndPrefixDownloads(t *testing.T) {
	if runtime.GOOS != "linux" {
		t.Skip("fake IIO command uses a POSIX shell")
	}
	dir := t.TempDir()
	dataPath := filepath.Join(dir, "input.bin")
	script := filepath.Join(dir, "iio_readdev")
	input := make([]byte, 32768*4)
	for i := range input {
		input[i] = byte(i % 251)
	}
	if err := os.WriteFile(dataPath, input, 0600); err != nil {
		t.Fatal(err)
	}
	if err := os.WriteFile(script, []byte("#!/bin/sh\ncat \"$RAW_IQ_FAIL_DATA\"\nexec sleep 30\n"), 0700); err != nil {
		t.Fatal(err)
	}
	t.Setenv("RAW_IQ_FAIL_DATA", dataPath)
	capture, err := NewRawIQCapture(filepath.Join(dir, "capture.bin"), 131072,
		RawIQCaptureMetadata{SampleRate: 100000, CenterHz: 465125000, FullScale: 2048})
	if err != nil {
		t.Fatal(err)
	}
	capture.writer = &failAfterRawIQWriter{file: capture.file, remaining: 32768, err: errors.New("simulated disk full")}
	h := NewHub()
	defer h.Close()
	fft, err := NewIQWaterfallIngestor(h, IQWaterfallConfig{
		CenterHz: defaultCenterHz, SampleRate: 100000, HopSamples: 2000, FullScale: 2048,
	})
	if err != nil {
		t.Fatal(err)
	}
	ctx, cancel := context.WithCancel(context.Background())
	done := make(chan error, 1)
	go func() {
		done <- RunRawIQIIOWithCapture(ctx, IIOConfig{Binary: script, URI: "ip:test", BufferSize: 16}, fft, capture)
	}()
	deadline := time.Now().Add(5 * time.Second)
	var snapshot RawIQCaptureSnapshot
	for time.Now().Before(deadline) {
		snapshot, err = capture.Snapshot()
		if err == nil && snapshot.PersistenceError != "" && len(h.Snapshot().Frames) >= 10 {
			break
		}
		time.Sleep(10 * time.Millisecond)
	}
	if err != nil || snapshot.PersistenceError == "" || len(h.Snapshot().Frames) < 10 {
		cancel()
		t.Fatalf("disk failure stopped stream or was not visible: snapshot=%+v frames=%d err=%v", snapshot, len(h.Snapshot().Frames), err)
	}
	server, err := NewServer(h, "disk-error-download", capture)
	if err != nil {
		cancel()
		t.Fatal(err)
	}
	w := request(t, server.Handler(), http.MethodGet, "/api/raw-iq?token=disk-error-download")
	if w.Code != http.StatusOK || w.Header().Get("X-IQ-Capture-State") != "persistence-error" || !strings.Contains(w.Header().Get("X-IQ-Capture-Error"), "simulated disk full") {
		cancel()
		t.Fatalf("download did not expose persistence failure: status=%d state=%q error=%q", w.Code, w.Header().Get("X-IQ-Capture-State"), w.Header().Get("X-IQ-Capture-Error"))
	}
	if len(w.Body.Bytes()) != 32768 || len(w.Body.Bytes())%int(rawIQSampleBytes) != 0 || !bytes.Equal(w.Body.Bytes(), input[:32768]) {
		cancel()
		t.Fatalf("download did not preserve exact aligned prefix: size=%d", len(w.Body.Bytes()))
	}
	select {
	case err := <-done:
		cancel()
		if err != nil {
			t.Fatalf("raw-IQ ingest failed after file persistence stopped: %v", err)
		}
	case <-time.After(50 * time.Millisecond):
		cancel()
		select {
		case err := <-done:
			if err != nil {
				t.Fatalf("raw-IQ ingest failed on normal cancellation: %v", err)
			}
		case <-time.After(4 * time.Second):
			t.Fatal("raw-IQ process did not stop on cancellation after persistence failure")
		}
	}
}
