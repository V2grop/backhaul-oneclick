#!/usr/bin/env bash
set -Eeuo pipefail

VERSION="0.2.0-preview"
ARCHIVE_NAME="backhaul-multiprotocol-core-v0.2.0-preview.zip"
RELEASE_URL="https://github.com/V2grop/backhaul-oneclick/releases/download/v0.2.0-preview/${ARCHIVE_NAME}"
EXPECTED_SHA256="b0e3173ee4b8d63663df4e74274fcbf5ef2c7a1daeb74dd5df6fa3bfadbf9761"
INSTALLER_URL="https://raw.githubusercontent.com/V2grop/backhaul-oneclick/codex/multiprotocol-core-xwsmux-xtcpmux/install-local.sh"

fail(){ printf '\033[1;31m[ERROR]\033[0m %s\n' "$*" >&2; exit 1; }
info(){ printf '\033[1;36m[INFO]\033[0m %s\n' "$*"; }

[[ ${EUID:-$(id -u)} -eq 0 ]] || fail "Run as root: sudo -i"
[[ "$(uname -s)" == Linux ]] || fail "Linux is required."
for c in curl sha256sum python3 systemctl; do command -v "$c" >/dev/null 2>&1 || fail "Missing dependency: $c"; done
[[ -d /run/systemd/system ]] || fail "systemd is required."
python3 -c 'import sys; raise SystemExit(0 if sys.version_info >= (3,11) else 1)' || fail "Python 3.11+ is required."
command -v go >/dev/null 2>&1 || fail "Go 1.26+ is required. Install Go and run again."
GO_VERSION="$(go version | awk '{print $3}' | sed 's/^go//')"
python3 - "$GO_VERSION" <<'PY'
import re,sys
m=re.match(r"^(\d+)\.(\d+)(?:\.(\d+))?",sys.argv[1])
if not m or tuple(int(x or 0) for x in m.groups()) < (1,26,0):
    raise SystemExit("Go 1.26.0+ is required; found "+sys.argv[1])
PY
TMP="$(mktemp -d)"
trap 'rm -rf "$TMP"' EXIT
info "Downloading Multi-Protocol Core ${VERSION} from GitHub Releases..."
curl -fL --retry 3 --connect-timeout 15 "$RELEASE_URL" -o "$TMP/$ARCHIVE_NAME" || fail "Release asset not uploaded yet: $ARCHIVE_NAME"
printf '%s  %s\n' "$EXPECTED_SHA256" "$TMP/$ARCHIVE_NAME" | sha256sum -c - || fail "Archive checksum mismatch."
curl -fL --retry 3 "$INSTALLER_URL" -o "$TMP/install-local.sh"
bash "$TMP/install-local.sh" "$TMP/$ARCHIVE_NAME"
