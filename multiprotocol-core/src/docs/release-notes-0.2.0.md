# 0.2.0 preview — XWSMUX / XTCPMUX performance track

## Added
- Adaptive client-side session pool for XWSMUX and XTCPMUX, with configured pool size as a hard cap.
- Three-sample scale-down hysteresis to avoid pool oscillation.
- Per-session cancellation on downscale so excess carriers are closed cleanly.
- Least-active server-side session selection with rotating tie-breaks.
- Bounded SMUX stream-open operation that avoids changing the shared carrier socket deadline.
- Explicit `adaptive_pool` and `stream_open_timeout` configuration fields.
- Benchmark harness for forward/reverse iperf3 runs at configurable stream parallelism.

## Manager defaults
- XWSMUX and XTCPMUX: adaptive pool enabled, TCP_NODELAY enabled, 20 s keepalive,
  5 s heartbeat, 15 s heartbeat timeout, 2 s base reconnect interval,
  1 MiB stream buffer and 5 s stream-open timeout.
- Explicit `adaptive_pool = false` and `nodelay = false` remain respected.

## Validation boundary
- Python manager targeted transport-builder test passes.
- Bash syntax and Python bytecode checks pass.
- Go source was formatted, but the current execution environment has Go 1.23.2;
  this module/vendor set requires Go 1.26+, so Go tests and binary build were not
  run here. The previous test report is the 0.1.0 baseline, not evidence for 0.2.0.
- No throughput or latency improvement is claimed before two-endpoint tests.
