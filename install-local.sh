#!/usr/bin/env bash
set -Eeuo pipefail
EXPECTED="b0e3173ee4b8d63663df4e74274fcbf5ef2c7a1daeb74dd5df6fa3bfadbf9761"
ARCHIVE="${1:-}"
fail(){ printf '\033[1;31m[ERROR]\033[0m %s\n' "$*" >&2; exit 1; }
info(){ printf '\033[1;36m[INFO]\033[0m %s\n' "$*"; }
[[ ${EUID:-$(id -u)} -eq 0 ]] || fail "Run as root."
[[ -f "$ARCHIVE" ]] || fail "Source ZIP not found."
for c in sha256sum unzip go python3 systemctl install file; do command -v "$c" >/dev/null 2>&1 || fail "ابزار لازم پیدا نشد: $c"; done
[[ -d /run/systemd/system ]] || fail "systemd is required."
python3 -c 'import sys; raise SystemExit(0 if sys.version_info >= (3,11) else 1)' || fail "Python 3.11 or newer is required."
GO_VERSION="$(go version | awk '{print $3}' | sed 's/^go//')"
python3 - "$GO_VERSION" <<'PY'
import re,sys
m=re.match(r"^(\d+)\.(\d+)(?:\.(\d+))?",sys.argv[1])
if not m or tuple(int(x or 0) for x in m.groups()) < (1,26,0):
    raise SystemExit("Go 1.26.0+ required; found "+sys.argv[1])
PY
MACHINE="$(uname -m)"
case "$MACHINE" in x86_64|amd64) GOARCH=amd64 ;; aarch64|arm64) GOARCH=arm64 ;; *) fail "Unsupported architecture: $MACHINE" ;; esac
ACTUAL="$(sha256sum "$ARCHIVE" | awk '{print $1}')"
[[ "$ACTUAL" == "$EXPECTED" ]] || fail "Source ZIP SHA-256 mismatch."
ROOT="/opt/backhaul-multiprotocol-0.2.0-preview"
[[ ! -e "$ROOT" && ! -e /opt/backhaul-multiprotocol-current ]] || fail "Install path already exists; refusing to overwrite."
TMP="$(mktemp -d)"
trap 'rm -rf "$TMP"' EXIT
python3 - "$ARCHIVE" <<'PY'
import sys,zipfile
with zipfile.ZipFile(sys.argv[1]) as z:
    for item in z.infolist():
        name=item.filename
        mode=(item.external_attr >> 16) & 0xffff
        if name.startswith("/") or ".." in name.split("/") or (mode & 0o170000)==0o120000:
            raise SystemExit("Unsafe ZIP entry: "+name)
PY
unzip -q "$ARCHIVE" -d "$TMP"
SRC="$TMP/backhaul-multiprotocol-core-v0.2.0-preview"
[[ -f "$SRC/go.mod" && -f "$SRC/vendor/modules.txt" && -f "$SRC/cmd/backhaul/main.go" ]] || fail "Invalid source archive layout."
info "Running Go tests..."
(
 cd "$SRC"
 export GOTOOLCHAIN=local GOTELEMETRY=off GOPROXY=off GOSUMDB=off
 go test -mod=vendor ./...
 python3 scripts/test-manager.py
 info "Building Linux/$GOARCH binary..."
 GOARCH="$GOARCH" sh scripts/build.sh
)
BIN="$SRC/build/backhaul"
[[ -s "$BIN" ]] || fail "Binary build failed."
file "$BIN" | grep -q ELF || fail "Build output is not a valid ELF binary."
DIGEST="$(sha256sum "$BIN" | awk '{print $1}')"
info "Installing core and launching the upstream manager..."
python3 "$SRC/scripts/backhaul-manager.py" install --binary "$BIN" --sha256 "$DIGEST"
mkdir -p "$ROOT"
cp -a "$SRC" "$ROOT/source"
ln -sfn "$ROOT/source" /opt/backhaul-multiprotocol-current
printf '\n\033[1;32m[ OK ] Multi-Protocol Core نصب شد.\033[0m\n'
exec /usr/local/bin/backhaul-manager menu
