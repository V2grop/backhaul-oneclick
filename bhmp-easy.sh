#!/bin/sh
set -eu
export PATH=/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin
umask 022
die(){ echo "BHMP: $*" >&2; exit 1; }
has(){ command -v "$1" >/dev/null 2>&1; }
[ "$(id -u)" = 0 ] || die "Run as root"
[ "$(uname -s)" = Linux ] || die "Linux required"
case "$(uname -m)" in
  x86_64|amd64) asset=backhaul-linux-amd64 ;;
  arm64|aarch64) asset=backhaul-linux-arm64 ;;
  *) die "This release provides x86_64 and arm64 only" ;;
esac
if [ -d /run/systemd/system ]; then
  has systemctl || die "Missing systemctl"
elif [ -d /run/openrc ] && [ -x /sbin/openrc-run ]; then
  has rc-service && has rc-update || die "Missing OpenRC tools"
else
  die "Start systemd or OpenRC before installing BHMP"
fi
for p in /usr/local/bin/bhmp /usr/local/bin/bhmp.py /usr/local/bin/bhmp-core /var/lib/bhmp /var/lib/bhmp/state.json /var/lib/bhmp/lock /etc/bhmp /etc/bhmp/secrets; do
  [ ! -L "$p" ] || die "Refusing symlink $p"
done
for p in /etc/bhmp /etc/bhmp/secrets /var/lib/bhmp; do
  if [ -e "$p" ]; then
    [ -d "$p" ] || die "Not a directory: $p"
    case "$p:$(stat -c '%u:%a' "$p")" in
      *:0:700|/etc/bhmp:0:755|/etc/bhmp:0:750) ;;
      *) die "Check directory ownership and mode: $p" ;;
    esac
  fi
done
mode=fresh
if [ -f /var/lib/bhmp/state.json ]; then
  mode=upgrade
else
  for p in /usr/local/bin/bhmp /usr/local/bin/bhmp-core /usr/local/bin/bhmp.py /var/lib/bhmp/lock; do
    [ ! -e "$p" ] || die "Unregistered BHMP installation. Preserved $p"
  done
  if has bhmp; then die "Command bhmp already in use"; fi
fi
deps(){
  echo "Installing missing prerequisites: $*"
  if has apt-get; then
    if [ "${indexed:-no}" = no ]; then apt-get update; indexed=yes; fi
    DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends --no-remove "$@"
  elif has apk; then apk add --no-cache "$@"
  elif has dnf; then dnf -y install "$@"
  elif has zypper; then zypper --non-interactive install "$@"
  elif has pacman; then pacman -S --needed --noconfirm "$@"
  elif has yum; then yum -y install "$@"
  else die "Install these packages first: $*"; fi
}
if ! has curl && ! has wget; then deps curl ca-certificates; fi
if ! has python3; then
  if has pacman; then deps python; else deps python3; fi
fi
python3 -I -c 'import sys;sys.exit(sys.version_info < (3,8))' || die "Python 3.8+ required"
if ! python3 -I -c 'import tomllib' 2>/dev/null && ! python3 -I -c 'import tomli' 2>/dev/null; then
  if has apk; then deps py3-tomli
  elif has pacman; then deps python-tomli
  else deps python3-tomli; fi
  python3 -I -c 'import tomli' || die "Use Python 3.11+ or install tomli"
fi
fetch(){
  if has curl; then curl -fsSL --retry 3 --connect-timeout 20 "$1" -o "$2"
  else wget -O "$2" "$1"; fi
}
tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT
fetch https://raw.githubusercontent.com/V2grop/backhaul-oneclick/ccee5a2ceafc26d8805902975b01fdf4f118dd4d/bhmp-easy.py "$tmp/easy.py"
python3 -I - "$tmp/easy.py" <<'PY'
import hashlib,sys
from pathlib import Path
src=Path(sys.argv[1]).read_bytes()
if hashlib.sha256(src).hexdigest()!="626a6d0214c6bcaa2c675d9ce626b5882f952908a55b0f16b41cb970d89d0039":
    sys.exit("BHMP menu checksum mismatch")
compile(src,"bhmp.py","exec")
PY
if [ "$mode" = upgrade ]; then
  python3 -I - "$tmp/easy.py" <<'PY'
import runpy,sys,os
from pathlib import Path
api=runpy.run_path(sys.argv[1])
mgr=api["Manager"]()
digest=api["digest"]
atomic=api["atomic_bytes"]
with mgr.lock():
    state=mgr.state()
    payloads=mgr.manager_payloads()
    files=state["manager_files"]
    if set(files)!=set(payloads):
        sys.exit("Not an isolated BHMP registry. No files replaced.")
    for path,sha in list(files.items())+[("/usr/local/bin/bhmp-core",state.get("core_sha256"))]:
        f=mgr.path(path)
        if not f.is_file() or f.stat().st_uid!=0 or digest(f)!=sha:
            sys.exit("Unrecognized or modified BHMP file: "+path)
    for name in state["tunnels"]:
        mgr.owned(name,state)
    key="/usr/local/bin/bhmp.py"
    dest=mgr.path(key)
    new=payloads[key]
    if new!=dest.read_bytes():
        previous=dest.read_bytes()
        original=mgr.state_path.read_bytes()
        try:
            atomic(dest,new,0o755)
            files[key]=digest(dest)
            mgr.save_state(state)
        except BaseException:
            atomic(dest,previous,0o755)
            atomic(mgr.state_path,original,0o600)
            raise
    print("BHMP Easy menu ready. Core and services unchanged.")
PY
else
  base=https://github.com/V2grop/backhaul-oneclick/releases/download/v0.2.0-preview
  fetch "$base/SHA256SUMS-linux.txt" "$tmp/sums"
  fetch "$base/$asset" "$tmp/$asset"
  python3 -I "$tmp/easy.py" install --binary "$tmp/$asset" --manifest "$tmp/sums" --manifest-entry "$asset"
fi
echo "Open the menu again with: bhmp"
if [ -t 0 ]; then /usr/local/bin/bhmp; fi
