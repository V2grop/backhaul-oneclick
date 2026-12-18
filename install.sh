#!/usr/bin/env bash
set -Eeuo pipefail

VERSION="0.2.0-preview"
ARCHIVE_NAME="backhaul-multiprotocol-core-v0.2.0-preview.zip"
RELEASE_URL="https://github.com/V2grop/backhaul-oneclick/releases/download/v0.2.0-preview/${ARCHIVE_NAME}"
EXPECTED_SHA256="b0e3173ee4b8d63663df4e74274fcbf5ef2c7a1daeb74dd5df6fa3bfadbf9761"
INSTALLER_URL="https://raw.githubusercontent.com/V2grop/backhaul-oneclick/codex/multiprotocol-core-xwsmux-xtcpmux/install-local.sh"
GO_VERSION="1.27.5"

fail(){ printf '\033[1;31m[ERROR]\033[0m %s\n' "$*" >&2; exit 1; }
info(){ printf '\033[1;36m[INFO]\033[0m %s\n' "$*"; }
ok(){ printf '\033[1;32m[ OK ]\033[0m %s\n' "$*"; }

[[ ${EUID:-$(id -u)} -eq 0 ]] || fail "با root اجرا کن: sudo -i"
[[ "$(uname -s)" == Linux ]] || fail "فقط Linux پشتیبانی می‌شود."
command -v apt-get >/dev/null 2>&1 || fail "این نصب‌کننده فعلاً برای Ubuntu/Debian است."
[[ -d /run/systemd/system ]] || fail "systemd فعال نیست."

info "بررسی و نصب پیش‌نیازها..."
export DEBIAN_FRONTEND=noninteractive
apt-get update -y
apt-get install -y --no-install-recommends ca-certificates curl file python3 unzip coreutils

python3 -c 'import sys; raise SystemExit(0 if sys.version_info >= (3,11) else 1)' || fail "Python 3.11 یا جدیدتر لازم است. نسخه فعلی: $(python3 --version 2>&1)"

MACHINE="$(uname -m)"
case "$MACHINE" in
  x86_64|amd64) GO_ARCH="amd64"; GO_SHA="174b28eaedab04ef98bf14ee72d24122d14f66fcde618c76028b61d9f88fff91" ;;
  aarch64|arm64) GO_ARCH="arm64"; GO_SHA="6646f0fca41f88090aef3ebbfc2b93a80b33c329f16f8a140302809eea0ebbdb" ;;
  *) fail "معماری پشتیبانی نمی‌شود: $MACHINE" ;;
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
  info "نصب Go ${GO_VERSION} برای معماری ${GO_ARCH}..."
  TMP_GO="$(mktemp -d)"
  trap 'rm -rf "$TMP_GO"' EXIT
  GO_TAR="go${GO_VERSION}.linux-${GO_ARCH}.tar.gz"
  curl -fL --retry 3 --connect-timeout 15 "https://go.dev/dl/$GO_TAR" -o "$TMP_GO/$GO_TAR"
  printf '%s  %s\n' "$GO_SHA" "$TMP_GO/$GO_TAR" | sha256sum -c - || fail "بررسی SHA256 ابزار Go ناموفق بود."
  mkdir -p "/opt/go${GO_VERSION}"
  tar -C "/opt/go${GO_VERSION}" --strip-components=1 -xzf "$TMP_GO/$GO_TAR"
  export PATH="/opt/go${GO_VERSION}/bin:/usr/local/go/bin:$PATH"
  ok "Go $(go version) آماده شد."
else
  ok "Go موجود است: $(go version)"
fi

TMP="$(mktemp -d)"
trap 'rm -rf "$TMP"' EXIT
info "دانلود Multi-Protocol Core ${VERSION} از GitHub Releases..."
curl -fL --retry 3 --connect-timeout 15 "$RELEASE_URL" -o "$TMP/$ARCHIVE_NAME"
printf '%s  %s\n' "$EXPECTED_SHA256" "$TMP/$ARCHIVE_NAME" | sha256sum -c - || fail "SHA256 سورس با نسخه منتشرشده مطابقت ندارد."
curl -fL --retry 3 "$INSTALLER_URL" -o "$TMP/install-local.sh"
bash "$TMP/install-local.sh" "$TMP/$ARCHIVE_NAME"
