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

1. Download `backhaul-multiprotocol-xwsmux-xtcpmux-preview.zip` from the ChatGPT response.
2. Clone this repository and check out this branch.
3. Run:

```sh
bash scripts/import-multiprotocol-core.sh /path/to/backhaul-multiprotocol-xwsmux-xtcpmux-preview.zip
git add multiprotocol-core
git commit -m "Import independent multi-protocol Go core"
git push origin codex/multiprotocol-core-xwsmux-xtcpmux
```

The importer verifies the source layout, preserves the original MIT license and attribution, and refuses to overwrite an existing `multiprotocol-core/` directory.

## XWSMUX / XTCPMUX optimization overlay in the preview archive

- Mux transports default to TCP_NODELAY enabled while preserving explicit `nodelay = false`.
- XWSMUX and XTCPMUX use conservative defaults for keepalive, heartbeat, reconnect interval and per-stream buffer size.
- Reconnect loops use capped exponential backoff with jitter and reset after a stable connection.
- SMUX stream-open writes receive a deadline, not only the first application record.
- Duplex copy buffers are reused with `sync.Pool` to reduce allocation churn.

These are source-level changes, not claims of measured throughput improvement. The preview archive documents the exact changes and validation limits.

## Build and test after import

```sh
cd multiprotocol-core
GOTOOLCHAIN=local GOPROXY=off GOSUMDB=off go test -mod=vendor ./...
GOTOOLCHAIN=local GOPROXY=off GOSUMDB=off go test -race -mod=vendor ./...
python3 scripts/test-manager.py
sh scripts/build.sh
```

Go 1.26+ is required by the source module. Run real two-endpoint benchmarks before using the optimized profiles in production.
