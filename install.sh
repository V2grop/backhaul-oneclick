#!/usr/bin/env bash
set -Eeuo pipefail

VERSION="0.2.0-preview"
BASE_URL="https://github.com/V2grop/backhaul-oneclick/releases/download/v0.2.0-preview"
ARCHIVE_NAME="backhaul-multiprotocol-core-v0.2.0-preview.zip"
EXPECTED_SOURCE_SHA256="b0e3173ee4b8d63663df4e74274fcbf5ef2c7a1daeb74dd5df6fa3bfadbf9761"
SUMS_NAME="SHA256SUMS-linux.txt"
INSTALLER_URL="https://raw.githubusercontent.com/V2grop/backhaul-oneclick/61481d76fa0d02e4c60e802a28f53c9d385a3041/install-local.sh"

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

python3 -c 'import sys; raise SystemExit(0 if sys.version_info >= (3,11) else 1)' || fail "Python 3.11 or newer is required."

MACHINE="$(uname -m)"
case "$MACHINE" in
  x86_64|amd64) ASSET="backhaul-linux-amd64" ;;
  aarch64|arm64) ASSET="backhaul-linux-arm64" ;;
  *) fail "Unsupported architecture: $MACHINE" ;;
esac

TMP="$(mktemp -d)"
trap 'rm -rf "$TMP"' EXIT

info "Downloading Multi-Protocol Core ${VERSION} source..."
curl -fL --retry 3 --connect-timeout 15 "$BASE_URL/$ARCHIVE_NAME" -o "$TMP/$ARCHIVE_NAME"
printf '%s  %s\n' "$EXPECTED_SOURCE_SHA256" "$TMP/$ARCHIVE_NAME" | sha256sum -c - || fail "Source archive SHA-256 mismatch."

info "Downloading prebuilt Linux binary for $ASSET..."
curl -fL --retry 3 --connect-timeout 15 "$BASE_URL/$ASSET" -o "$TMP/$ASSET"
curl -fL --retry 3 --connect-timeout 15 "$BASE_URL/$SUMS_NAME" -o "$TMP/$SUMS_NAME"

info "Downloading installer and verified source patch..."
curl -fL --retry 3 --connect-timeout 15 "$INSTALLER_URL" -o "$TMP/install-local.sh"
curl -fL --retry 3 --connect-timeout 15 "https://raw.githubusercontent.com/V2grop/backhaul-oneclick/d5d8d21c092306c8d0fe58231e2348812ce4d5d0/patches/internal-core-retry.go" -o "$TMP/retry.go"
curl -fL --retry 3 --connect-timeout 15 "https://raw.githubusercontent.com/V2grop/backhaul-oneclick/a92a9491f1c1b452d613cb3c82c77321f6349661/patches/restore-classic-menu.py" -o "$TMP/restore-classic-menu.py"
bash "$TMP/install-local.sh" "$TMP/$ARCHIVE_NAME" "$TMP/$ASSET" "$TMP/$SUMS_NAME" "$TMP/retry.go" "$TMP/restore-classic-menu.py"
