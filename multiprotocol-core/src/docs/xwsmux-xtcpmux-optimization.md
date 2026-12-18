# XWSMUX / XTCPMUX optimization overlay

This overlay keeps the full 0.1.0 protocol set and makes targeted changes to the
independent Go reconstruction. It does not claim compatibility with the
proprietary Backhaul Premium wire protocol. Both endpoints must run this
independent implementation.

## Protocols retained

- TCP: `tcp`, `tcpmux`, `xtcpmux`
- WebSocket: `ws`, `wss`, `wsmux`, `wssmux`, `xwsmux`
- Browser-shaped TLS carrier: `anytls` (not the separate AnyTLS application protocol)
- Routed tunnel: `tun` over TCP or IPX
- IPX profiles: `icmp`, `ipip`, `udp`, `tcp`, `gre`, `bip`

The transport names and IPX profiles remain as defined by the source project;
this overlay does not silently map one carrier to another.

## Changes in this overlay

1. `nodelay` is now tri-state in configuration. If omitted, mux transports
   default to TCP_NODELAY enabled; an explicit `nodelay = false` remains valid.
2. `xwsmux` and `xtcpmux` get conservative latency-oriented defaults when the
   operator has not supplied values: 20 s TCP keepalive, 5 s SMUX heartbeat,
   15 s heartbeat timeout, 2 s base reconnect interval, and 1 MiB stream buffer.
   Explicit TOML/JSON values continue to win.
3. Client reconnects use capped exponential backoff with +/-20% jitter and
   reset after a connection remains established for at least 30 seconds. This
   avoids synchronized reconnect storms across a connection pool.
4. SMUX stream creation is covered by the same absolute deadline as the first
   command record, preventing a blocked SYN write from hanging a forwarder.
5. TCP duplex copy buffers are reused through `sync.Pool`, reducing repeated
   per-flow allocations and garbage-collector pressure under connection churn.
6. Regression tests cover mux defaults, explicit TCP_NODELAY opt-out, and
   reconnect backoff bounds.
7. XWSMUX and XTCPMUX enable an adaptive client connection pool by default:
   it starts with one session per configured remote endpoint, scales up when active streams exceed 75% of
   current per-session capacity, and scales down only after three consecutive
   low-load samples. `connection_pool` remains the hard maximum; set
   `adaptive_pool = false` to retain a fixed pool.
8. The server-side session picker remains least-active, but rotates the first
   candidate on ties to avoid repeatedly selecting the same session.
9. SMUX stream creation has a bounded timeout. It deliberately does not set a
   write deadline on the shared carrier socket, because that deadline affects
   every multiplexed stream on that carrier. A timed-out stream-open retires
   the unhealthy session instead.

## Validation status

The archive's existing test report describes the unmodified 0.1.0 baseline.
The current environment has Go 1.23.2, while this source declares Go 1.26.0;
therefore the Go test suite and binary build cannot be honestly reported as
passing here. `gofmt` completed for changed Go files. The Python manager suite
started and passed its initial cases but did not complete within the available
execution window. Run the full commands below with Go 1.26+ before deployment.

```sh
GOTOOLCHAIN=local GOPROXY=off GOSUMDB=off go test -mod=vendor ./...
GOTOOLCHAIN=local GOPROXY=off GOSUMDB=off go test -race -mod=vendor ./...
python3 scripts/test-manager.py
sh scripts/build.sh
```

## Benchmark before claiming a speedup

Run the same two VPS endpoints, kernel, CPU limits, path and test duration for
both the unmodified 0.1.0 source and this overlay. Capture at least:

- TCP goodput in both directions (single and 16/64 concurrent streams)
- median, p95 and p99 RTT under idle and saturated load
- retransmits and packet loss
- CPU time per Gbit and peak RSS
- reconnect recovery time after a forced path interruption
- memory growth under long-lived concurrent streams

No throughput or latency percentage is claimed until these measurements are
collected on the actual deployment path.

Attribution and MIT licensing from the original source archive are retained.
