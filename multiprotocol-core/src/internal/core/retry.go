package core

import (
	"math/rand"
	"time"
)

const maxReconnectDelay = 30 * time.Second

// retryDelay applies capped exponential backoff with bounded jitter. It avoids
// synchronized reconnect storms when several pooled sessions fail together.
func retryDelay(base time.Duration, failures int) time.Duration {
	if base <= 0 {
		base = time.Second
	}
	if failures < 0 {
		failures = 0
	}
	delay := base
	for i := 0; i < failures && delay < maxReconnectDelay; i++ {
		if delay > maxReconnectDelay/2 {
			delay = maxReconnectDelay
			break
		}
		delay *= 2
	}
	if delay > maxReconnectDelay {
		delay = maxReconnectDelay
	}
	spread := delay / 5 // +/- 20 percent
	if spread <= 0 {
		return delay
	}
	jitter := time.Duration(rand.Int63n(int64(2*spread)+1)) - spread
	delay += jitter
	if delay < time.Millisecond {
		delay = time.Millisecond
	}
	if delay > maxReconnectDelay {
		delay = maxReconnectDelay
	}
	return delay
}
