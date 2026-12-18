#!/usr/bin/env bash
set -Eeuo pipefail

MANAGER="/usr/local/bin/backhaul-manager.py"
STATE="/var/lib/backhaul-manager/state.json"
PATCH_URL="https://raw.githubusercontent.com/V2grop/backhaul-oneclick/a92a9491f1c1b452d613cb3c82c77321f6349661/patches/restore-classic-menu.py"

fail(){ printf '\033[1;31m[ERROR]\033[0m %s\n' "$*" >&2; exit 1; }
if [ "$(id -u)" != "0" ]; then fail "Run as root."; fi
if [[ ! -f "$MANAGER" || -L "$MANAGER" || ! -f "$STATE" || -L "$STATE" ]]; then
    printf '%s\n' "This updater requires the managed Python installation." >&2
    for path in "$MANAGER" "$STATE" /usr/local/bin/backhaul-manager /usr/local/bin/backhaul.sh /root/backhaul-core/backhaul.sh /root/backhaul_manager_v3{,_en}.sh; do
        if [[ -L "$path" ]]; then
            printf 'symlink: %s\n' "$path" >&2
        elif [[ -f "$path" ]]; then
            printf 'found: %s\n' "$path" >&2
        else
            printf 'missing or not regular: %s\n' "$path" >&2
        fi
    done
    fail "Cannot patch this installation. No changes made."
fi
command -v curl >/dev/null 2>&1 || fail "curl is required."
command -v python3 >/dev/null 2>&1 || fail "Python 3 is required."

TMP="$(mktemp -d)"
trap 'rm -rf "$TMP"' EXIT
curl -fL --retry 3 --connect-timeout 15 "$PATCH_URL" -o "$TMP/restore-classic-menu.py"

python3 - "$MANAGER" "$STATE" "$TMP/restore-classic-menu.py" <<'PY'
import fcntl
import hashlib
import json
import os
import stat
import subprocess
import sys
import tempfile
from pathlib import Path

manager = Path(sys.argv[1])
state_path = Path(sys.argv[2])
patch = Path(sys.argv[3])

for path in (manager, state_path, patch):
    if path.is_symlink() or not path.is_file() or path.stat().st_uid != 0:
        raise SystemExit(f"Refusing unsafe or non-root-owned file: {path}")

lock_path = state_path.parent / "lock"
if lock_path.is_symlink():
    raise SystemExit("Refusing a symbolic-link manager lock.")

def write_temp(parent: Path, prefix: str, data: bytes, mode: int) -> Path:
    fd, name = tempfile.mkstemp(prefix=prefix, dir=parent)
    path = Path(name)
    try:
        os.fchmod(fd, mode)
        with os.fdopen(fd, "wb") as handle:
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
    except Exception:
        path.unlink(missing_ok=True)
        raise
    return path

with lock_path.open("a+b") as lock:
    fcntl.flock(lock, fcntl.LOCK_EX)
    try:
        state = json.loads(state_path.read_text(encoding="utf-8"))
    except (OSError, ValueError, UnicodeError) as error:
        raise SystemExit("Cannot read Backhaul manager state safely.") from error

    files = state.get("manager_files")
    if not isinstance(files, dict):
        raise SystemExit("Manager state has no valid managed-file registry.")
    key = str(manager)
    expected = files.get(key)
    original = manager.read_bytes()
    if not isinstance(expected, str) or hashlib.sha256(original).hexdigest() != expected:
        raise SystemExit("Installed manager does not match its recorded checksum; refusing to overwrite it.")

    if b"def _configure_tunnel(manager: Manager)" in original and b"1) Configure a new tunnel" in original:
        print("Classic Backhaul menu is already installed.")
        raise SystemExit(0)

    mode = stat.S_IMODE(manager.stat().st_mode)
    temporary_manager = write_temp(manager.parent, ".backhaul-manager-new-", original, mode)
    temporary_state = None
    backup_manager = None
    try:
        subprocess.run([sys.executable, str(patch), str(temporary_manager)], check=True)
        updated = temporary_manager.read_bytes()
        compile(updated.decode("utf-8"), str(manager), "exec")

        state["manager_files"][key] = hashlib.sha256(updated).hexdigest()
        state_bytes = (json.dumps(state, sort_keys=True) + "\n").encode("utf-8")
        temporary_state = write_temp(state_path.parent, ".backhaul-state-new-", state_bytes, 0o600)
        backup_manager = write_temp(manager.parent, ".backhaul-manager-backup-", original, mode)

        os.replace(temporary_manager, manager)
        try:
            os.replace(temporary_state, state_path)
        except Exception:
            os.replace(backup_manager, manager)
            backup_manager = None
            raise
        backup_manager.unlink(missing_ok=True)
        backup_manager = None
    finally:
        temporary_manager.unlink(missing_ok=True)
        if temporary_state:
            temporary_state.unlink(missing_ok=True)
        if backup_manager:
            backup_manager.unlink(missing_ok=True)

print("Classic Backhaul menu installed.")
print("Tunnel names are assigned automatically; no manual Tunnel ID is requested.")

PY

python3 "$MANAGER" menu
