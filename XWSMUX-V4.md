# XWSMUX V4 Manager (preview)

This branch introduces a safer management interface around the existing Backhaul Premium XWSMUX engine.

## Scope and important limitation

V4 is a **management-layer redesign**, not a new XWSMUX protocol implementation. The current repository distributes the Backhaul core as a binary, so its internal multiplexing scheduler, framing, congestion behavior, and stream lifecycle cannot be safely redesigned from this repository alone. V4 does not pretend otherwise and does not change the wire format.

## Features

- Separate manager entrypoint with a compact interactive menu.
- Service discovery based on installed Backhaul unit names.
- Live systemd service status.
- Host, kernel, TCP congestion-control, socket, and memory diagnostics.
- DNS and HTTPS reachability checks for GitHub and Cloudflare.
- Service log inspection with unit-name validation.
- Delegation to the existing installer for configuration generation and checksum-protected core installation.

## Safety

- Does not automatically modify sysctl settings.
- Does not restart or replace running services during diagnostics.
- Does not print tunnel configuration files or authentication tokens.
- Does not claim that a reachable HTTPS endpoint proves a working Cloudflare tunnel.
- The existing engine installer remains responsible for core checksum verification and config rollback.

## Install

Review the script before running it as root. From this branch:

```bash
curl -fL https://raw.githubusercontent.com/V2grop/backhaul-oneclick/codex/xwsmux-v4-redesign/xwsmux-v4-manager.sh -o xwsmux-v4-manager.sh
less xwsmux-v4-manager.sh
sudo bash xwsmux-v4-manager.sh
```

## Validation

```bash
bash -n xwsmux-v4-manager.sh
bash tests/test-xwsmux-v4-manager.sh
```

A genuine performance upgrade requires source access to the core or a documented upstream configuration/API for adaptive multiplexing, plus repeatable throughput, latency-under-load, packet-loss, CPU, and memory benchmarks on both endpoints.
