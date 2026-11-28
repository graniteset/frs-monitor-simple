package main

import (
	"errors"
	"fmt"
	"io"
	"log"
	"math"
	"os"
	"strconv"
	"strings"
	"sync"
)

const (
	rawIQSampleBytes            = int64(4) // signed little-endian int16 I followed by int16 Q
	rawIQPersistenceChunkBytes  = 16 * 1024
	defaultRawIQCaptureMaxBytes = int64(64 << 20)
	rawIQCaptureSampleFormat    = "s16le-iq-interleaved"
)

// RawIQCaptureMetadata describes the sample representation for a raw capture.
type RawIQCaptureMetadata struct {
	SampleRate int
	CenterHz   int64
	FullScale  float64
}

// RawIQCapture writes complete I/Q samples to one exclusively-created file.
// The configured byte limit is rounded down to a multiple of one complex
// sample. Once the limit is reached, writes are accepted but not stored so
// spectrum processing can continue without buffering the capture in memory.
type RawIQCapture struct {
	mu sync.Mutex

	path           string
	maxBytes       int64
	written        int64
	limitReached   bool
	metadata       RawIQCaptureMetadata
	file           *os.File
	writer         io.Writer
	syncFile       func() error
	closed         bool
	closeErr       error
	persistenceErr error
	pending        [4]byte
	pendingN       int
	tailDiscarded  int
}

type RawIQCaptureSnapshot struct {
	Path             string
	Bytes            int64
	MaxBytes         int64
	LimitReached     bool
	Closed           bool
	TailDiscarded    int
	PendingTail      int
	PersistenceError string
	Metadata         RawIQCaptureMetadata
}

// ValidateRawIQCaptureOptions rejects captures on sources that do not provide
// raw AD936x I/Q. It rounds a positive cap down to a complete I/Q sample.
func ValidateRawIQCaptureOptions(source, path string, maxBytes int64) (int64, error) {
	if maxBytes <= 0 {
		return 0, errors.New("raw-IQ capture byte limit must be positive")
	}
	limit := maxBytes - maxBytes%rawIQSampleBytes
	if limit < rawIQSampleBytes {
		return 0, fmt.Errorf("raw-IQ capture byte limit must allow at least one %d-byte complex sample", rawIQSampleBytes)
	}
	if strings.TrimSpace(path) == "" {
		return limit, nil
	}
	if source != "iq-iio" && source != "frs-dual-iio" {
		return 0, fmt.Errorf("-raw-iq-file is supported only with -source iq-iio or -source frs-dual-iio (not %q)", source)
	}
	return limit, nil
}

// NewRawIQCapture creates path with O_EXCL and mode 0600. Existing files are
// never truncated or replaced. The limit is rounded down to a sample boundary.
func NewRawIQCapture(path string, maxBytes int64, metadata RawIQCaptureMetadata) (*RawIQCapture, error) {
	if strings.TrimSpace(path) == "" {
		return nil, errors.New("raw-IQ capture file path is required")
	}
	limit, err := ValidateRawIQCaptureOptions("iq-iio", path, maxBytes)
	if err != nil {
		return nil, err
	}
	if metadata.SampleRate <= 0 {
		return nil, errors.New("raw-IQ capture sample rate must be positive")
	}
	if metadata.CenterHz <= 0 {
		return nil, errors.New("raw-IQ capture center frequency must be positive")
	}
	if math.IsNaN(metadata.FullScale) || math.IsInf(metadata.FullScale, 0) || metadata.FullScale <= 0 {
		return nil, errors.New("raw-IQ capture full-scale value must be finite and positive")
	}
	f, err := os.OpenFile(path, os.O_WRONLY|os.O_CREATE|os.O_EXCL, 0600)
	if err != nil {
		return nil, fmt.Errorf("create raw-IQ capture %q exclusively: %w", path, err)
	}
	return &RawIQCapture{path: path, maxBytes: limit, metadata: metadata, file: f, writer: f, syncFile: f.Sync}, nil
}

