# Multi-protocol Core — XWSMUX / XTCPMUX optimization track

This branch is the integration track for the independent Go source bundle supplied in the conversation. It is intentionally isolated from the existing premium Backhaul scripts and binaries.

## Protocol inventory from the supplied source

- TCP stream: `tcp`
- TCP + SMUX: `tcpmux`, `xtcpmux`
- WebSocket framed stream: `ws`, `wss`
- WebSocket + SMUX raw stream: `wsmux`, `wssmux`, `xwsmux`
- Browser-shaped TLS carrier: `anytls` (not the separate AnyTLS application protocol)
- Routed tunnel: `tun` over TCP or IPX
- IPX profiles: `icmp`, `ipip`, `udp`, `tcp`, `gre`, `bip`

The protocol names and semantics are preserved from the supplied source. Both endpoints must use the independent implementation; it is not wire-compatible with the proprietary Backhaul Premium core.

## Import the full source

The complete source bundle, including vendored dependencies and all protocol implementations, is provided as a separate preview archive because the GitHub connector cannot upload a multi-megabyte local archive as a repository blob in one operation.

1. Download `backhaul-multiprotocol-core-v0.2.0-preview.zip` from the ChatGPT response.
2. Clone this repository and check out this branch.
3. Run:

```sh
bash scripts/import-multiprotocol-core.sh /path/to/backhaul-multiprotocol-xwsmux-xtcpmux-preview.zip
git add multiprotocol-core
git commit -m "Import independent multi-protocol Go core"
git push origin codex/multiprotocol-core-xwsmux-xtcpmux
```

The importer verifies the source layout, preserves the original MIT license and attribution, and refuses to overwrite an existing `multiprotocol-core/` directory.

## XWSMUX / XTCPMUX V0.2.0 optimization overlay

- Mux transports default to TCP_NODELAY enabled while preserving explicit `nodelay = false`.
- XWSMUX and XTCPMUX use conservative defaults for keepalive, heartbeat, reconnect interval and per-stream buffer size.
- Reconnect loops use capped exponential backoff with jitter and reset after a stable connection.
- SMUX stream-open is bounded without setting a deadline on the shared carrier socket (which would affect every multiplexed stream). A timed-out session is retired.
- Duplex copy buffers are reused with `sync.Pool` to reduce allocation churn.
- Adaptive client pool starts with one session per remote endpoint, scales up above 75% active-stream pressure, and scales down after three low-load samples. `connection_pool` is the hard per-endpoint maximum; `adaptive_pool = false` restores fixed-pool behavior.
- Server-side session selection is least-active with round-robin tie rotation.
- The manager emits optimized XWSMUX/XTCPMUX defaults: 20 s keepalive, 5 s heartbeat, 15 s heartbeat timeout, 2 s retry interval, 1 MiB stream buffer and 5 s stream-open timeout.

These are source-level changes, not claims of measured throughput improvement. The preview archive documents the exact changes and validation limits.

## Build and test after import

```sh
cd multiprotocol-core
GOTOOLCHAIN=local GOPROXY=off GOSUMDB=off go test -mod=vendor ./...
GOTOOLCHAIN=local GOPROXY=off GOSUMDB=off go test -race -mod=vendor ./...
python3 scripts/test-manager.py
sh scripts/build.sh
```

Go 1.26+ is required by the source module; CI uses Go 1.27.2. Run real two-endpoint benchmarks before using the optimized profiles in production.


## Social Browsing preset capacity correction

The BHMP Social Browsing menu preset intentionally uses the same validated XTCPMUX capacity profile as Fast (64 client carrier sessions, 512 streams per session, 32 KiB frames, 4 MiB receive buffer, 512 KiB stream buffer). The earlier 8 x 64 configuration exposed a local ceiling of only 512 streams and was too small for the observed workload. Social Browsing is therefore a Fast-compatible alias, not a separate claim of lower latency or lower CPU use. Apply the profile on both peers. The manager's status may report the underlying Fast tuning profile. The loopback suite includes Social in its standard run; use `python3 tests/mux_loopback.py /path/to/backhaul --capacity` for the optional 30,000-stream local stress test. This does not replace a real two-endpoint network test.


## Planned transport: XTCPMUX Hybrid / UDP Accelerator

The hybrid mode is specified separately in [docs/XTCPMUX-HYBRID-UDP-ARCHITECTURE.md](../docs/XTCPMUX-HYBRID-UDP-ARCHITECTURE.md).

This is a **design contract, not an available runtime transport yet**:
- XTCPMUX remains the TCP stream and control backbone.
- QUIC DATAGRAM over UDP is the preferred path for UDP flows.
- Optional framed UDP-over-XTCPMUX fallback preserves service when UDP is blocked.
- The existing `xtcpmux` mode and wire behavior must remain unchanged.

Do not expose `xtcpmux-hybrid` in the installer or production menu until the core parser, both endpoints, regression tests and real-network benchmarks support it.
