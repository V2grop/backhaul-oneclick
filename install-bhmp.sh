#!/usr/bin/env bash
set -Eeuo pipefail

VERSION="0.2.0-preview"
BASE_URL="https://github.com/V2grop/backhaul-oneclick/releases/download/v0.2.0-preview"
ARCHIVE_NAME="backhaul-multiprotocol-core-v0.2.0-preview.zip"
EXPECTED_SOURCE_SHA256="b0e3173ee4b8d63663df4e74274fcbf5ef2c7a1daeb74dd5df6fa3bfadbf9761"
SUMS_NAME="SHA256SUMS-linux.txt"


fail(){ printf '\033[1;31m[ERROR]\033[0m %s\n' "$*" >&2; exit 1; }
info(){ printf '\033[1;36m[INFO]\033[0m %s\n' "$*"; }
ok(){ printf '\033[1;32m[ OK ]\033[0m %s\n' "$*"; }

[[ ${EUID:-$(id -u)} -eq 0 ]] || fail "Run as root: sudo -i"
[[ "$(uname -s)" == Linux ]] || fail "Linux is required."
[[ -d /run/systemd/system ]] || fail "systemd is required."
for tool in python3 curl systemctl sha256sum; do
  command -v "$tool" >/dev/null || fail "Missing: $tool"
done
for path in /usr/local/bin/bhmp{,-core,.py} /var/lib/bhmp/state.json /var/lib/bhmp/lock; do
  [[ ! -e "$path" && ! -L "$path" ]] || fail "Already present: $path. No overwrite. Use bhmp if installed."
done
for path in /etc/bhmp /var/lib/bhmp /etc/bhmp/secrets; do
  [[ ! -L "$path" ]] || fail "Refusing symlink: $path"
  if [[ -e "$path" ]]; then
    [[ -d "$path" && "$(stat -c '%u:%a' "$path")" == 0:700 ]] || fail "Unrecognized directory: $path"
  fi
done
if command -v bhmp >/dev/null; then fail "Command bhmp already exists."; fi
umask 022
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
curl -fsSL --retry 3 --connect-timeout 15 "$BASE_URL/$ARCHIVE_NAME" -o "$TMP/$ARCHIVE_NAME"
printf '%s  %s\n' "$EXPECTED_SOURCE_SHA256" "$TMP/$ARCHIVE_NAME" | sha256sum -c - || fail "Source archive SHA-256 mismatch."

info "Downloading prebuilt Linux binary for $ASSET..."
curl -fsSL --retry 3 --connect-timeout 15 "$BASE_URL/$ASSET" -o "$TMP/$ASSET"
curl -fsSL --retry 3 --connect-timeout 15 "$BASE_URL/$SUMS_NAME" -o "$TMP/$SUMS_NAME"

curl -fsSL --retry 3 --connect-timeout 15 "https://raw.githubusercontent.com/V2grop/backhaul-oneclick/a92a9491f1c1b452d613cb3c82c77321f6349661/patches/restore-classic-menu.py" -o "$TMP/menu.py"
printf '%s  %s\n' e6b0f4eb20821749f579e9e16cfadd4eb361be112df81e41a4e07e116b580839 "$TMP/menu.py" | sha256sum -c -
python3 -I - "$TMP" "$ARCHIVE_NAME" <<'PY'
import sys, zipfile, subprocess
from pathlib import Path
folder = Path(sys.argv[1])
manager = folder / "manager.py"
with zipfile.ZipFile(folder / sys.argv[2]) as archive:
    manager.write_bytes(archive.read("backhaul-multiprotocol-core-v0.2.0-preview/scripts/backhaul-manager.py"))
