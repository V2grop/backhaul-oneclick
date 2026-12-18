#!/usr/bin/env bash
set -Eeuo pipefail
EXPECTED="b0e3173ee4b8d63663df4e74274fcbf5ef2c7a1daeb74dd5df6fa3bfadbf9761"
ARCHIVE="${1:-}"
fail(){ printf '[ERROR] %s\n' "$*" >&2; exit 1; }
[[ ${EUID:-$(id -u)} -eq 0 ]] || fail "Run as root."
[[ -f "$ARCHIVE" ]] || fail "Archive not found."
for c in sha256sum unzip go python3 systemctl install file; do command -v "$c" >/dev/null 2>&1 || fail "Missing dependency: $c"; done
[[ -d /run/systemd/system ]] || fail "systemd is required."
python3 -c 'import sys; raise SystemExit(0 if sys.version_info >= (3,11) else 1)' || fail "Python 3.11+ required."
GO_VERSION="$(go version | awk '{print $3}' | sed 's/^go//')"
python3 - "$GO_VERSION" <<'PY'
import re,sys
m=re.match(r"^(\d+)\.(\d+)(?:\.(\d+))?",sys.argv[1])
if not m or tuple(int(x or 0) for x in m.groups()) < (1,26,0):
    raise SystemExit("Go 1.26.0+ required; found "+sys.argv[1])
PY
MACHINE="$(uname -m)"
case "$MACHINE" in x86_64|aarch64|arm64) ;; *) fail "Unsupported architecture: $MACHINE";; esac
ACTUAL="$(sha256sum "$ARCHIVE" | awk '{print $1}')"
[[ "$ACTUAL" == "$EXPECTED" ]] || fail "Archive SHA-256 mismatch."
ROOT="/opt/backhaul-multiprotocol-0.2.0-preview"
[[ ! -e "$ROOT" && ! -e /opt/backhaul-multiprotocol-current ]] || fail "Installation path exists; refusing to overwrite."
TMP="$(mktemp -d)"
trap 'rm -rf "$TMP"' EXIT
while IFS= read -r p; do [[ "$p" != /* && "$p" != *"../"* && "$p" != ".." ]] || fail "Unsafe ZIP path: $p"; done < <(unzip -Z1 "$ARCHIVE")
unzip -q "$ARCHIVE" -d "$TMP"
SRC="$TMP/backhaul-multiprotocol-core-v0.2.0-preview"
[[ -f "$SRC/go.mod" && -f "$SRC/vendor/modules.txt" && -f "$SRC/cmd/backhaul/main.go" ]] || fail "Invalid source archive."
(
 cd "$SRC"
 export GOTOOLCHAIN=local GOTELEMETRY=off GOPROXY=off GOSUMDB=off
 go test -mod=vendor ./...
 python3 scripts/test-manager.py
 if [[ "$MACHINE" == aarch64 || "$MACHINE" == arm64 ]]; then GOARCH=arm64 sh scripts/build.sh; else GOARCH=amd64 sh scripts/build.sh; fi
)
BIN="$SRC/build/backhaul"
[[ -s "$BIN" ]] || fail "Build did not produce binary."
file "$BIN" | grep -q ELF || fail "Build output is not ELF."
DIGEST="$(sha256sum "$BIN" | awk '{print $1}')"
python3 "$SRC/scripts/backhaul-manager.py" install --binary "$BIN" --sha256 "$DIGEST"
mkdir -p "$ROOT"
cp -a "$SRC" "$ROOT/source"
ln -sfn "$ROOT/source" /opt/backhaul-multiprotocol-current
printf '\n[ OK ] Multi-Protocol Core installed.\n'
exec /usr/local/bin/backhaul-manager
