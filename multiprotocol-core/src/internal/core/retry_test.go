package core

import (
	"testing"
	"time"
)

func TestRetryDelayIsPositiveBoundedAndBacksOff(t *testing.T) {
	base := 2 * time.Second
	var previous time.Duration
	for failures := 0; failures < 12; failures++ {
		d := retryDelay(base, failures)
		if d <= 0 || d > maxReconnectDelay {
			t.Fatalf("retry delay out of bounds at attempt %d: %s", failures, d)
		}
		if failures > 1 && d < previous*2/3 {
			t.Fatalf("unexpected backoff regression at attempt %d: previous=%s current=%s", failures, previous, d)
		}
		previous = d
	}
}

func TestRetryDelayCapsAtThirtySeconds(t *testing.T) {
	for i := 0; i < 20; i++ {
		d := retryDelay(10*time.Second, i)
		if d > maxReconnectDelay {
			t.Fatalf("retry delay exceeded cap: %s", d)
		}
	}
}

func TestAdaptivePoolScalesUpAndHysteresisScalesDown(t *testing.T) {
	current, underloaded := 1, 0
	current, underloaded = nextAdaptivePoolTarget(current, 1, 4, 49, 64, underloaded)
	if current != 2 || underloaded != 0 {
		t.Fatalf("expected scale-up to 2, got target=%d underloaded=%d", current, underloaded)
	}
	for i := 0; i < 2; i++ {
		current, underloaded = nextAdaptivePoolTarget(current, 1, 4, 0, 64, underloaded)
		if current != 2 {
			t.Fatalf("pool scaled down before hysteresis: %d", current)
		}
	}
	current, underloaded = nextAdaptivePoolTarget(current, 1, 4, 0, 64, underloaded)
	if current != 1 || underloaded != 0 {
		t.Fatalf("expected scale-down after three low-load samples, got target=%d underloaded=%d", current, underloaded)
	}
}

func TestAdaptivePoolRespectsMaximumAndMinimum(t *testing.T) {
	current, underloaded := nextAdaptivePoolTarget(4, 1, 4, 10000, 64, 0)
	if current != 4 || underloaded != 0 {
		t.Fatalf("maximum not respected: %d", current)
	}
	current, underloaded = nextAdaptivePoolTarget(0, 2, 1, 0, 64, 0)
	if current != 2 || underloaded != 0 {
		t.Fatalf("minimum not respected: %d", current)
	}
}
