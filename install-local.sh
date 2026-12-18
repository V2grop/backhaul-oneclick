#!/usr/bin/env bash
set -Eeuo pipefail

SOURCE_SHA256="b0e3173ee4b8d63663df4e74274fcbf5ef2c7a1daeb74dd5df6fa3bfadbf9761"
ARCHIVE="${1:-}"
BIN="${2:-}"
SUMS="${3:-}"
PATCH_FILE="${4:-}"
MENU_PATCH_FILE="${5:-}"

fail(){ printf '\033[1;31m[ERROR]\033[0m %s\n' "$*" >&2; exit 1; }
info(){ printf '\033[1;36m[INFO]\033[0m %s\n' "$*"; }
ok(){ printf '\033[1;32m[ OK ]\033[0m %s\n' "$*"; }

[[ ${EUID:-$(id -u)} -eq 0 ]] || fail "Run as root."
[[ -f "$ARCHIVE" && -f "$BIN" && -f "$SUMS" && -f "$PATCH_FILE" && -f "$MENU_PATCH_FILE" ]] || fail "Source archive, prebuilt binary, checksums and verified patches are required."
for c in sha256sum unzip python3 systemctl install file awk; do command -v "$c" >/dev/null 2>&1 || fail "Missing dependency: $c"; done
[[ -d /run/systemd/system ]] || fail "systemd is required."
python3 -c 'import sys; raise SystemExit(0 if sys.version_info >= (3,11) else 1)' || fail "Python 3.11 or newer is required."

MACHINE="$(uname -m)"
case "$MACHINE" in
  x86_64|amd64) GOARCH="amd64"; ASSET="backhaul-linux-amd64"; EXPECTED_MACHINE="x86-64" ;;
  aarch64|arm64) GOARCH="arm64"; ASSET="backhaul-linux-arm64"; EXPECTED_MACHINE="aarch64" ;;
  *) fail "Unsupported architecture: $MACHINE" ;;
esac

ACTUAL_SOURCE="$(sha256sum "$ARCHIVE" | awk '{print $1}')"
[[ "$ACTUAL_SOURCE" == "$SOURCE_SHA256" ]] || fail "Source ZIP SHA-256 mismatch."
EXPECTED_BIN="$(awk -v name="$ASSET" '$2 == name {print $1}' "$SUMS")"
[[ "$EXPECTED_BIN" =~ ^[0-9a-f]{64}$ ]] || fail "No valid checksum entry for $ASSET."
ACTUAL_BIN="$(sha256sum "$BIN" | awk '{print $1}')"
[[ "$ACTUAL_BIN" == "$EXPECTED_BIN" ]] || fail "Prebuilt binary SHA-256 mismatch."

FILE_DESC="$(file -b "$BIN")"
[[ "$FILE_DESC" == *"ELF"* ]] || fail "Downloaded binary is not an ELF executable."
if [[ "$GOARCH" == amd64 ]]; then
  [[ "$FILE_DESC" == *"x86-64"* ]] || fail "Binary architecture does not match this server."
else
  [[ "$FILE_DESC" == *"ARM aarch64"* || "$FILE_DESC" == *"aarch64"* ]] || fail "Binary architecture does not match this server."
fi

ROOT="/opt/backhaul-multiprotocol-0.2.0-preview"
[[ ! -e "$ROOT" && ! -e /opt/backhaul-multiprotocol-current ]] || fail "Install path already exists; refusing to overwrite."

TMP="$(mktemp -d)"
trap 'rm -rf "$TMP"' EXIT
python3 - "$ARCHIVE" <<'PY'
import sys, zipfile
with zipfile.ZipFile(sys.argv[1]) as z:
    for item in z.infolist():
        name=item.filename
        mode=(item.external_attr >> 16) & 0xffff
        if name.startswith("/") or ".." in name.split("/") or (mode & 0o170000)==0o120000:
            raise SystemExit("Unsafe ZIP entry: "+name)
PY
unzip -q "$ARCHIVE" -d "$TMP"
SRC="$TMP/backhaul-multiprotocol-core-v0.2.0-preview"
install -m 0644 "$PATCH_FILE" "$SRC/internal/core/retry.go"
python3 "$MENU_PATCH_FILE" "$SRC/scripts/backhaul-manager.py"
python3 -m py_compile "$SRC/scripts/backhaul-manager.py"
[[ -f "$SRC/go.mod" && -f "$SRC/vendor/modules.txt" && -f "$SRC/cmd/backhaul/main.go" && -f "$SRC/scripts/backhaul-manager.py" ]] || fail "Invalid source archive layout."

info "Running manager safety tests..."
python3 "$SRC/scripts/test-manager.py"
info "Installing verified Linux/$GOARCH core and the classic Backhaul menu..."
BIN_SHA256="$ACTUAL_BIN"
python3 "$SRC/scripts/backhaul-manager.py" install --binary "$BIN" --sha256 "$BIN_SHA256"

mkdir -p "$ROOT"
cp -a "$SRC" "$ROOT/source"
install -m 0755 "$BIN" "$ROOT/backhaul"
ln -sfn "$ROOT/source" /opt/backhaul-multiprotocol-current
ok "Multi-Protocol Core installed with the classic Backhaul menu."
printf '\n'
exec /usr/local/bin/backhaul-manager menu
