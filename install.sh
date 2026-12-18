#!/usr/bin/env bash
set -Eeuo pipefail

VERSION="0.2.0-preview"
ARCHIVE_NAME="backhaul-multiprotocol-core-v0.2.0-preview.zip"
RELEASE_URL="https://github.com/V2grop/backhaul-oneclick/releases/download/v0.2.0-preview/${ARCHIVE_NAME}"
EXPECTED_SHA256="b0e3173ee4b8d63663df4e74274fcbf5ef2c7a1daeb74dd5df6fa3bfadbf9761"
INSTALLER_URL="https://raw.githubusercontent.com/V2grop/backhaul-oneclick/78f1f08a6b86e2a268e8979fc793b572256158fa/install-local.sh"

fail(){ printf '\033[1;31m[ERROR]\033[0m %s\n' "$*" >&2; exit 1; }
info(){ printf '\033[1;36m[INFO]\033[0m %s\n' "$*"; }
ok(){ printf '\033[1;32m[ OK ]\033[0m %s\n' "$*"; }

[[ ${EUID:-$(id -u)} -eq 0 ]] || fail "Run as root: sudo -i"
[[ "$(uname -s)" == Linux ]] || fail "Linux is required."
command -v apt-get >/dev/null 2>&1 || fail "This installer currently supports Ubuntu/Debian."
[[ -d /run/systemd/system ]] || fail "systemd is required."

info "Checking and installing prerequisites..."
export DEBIAN_FRONTEND=noninteractive
apt-get update -y
apt-get install -y --no-install-recommends ca-certificates curl file python3 unzip coreutils

python3 -c 'import sys; raise SystemExit(0 if sys.version_info >= (3,11) else 1)' || fail "Python 3.11 or newer is required. Found: $(python3 --version 2>&1)"

MACHINE="$(uname -m)"
case "$MACHINE" in
  x86_64|amd64) GO_ARCH="amd64" ;;
  aarch64|arm64) GO_ARCH="arm64" ;;
  *) fail "Unsupported architecture: $MACHINE" ;;
esac

have_supported_go(){
  command -v go >/dev/null 2>&1 || return 1
  local v
  v="$(go version | awk '{print $3}' | sed 's/^go//')"
  python3 - "$v" <<'PY'
import re,sys
m=re.match(r"^(\d+)\.(\d+)(?:\.(\d+))?",sys.argv[1])
raise SystemExit(0 if m and tuple(int(x or 0) for x in m.groups()) >= (1,26,0) else 1)
PY
}

if ! have_supported_go; then
  info "Resolving latest stable Go (1.26+) from official go.dev metadata..."
  TMP_GO="$(mktemp -d)"
  trap 'rm -rf "$TMP_GO"' EXIT
  curl -fL --retry 3 --connect-timeout 15 "https://go.dev/dl/?mode=json" -o "$TMP_GO/releases.json"
  mapfile -t GO_META < <(python3 - "$TMP_GO/releases.json" "$GO_ARCH" <<'PY'
import json, re, sys
with open(sys.argv[1], encoding="utf-8") as f:
    data=json.load(f)
arch=sys.argv[2]
candidates=[]
for release in data:
    version=release.get("version","")
    m=re.fullmatch(r"go(\d+)\.(\d+)(?:\.(\d+))?",version)
    if not m or (int(m.group(1)),int(m.group(2))) < (1,26) or not release.get("stable"):
        continue
    for item in release.get("files",[]):
        if item.get("os")=="linux" and item.get("arch")==arch and item.get("kind")=="archive":
            candidates.append(((int(m.group(1)),int(m.group(2)),int(m.group(3) or 0)),version,item["filename"],item["sha256"]))
if not candidates:
    raise SystemExit("No stable Go >=1.26 Linux archive found in go.dev metadata.")
_,version,filename,sha=sorted(candidates, reverse=True)[0]
print(version)
print(filename)
print(sha)
PY
)
  [[ ${#GO_META[@]} -eq 3 ]] || fail "Could not resolve a trusted Go release."
  GO_VERSION="${GO_META[0]}"
  GO_TAR="${GO_META[1]}"
  GO_SHA="${GO_META[2]}"
  info "Installing Go ${GO_VERSION} for ${GO_ARCH}..."
  if ! curl -fL --retry 3 --connect-timeout 15 "https://dl.google.com/go/${GO_TAR}" -o "$TMP_GO/$GO_TAR"; then
    rm -f "$TMP_GO/$GO_TAR"
    info "Direct download failed; retrying through go.dev..."
    curl -fL --retry 3 --connect-timeout 15 "https://go.dev/dl/${GO_TAR}" -o "$TMP_GO/$GO_TAR" || fail "Could not download official Go archive from either endpoint."
  fi
  printf '%s  %s\n' "$GO_SHA" "$TMP_GO/$GO_TAR" | sha256sum -c - || fail "Go archive SHA-256 verification failed."
  mkdir -p "/opt/go${GO_VERSION}"
  tar -C "/opt/go${GO_VERSION}" --strip-components=1 -xzf "$TMP_GO/$GO_TAR"
  export PATH="/opt/go${GO_VERSION}/bin:/usr/local/go/bin:$PATH"
  ok "Go $(go version) ready."
else
  ok "Using existing $(go version)."
fi

TMP="$(mktemp -d)"
trap 'rm -rf "$TMP"' EXIT
info "Downloading Multi-Protocol Core ${VERSION} from GitHub Releases..."
curl -fL --retry 3 --connect-timeout 15 "$RELEASE_URL" -o "$TMP/$ARCHIVE_NAME"
printf '%s  %s\n' "$EXPECTED_SHA256" "$TMP/$ARCHIVE_NAME" | sha256sum -c - || fail "Source archive SHA-256 mismatch."
curl -fL --retry 3 "$INSTALLER_URL" -o "$TMP/install-local.sh"
bash "$TMP/install-local.sh" "$TMP/$ARCHIVE_NAME"
