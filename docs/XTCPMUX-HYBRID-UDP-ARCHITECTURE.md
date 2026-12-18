# XTCPMUX Hybrid UDP Accelerator — Architecture Proposal

Status: design specification only. This document does not claim that a runnable hybrid transport is present in the current core. The existing `xtcpmux` implementation and its wire format must remain unchanged until the new data plane passes the acceptance tests below.

## Product definition

Add a new selectable tunnel mode named `xtcpmux-hybrid` (display name: **XTCPMUX Hybrid / UDP Accelerator**).

This is a dual-path transport under one logical tunnel:

- **XTCPMUX remains the reliable TCP path** and the compatibility/control backbone.
- **QUIC over UDP with QUIC DATAGRAM (RFC 9221) is the accelerated path for UDP flows.**
- The manager owns one tunnel profile, one peer identity and one set of flow policies. It starts and monitors both paths as a coordinated pair.

It is not a UDP-only tunnel, does not replace XTCPMUX, and must not silently change existing `xtcpmux` configurations.

## Traffic policy

| Traffic | Preferred path | Fallback |
|---|---|---|
| TCP streams | Existing XTCPMUX/SMUX | Existing XTCPMUX reconnect behavior |
| UDP datagrams | QUIC DATAGRAM over UDP | Encapsulated datagram frames over XTCPMUX, if fallback is enabled |
| Control, authentication, health, path negotiation | XTCPMUX control channel | Reconnect XTCPMUX; do not depend on the UDP path to manage itself |

Flow selection is sticky for the lifetime of a flow. Do not reorder packets by moving an active flow between paths. On a path transition, drain or expire the old flow mapping, then move the flow at a defined boundary. An operator may disable TCP fallback for latency-sensitive UDP workloads.

## Components

1. **Hybrid coordinator**
   - Creates and owns the XTCPMUX control session and the QUIC UDP session.
   - Negotiates protocol version, capabilities, tunnel ID, peer identity, MTU ceiling and fallback policy.
   - Publishes a single health/status view with separate counters for both paths.

2. **XTCPMUX adapter**
   - Reuses the existing XTCPMUX listener, dialer, authentication and stream multiplexing implementation.
   - Carries ordinary TCP streams and reliable control messages.
   - Carries framed UDP datagrams only when UDP fallback is explicitly enabled.

3. **QUIC UDP adapter**
   - Uses a maintained QUIC implementation with TLS 1.3 and QUIC DATAGRAM support.
   - Uses QUIC DATAGRAM for UDP payloads; do not implement a custom reliability layer over UDP.
   - Uses QUIC congestion control, pacing, path validation and connection migration supplied by the QUIC stack.
   - Uses QUIC streams only for QUIC-local setup that cannot be carried by the XTCPMUX control channel; avoid duplicating the control plane.

4. **Flow dispatcher**
   - Keeps TCP and UDP flow tables separate.
   - Preserves UDP datagram boundaries, source/destination metadata and per-flow affinity.
   - Applies bounded queues, backpressure and per-peer limits. Never allow an unbounded UDP queue to consume memory during congestion.

## Session establishment

1. Start the existing XTCPMUX connection and authenticate the peer using the current tunnel identity/token mechanism.
2. Exchange hybrid capability and policy negotiation over the authenticated XTCPMUX control channel.
3. Probe the configured UDP endpoint and establish QUIC with TLS 1.3. Authenticate the QUIC peer against the same tunnel identity; validate certificates or pin the configured peer certificate. Do not invent a custom encryption scheme.
4. Confirm QUIC DATAGRAM support and negotiate the effective maximum datagram size.
5. Mark the UDP path ready only after the authenticated peer completes the path challenge. Keep XTCPMUX active throughout.
6. If UDP negotiation fails, keep the tunnel usable over XTCPMUX and expose the degraded state clearly.

The two endpoints must agree on hybrid protocol version, authentication identity and fallback policy. A legacy `xtcpmux` peer must never be mistaken for a hybrid peer.

## Path selection and recovery

- TCP flows always remain on XTCPMUX.
- UDP flows use QUIC DATAGRAM only after the UDP path is authenticated and healthy.
- Monitor QUIC RTT, loss, congestion state, send-queue pressure and keepalive/path-validation outcomes. Do not use a single ping sample as the sole path-quality signal.
- On UDP failure, stop assigning new UDP flows to QUIC. If enabled, send new UDP flows through framed XTCPMUX fallback; existing flows follow a documented drain/timeout policy.
- Probe UDP in the background with bounded exponential backoff and jitter. Return new UDP flows to QUIC only after a successful authenticated probe and a short stability window.
- Avoid rapid path flapping with minimum hold-down and recovery windows.
- If XTCPMUX fails, report the tunnel as control-plane unavailable. Do not claim that a surviving QUIC socket is a fully managed tunnel.

