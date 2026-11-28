package main

import (
	"errors"
	"testing"
)

func TestServiceExitCodeFailsOnUnexpectedRuntimeOrShutdownFailure(t *testing.T) {
	tests := []struct {
		name                string
		runtimeErr          error
		shutdownErr         error
		captureStopTimedOut bool
		want                int
	}{
		{name: "clean signal shutdown", want: 0},
		{name: "capture failed", runtimeErr: errors.New("IIO capture exited"), want: 1},
		{name: "listener failed", runtimeErr: errors.New("listen failed"), want: 1},
		{name: "HTTP shutdown failed", shutdownErr: errors.New("shutdown timed out"), want: 1},
		{name: "capture did not stop", captureStopTimedOut: true, want: 1},
	}
	for _, test := range tests {
		t.Run(test.name, func(t *testing.T) {
			if got := serviceExitCode(test.runtimeErr, test.shutdownErr, test.captureStopTimedOut); got != test.want {
				t.Fatalf("serviceExitCode()=%d want %d", got, test.want)
			}
		})
	}
}
