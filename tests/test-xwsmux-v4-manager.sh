#!/usr/bin/env bash
set -Eeuo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
SCRIPT="$ROOT/xwsmux-v4-manager.sh"
bash -n "$SCRIPT"
grep -Fq 'VERSION="4.0.0"' "$SCRIPT"
grep -Fq 'discover_services()' "$SCRIPT"
grep -Fq 'diagnostics()' "$SCRIPT"
grep -Fq 'network_check()' "$SCRIPT"
grep -Fq 'legacy installer/engine' "$SCRIPT"
echo "[PASS] XWSMUX V4 manager syntax and structural checks passed."