## Datagram sizing and fragmentation

- Derive the usable payload size from the negotiated QUIC DATAGRAM limit and a conservative path-MTU estimate.
- Prefer conservative datagram sizing (initial target 1200-byte QUIC packets; application payload must be smaller after QUIC/IP/UDP overhead).
- Do not fragment IP packets in the application layer by default. If a datagram exceeds the negotiated payload ceiling, use a configured policy: drop with a counter, or route that datagram through the XTCPMUX fallback when enabled.
- Never assume that the host's Ethernet MTU is the end-to-end path MTU.

## Security requirements

- QUIC TLS 1.3 certificate validation or explicit certificate pinning is mandatory.
- Authenticate the QUIC path to the same tunnel identity negotiated over XTCPMUX; reject cross-tunnel attachment.
- Keep secrets out of logs, process arguments, health endpoints and status output.
- Enforce replay-resistant session establishment, bounded handshake attempts, per-peer connection limits and rate limits for unauthenticated UDP traffic.
- Do not expose a raw unauthenticated UDP listener as a tunnel data path.
- Reuse the QUIC library's cryptography and packet protection; no home-grown cipher, nonce or key-exchange code.

## Resource controls and defaults

The manager must expose independent, bounded controls for:
- UDP bind/peer endpoint and port;
- maximum concurrent QUIC connections (normally one per peer at first);
- maximum active UDP flows;
- maximum queued datagrams and bytes per peer;
- maximum datagram payload;
- UDP keepalive and path-probe intervals;
- fallback enabled/disabled;
- UDP failure and recovery hold-down windows.

Start with conservative defaults and one QUIC connection per peer. Do not copy XTCPMUX's stream-pool values into UDP settings. A 2-vCPU / 8-GB host should be a validation target, not a basis for promising a fixed throughput number. Add resource ceilings before enabling any adaptive scaling.

## Configuration shape (proposed; not accepted by current binaries)

The following is a design sketch only. The current manager/core does not yet accept this transport name or these keys.

```toml
[transport]
type = "xtcpmux-hybrid"

[hybrid]
control_transport = "xtcpmux"
udp_transport = "quic-datagram"
udp_bind_addr = "0.0.0.0:9443"
udp_peer_addr = "peer.example:9443"
udp_fallback = true
max_udp_flows = 4096
max_queued_datagrams = 256
max_queued_bytes = 1048576
max_datagram_payload = 1100
path_probe_interval_ms = 1000
path_recovery_hold_ms = 5000
```

The actual schema must be agreed with the core's config parser before any manager menu exposes it. Server and client configurations must be generated from the same negotiated profile, with role-specific bind/peer fields.

## Implementation stages

### Stage 1 — Core transport
- Add the QUIC DATAGRAM adapter and dependency.
- Add a versioned hybrid handshake over the existing XTCPMUX control channel.
- Add flow IDs, datagram framing and bounded dispatcher queues.
- Keep the existing `xtcpmux` code path byte-for-byte behaviorally compatible.

### Stage 2 — Manager integration
- Add `xtcpmux-hybrid` as a separate transport choice only after the core accepts and validates its schema.
- Generate paired server/client profiles and transfer the peer identity safely.
- Add status fields: XTCPMUX state, QUIC state, selected UDP path, RTT/loss, fallback state and drop counters.
- Add an explicit fallback toggle; never silently change the user's setting.

### Stage 3 — Reliability and security validation
- Test UDP blocked, UDP loss, reordering, duplication, NAT rebinding, address migration, peer restart, token mismatch and QUIC certificate mismatch.
- Test that XTCPMUX TCP streams continue when the UDP path fails.
- Test that UDP flows fall back only when configured and return to QUIC only after the recovery hold-down.
- Run race tests, fuzz the hybrid handshake and datagram parser, and test bounded-memory behavior under sustained loss.

### Stage 4 — Performance qualification
- Compare existing XTCPMUX against Hybrid on the same hosts and network path.
- Measure p50/p95/p99 latency, goodput, packet loss, CPU, RSS, retransmission/queue behavior and reconnect time.
- Test TCP-heavy, UDP-heavy and mixed workloads separately.
- Test on a real two-endpoint link; loopback tests alone are insufficient.
- Publish measured results and hardware/network conditions. Do not claim "faster" until results support it.

## Release gate

Do not add this mode to the production menu, installer defaults or one-line install command until:
- both endpoints interoperate;
- existing XTCPMUX regression tests pass unchanged;
- UDP-blocked and UDP-loss tests pass;
- authentication and resource-limit tests pass;
- amd64 and arm64 builds pass;
- the manager's configuration check rejects unsupported or mismatched hybrid profiles;
- real two-host mixed-traffic benchmarks are recorded.

Until then, the current `xtcpmux` option remains the production choice and this document is the implementation contract for the new hybrid mode.