subprocess.run([sys.executable, "-I", str(folder/"menu.py"), str(manager)], check=True)
s = manager.read_text()
s = "\n".join(line for line in s.splitlines() if '"/usr/local/bin/backhaul.sh":' not in line) + "\n"
for old, new in [
    ("/usr/local/bin/backhaul-manager", "/usr/local/bin/bhmp"),
    ("/usr/local/bin/backhaul", "/usr/local/bin/bhmp-core"),
    ("/usr/local/bin/.backhaul-", "/usr/local/bin/.bhmp-"),
    ("/var/lib/backhaul-manager", "/var/lib/bhmp"),
    ("/etc/backhaul/", "/etc/bhmp/"),
    ("backhaul-{tunnel_id(name)}.service", "bhmp-{tunnel_id(name)}.service"),
    ("backhaul0", "bhmp0"),
    ("BACKHAUL MANAGER", "BHMP - ISOLATED BACKHAUL MANAGER"),
    ("6) Remove Backhaul Core", "6) Remove BHMP only"),
    ("The retained source archive under /opt was left untouched.", "Legacy installations were left untouched."),
]:
    if old not in s:
        raise SystemExit("Unexpected manager layout: " + old)
    s = s.replace(old, new)
s = s.replace('    manager_files = []', '''    if set(state.get("manager_files", {})) != set(manager.manager_payloads()):
        raise ManagerError("Unexpected files in BHMP registry; removal cancelled.")
    manager_files = []''')
guard = '''
def check_resources(config):
    import socket
    device = config.get("tun", {}).get("name")
    if device and device in {item[1] for item in socket.if_nameindex()}:
        raise ManagerError("Interface already exists: " + device)
    requested = set()
    addr = config.get("listener", {}).get("bind_addr")
    if addr:
        requested.add(int(addr.rsplit(":", 1)[-1]))
    for mapping in config.get("ports", {}).get("mapping", []):
        ends = re.split("[=:]", mapping)[0].split("-")
        group = set(range(int(ends[0]), int(ends[-1])+1))
        if requested & group:
            raise ManagerError("Overlapping local port assignments.")
        requested.update(group)
    if not requested:
        return
    for table in ("tcp", "tcp6", "udp", "udp6"):
        path = Path("/proc/net") / table
        if table.endswith("6") and not path.exists():
            continue
        with path.open() as entries:
            next(entries)
            for row in entries:
                cols = row.split()
                if table.startswith("tcp") and cols[3] != "0A":
                    continue
                port = int(cols[1].split(":")[-1], 16)
                if port in requested:
                    raise ManagerError(f"Local port {port} is busy ({table}). Choose a different port.")
'''
s = s.replace("class Manager:", guard + "\nclass Manager:")
s = s.replace('            existing = name in state["tunnels"]', '''            if not self.root:
                check_resources(config)
                if name not in state["tunnels"]:
                    unit_state = self.command(["systemctl", "show", "-p", "LoadState", "--value", unit.name], acceptable=(0, 4)).stdout.strip()
                    if unit_state != "not-found":
                        raise ManagerError("Service name already in use.")
            existing = name in state["tunnels"]''')
s = s.replace('        self.service("start", name)', '''        if not self.root and not self.service("is-active", name):
            check_resources(read_config(self.config_path(name)))
        self.service("start", name)''')
s = s.replace('        except (ManagerError, OSError, ValueError, subprocess.SubprocessError):', '''        except ManagerError as error:
            print(str(error), file=sys.stderr)
        except (OSError, ValueError, subprocess.SubprocessError):''')
s = s.replace("while name in existing:", 'while name in existing or any(manager.path(f"/etc/bhmp/secrets/{name}.{kind}").exists() for kind in ("token", "psk")):')
s = s.replace('exec python3 /usr/local/bin/bhmp.py', 'exec python3 -I /usr/local/bin/bhmp.py')
compile(s, str(manager), "exec")
manager.write_text(s)
PY
chmod 755 "$TMP/$ASSET"
python3 -I "$TMP/manager.py" install --binary "$TMP/$ASSET" --manifest "$TMP/$SUMS_NAME" --manifest-entry "$ASSET"
ok "BHMP installed. Run bhmp to reopen the isolated menu."
/usr/local/bin/bhmp
