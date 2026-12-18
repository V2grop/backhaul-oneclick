# XWSMUX / XTCPMUX v0.2.0 implementation notes

## Adaptive client-side session pool

For `xwsmux` and `xtcpmux`, the manager sets `adaptive_pool = true` by default. The client opens one carrier session per configured remote endpoint initially. The aggregate target grows by one session when active streams exceed 75% of the current pool capacity. It shrinks by one only after three consecutive samples below one-third of the capacity being removed.

- `connection_pool` remains the maximum sessions per remote endpoint.
- The adaptive controller samples every two seconds.
- Downscaling cancels the excess worker context, which closes its SMUX session and carrier cleanly.
- Explicit `adaptive_pool = false` preserves fixed-pool operation.
- Multiple remote endpoints retain at least one session each.

This is a bounded load-control policy. It does not inspect actual RTT or congestion window yet; thresholds require tuning from real benchmark data.

## Session scheduler

The server keeps least-active selection and rotates the first candidate for equal-load sessions. This avoids persistent first-entry preference when multiple sessions have identical active-stream counts.

## Stream-open deadline

The previous approach set a write deadline on the shared TCP carrier while opening a SMUX stream. That deadline applies to the entire carrier and can interrupt unrelated streams sharing it.

The new implementation runs the SMUX open in a bounded operation and does not mutate the shared carrier deadline. On timeout, the caller retires the affected session. The configured `[mux] stream_open_timeout` defaults to 5 seconds and accepts 1..60 seconds.

## Manager defaults

For XWSMUX and XTCPMUX, newly generated configurations now use:

- TCP_NODELAY enabled.
- TCP keepalive: 20 seconds.
- SMUX heartbeat: 5 seconds.
- SMUX heartbeat timeout: 15 seconds.
- Client retry base: 2 seconds with capped exponential backoff and jitter.
- Per-stream buffer: 1 MiB.
- Stream-open timeout: 5 seconds.
- Adaptive pool enabled.

Explicit operator settings continue to take precedence where supported.

## Validation

The manager's targeted transport-builder test passes with the new generated values. Bash syntax and Python compilation checks pass. The local execution environment only has Go 1.23.2, while the vendored module set requires Go 1.26+ (some vendored packages import newer standard-library packages); therefore the updated Go tests and binary build were not run locally. CI is configured for Go 1.27.2 and will run after the source archive is imported into this branch.

No throughput, latency or CPU improvement is claimed until the benchmark guide is run on the same two endpoints for baseline and optimized builds.