// Write implements io.Writer for io.TeeReader. It stores only complete I/Q
// samples. A partial sample is held in a fixed four-byte scratch area until
// the next read; it is not included in any download snapshot.
func (c *RawIQCapture) Write(p []byte) (int, error) {
	if len(p) == 0 {
		return 0, nil
	}
	inputLen := len(p)
	c.mu.Lock()
	defer c.mu.Unlock()
	if c.persistenceErr != nil {
		return inputLen, nil
	}
	if c.closed {
		return 0, os.ErrClosed
	}
	if c.written >= c.maxBytes {
		c.limitReached = true
		return inputLen, nil
	}

	if c.pendingN > 0 {
		need := int(rawIQSampleBytes) - c.pendingN
		if len(p) < need {
			copy(c.pending[c.pendingN:], p)
			c.pendingN += len(p)
			return inputLen, nil
		}
		copy(c.pending[c.pendingN:], p[:need])
		if err := c.writeSamples(c.pending[:]); err != nil {
			c.failPersistenceLocked(err)
			return inputLen, nil
		}
		c.pendingN = 0
		p = p[need:]
		if c.written == c.maxBytes {
			c.limitReached = true
			return inputLen, nil
		}
	}

	aligned := len(p) - len(p)%int(rawIQSampleBytes)
	remaining := c.maxBytes - c.written
	toWrite := aligned
	if int64(toWrite) > remaining {
		toWrite = int(remaining)
	}
	toWrite -= toWrite % int(rawIQSampleBytes)
	if toWrite > 0 {
		if err := c.writeSamples(p[:toWrite]); err != nil {
			c.failPersistenceLocked(err)
			return inputLen, nil
		}
		p = p[toWrite:]
	}
	if c.written == c.maxBytes {
		c.limitReached = true
		return inputLen, nil
	}
	if len(p) > 0 {
		copy(c.pending[:], p)
		c.pendingN = len(p)
	}
	return inputLen, nil
}

func (c *RawIQCapture) writeSamples(samples []byte) error {
	if len(samples)%int(rawIQSampleBytes) != 0 {
		return errors.New("internal raw-IQ capture alignment error")
	}
	for len(samples) > 0 {
		chunkLen := min(len(samples), rawIQPersistenceChunkBytes)
		chunkLen -= chunkLen % int(rawIQSampleBytes)
		chunk := samples[:chunkLen]
		start := c.written
		for len(chunk) > 0 {
			n, err := c.writer.Write(chunk)
			if n < 0 || n > len(chunk) {
				err = errors.New("raw-IQ capture writer returned an invalid byte count")
				n = 0
			}
			if n > 0 {
				chunk = chunk[n:]
			}
			if err != nil || n == 0 {
				if err == nil {
					err = io.ErrShortWrite
				}
				// A failed short write must not leave a non-sample-aligned tail.
				// Restore the file to the last fully committed chunk boundary.
				rollbackErr := c.file.Truncate(start)
				_, seekErr := c.file.Seek(start, io.SeekStart)
				return errors.Join(fmt.Errorf("write raw-IQ capture: %w", err), rollbackErr, seekErr)
			}
		}
		c.written += int64(chunkLen)
		samples = samples[chunkLen:]
	}
	return nil
}

func (c *RawIQCapture) failPersistenceLocked(err error) {
	if c.persistenceErr == nil {
		c.persistenceErr = err
	}
	if c.pendingN > 0 {
		c.tailDiscarded += c.pendingN
		c.pendingN = 0
	}
	if !c.closed {
		if truncateErr := c.file.Truncate(c.written); truncateErr != nil {
			c.persistenceErr = errors.Join(c.persistenceErr, fmt.Errorf("truncate raw-IQ capture to safe prefix: %w", truncateErr))
		}
		if _, seekErr := c.file.Seek(c.written, io.SeekStart); seekErr != nil {
			c.persistenceErr = errors.Join(c.persistenceErr, fmt.Errorf("seek raw-IQ capture to safe prefix: %w", seekErr))
		}
		if closeErr := c.file.Close(); closeErr != nil {
			c.persistenceErr = errors.Join(c.persistenceErr, fmt.Errorf("close failed raw-IQ capture: %w", closeErr))
		}
		c.closed = true
	}
	log.Printf("raw-IQ capture persistence stopped after %d sample-aligned bytes: %v; FFT/audio capture continues", c.written, c.persistenceErr)
}

