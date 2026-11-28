package main

import (
	"math"
	"testing"
)

func TestHubFrameRingKeepsNewestRowsInChronologicalOrder(t *testing.T) {
	h := NewHub()
	defer h.Close()
	row := make([]byte, defaultFFTBins)
	for seq := int64(1); seq <= maxFrames+3; seq++ {
		row[0] = byte(seq)
		if err := h.AddFrame(Frame{Seq: seq, Time: float64(seq), Row: row}); err != nil {
			t.Fatalf("AddFrame(%d): %v", seq, err)
		}
	}

	snapshot := h.Snapshot()
	if got, want := len(snapshot.Frames), maxFrames; got != want {
		t.Fatalf("retained frame count = %d, want %d", got, want)
	}
	if got, want := snapshot.Frames[0].Seq, int64(4); got != want {
		t.Fatalf("oldest retained sequence = %d, want %d", got, want)
	}
	if got, want := snapshot.Frames[len(snapshot.Frames)-1].Seq, int64(maxFrames+3); got != want {
		t.Fatalf("newest retained sequence = %d, want %d", got, want)
	}
	for i := 1; i < len(snapshot.Frames); i++ {
		if snapshot.Frames[i].Seq != snapshot.Frames[i-1].Seq+1 {
			t.Fatalf("sequence order breaks at %d: %d then %d", i, snapshot.Frames[i-1].Seq, snapshot.Frames[i].Seq)
		}
	}

	frames, _, more, timeline := h.History(math.Inf(1), 2)
	if len(frames) != 2 || frames[0].Seq != int64(maxFrames+2) || frames[1].Seq != int64(maxFrames+3) {
		t.Fatalf("History tail = %#v, want last two rows", frames)
	}
	if !more || timeline.Start != 4 || timeline.End != float64(maxFrames+3) {
		t.Fatalf("unexpected ring timeline: more=%v timeline=%+v", more, timeline)
	}
	if got := snapshot.Frames[0].Row[0]; got != byte(4) {
		t.Fatalf("first retained row was overwritten: got %d, want %d", got, byte(4))
	}
}

func BenchmarkHubAddFrameAtCapacity(b *testing.B) {
	h := NewHub()
	defer h.Close()
	row := make([]byte, defaultFFTBins)
	for seq := int64(1); seq <= maxFrames; seq++ {
		if err := h.AddFrame(Frame{Seq: seq, Time: float64(seq), Row: row}); err != nil {
			b.Fatalf("fill history at %d: %v", seq, err)
		}
	}
	frame := Frame{Seq: maxFrames, Time: float64(maxFrames), Row: row}
	b.ReportAllocs()
	b.ResetTimer()
	for n := 0; n < b.N; n++ {
		frame.Seq++
		frame.Time++
		if err := h.AddFrame(frame); err != nil {
			b.Fatal(err)
		}
	}
}
