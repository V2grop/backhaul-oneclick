#!/usr/bin/env bash
set -Eeuo pipefail

MANAGER="/usr/local/bin/backhaul-manager.py"
STATE="/var/lib/backhaul-manager/state.json"
PATCH_URL="https://raw.githubusercontent.com/V2grop/backhaul-oneclick/a92a9491f1c1b452d613cb3c82c77321f6349661/patches/restore-classic-menu.py"

fail(){ printf '\033[1;31m[ERROR]\033[0m %s\n' "$*" >&2; exit 1; }
[[ \${EUID:-$(id -u)} -eq 0 ]] || fail "Run as root."
command -v curl >/dev/null 2>&1 || fail "curl is required."
command -v python3 >/dev/null 2>&1 || fail "Python 3 is required."
[[ -f "$MANAGER" && ! -L "$MANAGER" ]] || fail "Installed Backhaul manager was not found or is not a regular file."
[[ -f "$STATE" && ! -L "$STATE" ]] || fail "Backhaul manager state was not found or is not a regular file."

TMP="$(mktemp -d)"
trap 'rm -rf "$TMP"' EXIT
curl -fL --retry 3 --connect-timeout 15 "$PATCH_URL" -o "$TMP/restore-classic-menu.py"

python3 - "$MANAGER" "$STATE" "$TMP/restore-classic-menu.py" <<'PY'
import hashlib
import json
import os
import shutil
import stat
import subprocess
import sys
from pathlib import Path

manager = Path(sys.argv[1])
state_path = Path(sys.argv[2])
patch = Path(sys.argv[3])

for path in (manager, state_path, patch):
    if path.is_symlink() or not path.is_file():
        raise SystemExit(f"Refusing unsafe path: {path}")
    if path.stat().st_uid != 0:
        raise SystemExit(f"Refusing non-root-owned file: {path}")

try:
    state = json.loads(state_path.read_text(encoding="utf-8"))
except (OSError, ValueError, UnicodeError) as error:
    raise SystemExit("Cannot read Backhaul manager state safely.") from error

key = str(manager)
expected = state.get("manager_files", {}).get(key)
if not isinstance(expected, str) or hashlib.sha256(manager.read_bytes()).hexdigest() != expected:
    raise SystemExit("Installed manager does not match its recorded checksum; refusing to overwrite it.")

original = manager.read_bytes()
if b"def _configure_tunnel(manager: Manager)" in original and b"1) Configure a new tunnel" in original:
    print("Classic Backhaul menu is already installed.")
    raise SystemExit(0)

temporary_manager = manager.with_name(manager.name + ".new")
temporary_state = state_path.with_name(state_path.name + ".new")
backup_manager = manager.with_name(manager.name + ".menu-backup")

try:
    shutil.copyfile(manager, temporary_manager)
    os.chmod(temporary_manager, 0o755)
    subprocess.run([sys.executable, str(patch), str(temporary_manager)], check=True)
    updated = temporary_manager.read_bytes()
    compile(updated.decode("utf-8"), str(manager), "exec")

    state["manager_files"][key] = hashlib.sha256(updated).hexdigest()
    temporary_state.write_text(json.dumps(state, sort_keys=True) + "\n", encoding="utf-8")
    os.chmod(temporary_state, 0o600)

    shutil.copyfile(manager, backup_manager)
    os.chmod(backup_manager, stat.S_IMODE(manager.stat().st_mode))
    os.replace(temporary_manager, manager)
    try:
        os.replace(temporary_state, state_path)
    except Exception:
        os.replace(backup_manager, manager)
        raise
    backup_manager.unlink(missing_ok=True)
except Exception:
    temporary_manager.unlink(missing_ok=True)
    temporary_state.unlink(missing_ok=True)
    backup_manager.unlink(missing_ok=True)
    raise

print("Classic Backhaul menu installed.")
print("Tunnel names are assigned automatically; no manual Tunnel ID is requested.")
PY

exec /usr/local/bin/backhaul-manager menu