// Close syncs and closes the capture file. Any trailing bytes that do not form
// a full I/Q sample are discarded and reported in subsequent download headers.
func (c *RawIQCapture) Close() error {
	c.mu.Lock()
	defer c.mu.Unlock()
	if c.closed {
		return c.closeErr
	}
	c.closed = true
	c.tailDiscarded = c.pendingN
	c.pendingN = 0
	if err := c.syncFile(); err != nil {
		c.persistenceErr = errors.Join(c.persistenceErr, fmt.Errorf("sync raw-IQ capture: %w", err))
		c.closeErr = errors.Join(c.closeErr, c.persistenceErr)
	}
	if err := c.file.Close(); err != nil {
		closeErr := fmt.Errorf("close raw-IQ capture: %w", err)
		c.persistenceErr = errors.Join(c.persistenceErr, closeErr)
		c.closeErr = errors.Join(c.closeErr, closeErr)
	}
	if c.persistenceErr != nil {
		log.Printf("raw-IQ capture finalized with a persistence error after %d sample-aligned bytes: %v", c.written, c.persistenceErr)
	}
	return c.closeErr
}

func (c *RawIQCapture) isClosed() bool {
	c.mu.Lock()
	defer c.mu.Unlock()
	return c.closed
}

// Snapshot returns a stable byte-count boundary for a streaming HTTP download.
// The handler reads only this length, even as capture continues appending later
// samples. Final durability is handled by Close, not by each download request.
func (c *RawIQCapture) Snapshot() (RawIQCaptureSnapshot, error) {
	c.mu.Lock()
	defer c.mu.Unlock()
	if !c.closed && c.persistenceErr == nil {
		if err := c.syncFile(); err != nil {
			c.failPersistenceLocked(fmt.Errorf("sync raw-IQ capture: %w", err))
		}
	}
	var info os.FileInfo
	var err error
	if c.closed {
		info, err = os.Stat(c.path)
	} else {
		info, err = c.file.Stat()
	}
	if err != nil {
		return RawIQCaptureSnapshot{}, fmt.Errorf("inspect raw-IQ capture: %w", err)
	}
	if info.Size() < c.written && c.persistenceErr == nil {
		c.failPersistenceLocked(fmt.Errorf("raw-IQ capture file shortened below committed prefix (%d < %d bytes)", info.Size(), c.written))
	}
	safeBytes := min(info.Size(), c.written)
	safeBytes -= safeBytes % rawIQSampleBytes
	return RawIQCaptureSnapshot{Path: c.path, Bytes: safeBytes, MaxBytes: c.maxBytes,
		LimitReached: c.limitReached, Closed: c.closed, TailDiscarded: c.tailDiscarded, PendingTail: c.pendingN,
		Metadata: c.metadata, PersistenceError: persistenceErrorString(c.persistenceErr)}, nil
}

func persistenceErrorString(err error) string {
	if err == nil {
		return ""
	}
	return strings.ReplaceAll(strings.ReplaceAll(err.Error(), "\r", " "), "\n", " ")
}

func (s RawIQCaptureSnapshot) sampleRateHeader() string { return strconv.Itoa(s.Metadata.SampleRate) }
func (s RawIQCaptureSnapshot) centerHeader() string {
	return strconv.FormatInt(s.Metadata.CenterHz, 10)
}
func (s RawIQCaptureSnapshot) fullScaleHeader() string {
	return strconv.FormatFloat(s.Metadata.FullScale, 'g', -1, 64)
}
