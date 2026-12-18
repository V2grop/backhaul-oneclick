#!/usr/bin/env python3
"""Offline independent Backhaul service manager by ir_spoof.

Attribution: https://t.me/ir_spoof
Adapted from the independently authored MIT Netrix manager by ir_spoof;
no obfuscated upstream install script is embedded or evaluated.
BHMP Easy. Python 3.8+ with tomli on versions before 3.11.
"""
from __future__ import annotations

import argparse
import base64
import contextlib
import copy
import hashlib
import ipaddress
import json
import os
import platform
import re
import secrets
import shlex
import stat
import subprocess
import sys
import tempfile
import time
try:
    import tomllib
except ImportError:
    import tomli as tomllib
import urllib.request
from pathlib import Path, PurePosixPath

CHANNEL = "t.me/ir_spoof"
TRANSPORTS = ("tcp", "tcpmux", "xtcpmux", "xtcpmux-hybrid", "ws", "wss", "wsmux", "wssmux", "xwsmux", "anytls", "tun")
IPX_PROFILES = ("icmp", "ipip", "udp", "tcp", "gre", "bip")
TLS_TRANSPORTS = ("wss", "wssmux", "anytls")
SECTIONS = ("listener", "dialer", "transport", "tun", "ipx", "mux", "security", "tls", "tuning", "accept_udp", "hybrid", "logging", "ports")
ID_RE = re.compile(r"[a-z0-9][a-z0-9_-]{0,47}\Z")
SHA_RE = re.compile(r"[0-9a-fA-F]{64}\Z")
KEY_RE = re.compile(r"[a-z][a-z0-9_]*\Z")
MAX_CONFIG_BYTES = 1024 * 1024


class ManagerError(RuntimeError):
    pass


class LocalHealthOnly(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise ManagerError("Local health redirects are not permitted.")


def digest(path: Path) -> str:
    result = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            result.update(block)
    return result.hexdigest()


def tunnel_id(value: str) -> str:
    if not ID_RE.fullmatch(value):
        raise ManagerError("ID must be 1-48 lowercase letters/digits/underscores/hyphens and start with a letter or digit.")
    return value


def safe_file(path: Path) -> None:
    if path.is_symlink() or not path.is_file():
        raise ManagerError("Expected an ordinary local file, not a link or directory.")


def safe_text(value: str) -> str:
    if not isinstance(value, str) or any(ord(c) < 32 or ord(c) == 127 or 0xD800 <= ord(c) <= 0xDFFF for c in value):
        raise ManagerError("Configuration strings cannot contain control characters or invalid Unicode.")
    return value


def atomic_bytes(path: Path, content: bytes, mode: int) -> None:
    if path.is_symlink():
        raise ManagerError("Refusing to replace a symbolic link.")
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temporary = tempfile.mkstemp(prefix=".backhaul-", dir=path.parent)
    try:
        if hasattr(os, "fchmod"):
            os.fchmod(fd, mode)
        with os.fdopen(fd, "wb") as handle:
            handle.write(content)
            handle.flush()
            os.fsync(handle.fileno())
        os.chmod(temporary, mode)
        os.replace(temporary, path)
    finally:
        with contextlib.suppress(FileNotFoundError):
            Path(temporary).unlink()


def json_bytes(value: object) -> bytes:
    return (json.dumps(value, ensure_ascii=True, indent=2, sort_keys=True) + "\n").encode("utf-8")


def toml_value(value: object) -> str:
    if isinstance(value, str):
        return '"' + safe_text(value).replace("\\", "\\\\").replace('"', '\\"') + '"'
    if type(value) is bool:
        return "true" if value else "false"
    if type(value) is int and -(1 << 63) <= value < (1 << 63):
        return str(value)
    if isinstance(value, list) and all(type(item) in (str, int, bool) for item in value):
        return "[" + ", ".join(toml_value(item) for item in value) + "]"
    raise ManagerError("Only simple TOML strings, integers, booleans and scalar arrays are supported.")


def config_bytes(config: dict) -> bytes:
    if not isinstance(config, dict) or set(config) - set(SECTIONS):
        raise ManagerError("Configuration must contain only recognized Backhaul TOML sections.")
    result = [f"# Independent reconstruction by ir_spoof - {CHANNEL}"]
    for section in SECTIONS:
        if section not in config:
            continue
        table = config[section]
        if not isinstance(table, dict):
            raise ManagerError("Each Backhaul section must be a table.")
        result.extend(("", f"[{section}]"))
        for key, value in table.items():
            if not isinstance(key, str) or not KEY_RE.fullmatch(key):
                raise ManagerError("Invalid configuration field name.")
            result.append(f"{key} = {toml_value(value)}")
    content = ("\n".join(result) + "\n").encode("utf-8")
    if len(content) > MAX_CONFIG_BYTES:
        raise ManagerError("Configuration is too large.")
    if tomllib.loads(content.decode("utf-8")) != config:
        raise ManagerError("Configuration did not round-trip through TOML safely.")
    return content


def read_config(path: Path) -> dict:
    safe_file(path)
    if path.stat().st_size > MAX_CONFIG_BYTES:
        raise ManagerError("Configuration is too large.")
    try:
        value = tomllib.loads(path.read_text(encoding="utf-8"))
    except (ValueError, UnicodeError) as error:
        raise ManagerError("Invalid TOML configuration.") from error
    config_bytes(value)
    return value


def expected_digest(binary: Path, sha256: str | None, manifest: Path | None, entry: str | None) -> str:
    if sha256:
        if not SHA_RE.fullmatch(sha256):
            raise ManagerError("Expected SHA-256 must contain exactly 64 hexadecimal characters.")
        return sha256.lower()
    if not manifest:
        raise ManagerError("Supply a trusted --sha256 HASH or a local --manifest FILE.")
    safe_file(manifest)
    if manifest.stat().st_size > MAX_CONFIG_BYTES:
        raise ManagerError("Checksum manifest is too large.")
    selected = entry or binary.name
    found = []
    for line in manifest.read_text(encoding="utf-8").splitlines():
        match = re.fullmatch(r"([0-9a-fA-F]{64})\s+[* ]?(.+)", line)
        if match and match[2] == selected:
            found.append(match[1].lower())
    if len(found) != 1:
        raise ManagerError("Manifest must contain exactly one matching local core checksum entry.")
    return found[0]


def validate_elf(path: Path, machine: str | None = None) -> None:
    with path.open("rb") as handle:
        header = handle.read(64)
    expected = {"x86_64": 62, "amd64": 62, "aarch64": 183, "arm64": 183}.get((machine or platform.machine()).lower())
    if expected is None:
        raise ManagerError("Installer supports Linux amd64 or arm64; rebuild for this architecture.")
    if len(header) < 64 or header[:7] != b"\x7fELF\x02\x01\x01" or header[7] not in (0, 3):
        raise ManagerError("Core must be a 64-bit little-endian Linux ELF executable.")
    if int.from_bytes(header[18:20], "little") != expected or int.from_bytes(header[16:18], "little") not in (2, 3):
        raise ManagerError("Core architecture or executable type does not match this host.")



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

class Manager:
    """--root is an isolated filesystem simulation; it never calls host systemd."""

    def __init__(self, root: Path | None = None, test_core_command: list[str] | None = None):
        self.root = root.resolve() if root else None
        self.test_core_command = test_core_command
        if self.root is not None and self.root == Path(self.root.anchor):
            raise ManagerError("Simulation root must be a dedicated directory, never a filesystem root.")
        if test_core_command and not self.root:
            raise ManagerError("Test core commands require --root simulation.")

    def path(self, logical: str) -> Path:
        value = PurePosixPath(logical)
        if not value.is_absolute() or ".." in value.parts:
            raise ManagerError("Invalid managed path.")
        if not self.root and platform.system() != "Linux":
            raise ManagerError("Production manager requires Linux; use --root for a simulation.")
        candidate = self.root.joinpath(*value.parts[1:]) if self.root else Path(str(value))
        stop = self.root if self.root else Path(candidate.anchor)
        cursor = candidate
        while cursor != stop:
            if cursor.is_symlink():
                raise ManagerError("Managed paths must not pass through symbolic links.")
            cursor = cursor.parent
        return candidate

    @property
    def binary(self) -> Path:
        return self.path("/usr/local/bin/bhmp-core")

    @property
    def state_path(self) -> Path:
        return self.path("/var/lib/bhmp/state.json")

    def config_path(self, name: str) -> Path:
        return self.path(f"/etc/bhmp/{tunnel_id(name)}.toml")

    def openrc(self):
        return not self.root and not Path("/run/systemd/system").is_dir() and Path("/run/openrc").is_dir()

    def service_path(self, name: str) -> Path:
        if self.openrc():
            return self.path(f"/etc/init.d/bhmp-{tunnel_id(name)}")
        return self.path(f"/etc/systemd/system/bhmp-{tunnel_id(name)}.service")

    def require_write(self) -> None:
        if self.root:
            self.root.mkdir(parents=True, exist_ok=True)
        elif platform.system() != "Linux" or os.geteuid() != 0:
            raise ManagerError("Production changes require Linux and sudo.")

    @contextlib.contextmanager
    def lock(self):
        self.require_write()
        target = self.path("/var/lib/bhmp/lock")
        target.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        with target.open("a+b") as handle:
            if platform.system() == "Linux":
                import fcntl
                fcntl.flock(handle, fcntl.LOCK_EX)
            yield

    def state(self) -> dict:
        if not self.state_path.exists():
            return {"schema": 1, "tunnels": {}, "manager_files": {}}
        safe_file(self.state_path)
        try:
            value = json.loads(self.state_path.read_text(encoding="utf-8"))
        except (ValueError, UnicodeError) as error:
            raise ManagerError("Invalid manager state; preserve it for local recovery.") from error
        if not isinstance(value, dict) or value.get("schema") != 1 or not isinstance(value.get("tunnels"), dict) or not isinstance(value.get("manager_files"), dict):
            raise ManagerError("Unsupported manager state.")
        for name in value["tunnels"]:
            tunnel_id(name)
        return value

    def save_state(self, value: dict) -> None:
        atomic_bytes(self.state_path, json_bytes(value), 0o600)

    def command(self, argv: list[str], timeout: int = 30, acceptable=(0,)) -> subprocess.CompletedProcess:
        result = subprocess.run(argv, capture_output=True, text=True, timeout=timeout, shell=False)
        if result.returncode not in acceptable:
            raise ManagerError(f"Command failed with exit code {result.returncode}; inspect local logs for details.")
        return result

    def core_command(self, core: Path, args: list[str]) -> subprocess.CompletedProcess:
        argv = self.test_core_command + args if self.test_core_command else [str(core)] + args
        return self.command(argv, timeout=30)

    def verify_core(self, core: Path) -> str:
        safe_file(core)
        value = self.core_command(core, ["-version"]).stdout.strip()
        if "ir_spoof" not in value or len(value) > 300 or "\n" in value or "\r" in value:
            raise ManagerError("Only the independently rebuilt ir_spoof core is accepted.")
        return value

    def validate_config(self, path: Path, core: Path | None = None) -> None:
        read_config(path)
        selected = core or self.binary
        if core is None and self.state().get("core_sha256") != digest(selected):
            raise ManagerError("Installed core changed outside this manager; reinstall a trusted local build first.")
        self.verify_core(selected)
        self.core_command(selected, ["-c", str(path), "-check"])

    def service(self, action: str, name: str | None = None) -> bool:
        if action not in ("daemon-reload", "is-active", "start", "stop", "restart", "enable", "disable"):
            raise ManagerError("Unsupported service operation.")
        unit = f"bhmp-{tunnel_id(name)}.service" if name else None
        if self.root:
            target = self.path("/var/lib/bhmp/simulation.json")
            data = json.loads(target.read_text()) if target.exists() else {"operations": [], "active": [], "enabled": []}
            if action == "is-active":
                return unit in data["active"]
            data["operations"].append({"action": action, "unit": unit})
            for category, additions, removals in (("active", ("start", "restart"), ("stop",)), ("enabled", ("enable",), ("disable",))):
                if action in additions and unit not in data[category]:
                    data[category].append(unit)
                if action in removals and unit in data[category]:
                    data[category].remove(unit)
            atomic_bytes(target, json_bytes(data), 0o600)
            return True
        if self.openrc():
            if action == "daemon-reload":
                return True
            service = "bhmp-" + tunnel_id(name)
            if action in ("enable", "disable"):
                link = self.path("/etc/runlevels/default") / service
                if link.is_symlink() != (action == "enable"):
                    self.command(["rc-update", "add" if action == "enable" else "del", service, "default"])
                return True
            if action == "is-active":
                return self.command(["rc-service", service, "status"], acceptable=(0, 3)).returncode == 0
            if action == "stop" and not self.service("is-active", name):
                return True
            self.command(["rc-service", service, action], timeout=40)
            return True
        result = self.command(["systemctl", action] + ([unit] if unit else []), timeout=40,
                              acceptable=(0, 3, 4) if action == "is-active" else (0,))
        return result.returncode == 0

    def start_service(self, name: str) -> None:
        if not self.root and not self.service("is-active", name):
            check_resources(read_config(self.config_path(name)))
        self.service("start", name)
        if not self.root:
            # Type=simple acknowledges execution before early config/bind errors exit.
            # This is startup supervision, not a claim of peer connectivity.
            time.sleep(0.5)
            if not self.service("is-active", name):
                raise ManagerError("Service failed during startup; previous managed files will be preserved/restored.")

    def owned(self, name: str, state: dict, missing_ok: bool = False) -> dict:
        name = tunnel_id(name)
        record = state["tunnels"].get(name)
        if not isinstance(record, dict):
            raise ManagerError("This tunnel is not owned by this manager.")
        for target, key in ((self.service_path(name), "unit_sha256"), (self.config_path(name), "config_sha256")):
            if not target.exists():
                if missing_ok:
                    continue
                raise ManagerError("A managed tunnel file is missing; restore it before changing the service.")
            safe_file(target)
            if digest(target) != record.get(key):
                raise ManagerError("A tunnel file changed outside this manager; refusing to modify an unrecognized file.")
        return record

    def unit_bytes(self, name: str) -> bytes:
        name = tunnel_id(name)
        if self.openrc():
            return (f"#!/sbin/openrc-run\ncommand=/usr/local/bin/bhmp-core\n"
                    f'command_args="-c /etc/bhmp/{name}.toml"\n'
                    f"command_background=true\npidfile=/run/bhmp-{name}.pid\n"
                    "umask 077\ndepend() { need net; }\n").encode()
        return (f"# Independent manager by ir_spoof - {CHANNEL}\n"
                "[Unit]\nDescription=Backhaul independent tunnel\nAfter=network-online.target\nWants=network-online.target\n\n"
                f"[Service]\nType=simple\nExecStart=/usr/local/bin/bhmp-core -c /etc/bhmp/{name}.toml\n"
                "Restart=on-failure\nRestartSec=5\nTimeoutStopSec=20\nKillMode=control-group\n"
                "UMask=0077\nLimitNOFILE=1048576\nTasksMax=4096\nLimitCORE=0\nNoNewPrivileges=true\n\n"
                "[Install]\nWantedBy=multi-user.target\n").encode("utf-8")

    def generate_secret(self, name: str, kind: str = "token") -> Path:
        name = tunnel_id(name)
        if kind not in ("token", "psk"):
            raise ManagerError("Secret kind must be token or psk.")
        with self.lock():
            target = self.path(f"/etc/bhmp/secrets/{name}.{kind}")
            if target.exists():
                raise ManagerError("Secret file already exists; privately reuse/transfer it instead of overwriting.")
            target.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
            secret = secrets.token_urlsafe(16) if kind == "token" else base64.b64encode(secrets.token_bytes(32)).decode("ascii")
            atomic_bytes(target, (secret + "\n").encode("ascii"), 0o600)
            return target

    def create(self, name: str, config: dict, replace: bool = False, start: bool = False) -> None:
        name = tunnel_id(name)
        content = config_bytes(config)
        with self.lock():
            state = self.state()
            target, unit = self.config_path(name), self.service_path(name)
            if not self.root:
                check_resources(config)
                if not self.openrc() and name not in state["tunnels"]:
                    unit_state = self.command(["systemctl", "show", "-p", "LoadState", "--value", unit.name], acceptable=(0, 4)).stdout.strip()
                    if unit_state != "not-found":
                        raise ManagerError("Service name already in use.")
            existing = name in state["tunnels"]
            if existing:
                self.owned(name, state)
                if not replace or self.service("is-active", name):
                    raise ManagerError("Stop this manager-owned tunnel and use --replace before replacing it.")
            elif target.exists() or unit.exists():
                raise ManagerError("An unowned config or service uses this ID; choose another ID.")
            target.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
            with tempfile.TemporaryDirectory(prefix=".check-", dir=target.parent) as temporary:
                candidate = Path(temporary) / "config.toml"
                atomic_bytes(candidate, content, 0o600)
                self.validate_config(candidate)
            previous_state = copy.deepcopy(state)
            previous_config = target.read_bytes() if existing else None
            previous_unit = unit.read_bytes() if existing else None
            try:
                atomic_bytes(target, content, 0o600)
                atomic_bytes(unit, self.unit_bytes(name), 0o755 if self.openrc() else 0o644)
                state["tunnels"][name] = {"config_sha256": digest(target), "unit_sha256": digest(unit)}
                self.save_state(state)
                self.service("daemon-reload")
                if start:
                    self.service("enable", name)
                    self.start_service(name)
            except Exception:
                if start:
                    for action in ("stop", "disable"):
                        with contextlib.suppress(Exception):
                            self.service(action, name)
                for path, previous, mode in ((target, previous_config, 0o600), (unit, previous_unit, 0o755 if self.openrc() else 0o644)):
                    if previous is not None:
                        atomic_bytes(path, previous, mode)
                    else:
                        with contextlib.suppress(FileNotFoundError):
                            path.unlink()
                self.save_state(previous_state)
                with contextlib.suppress(Exception):
                    self.service("daemon-reload")
                raise

    def action(self, action: str, name: str) -> None:
        if action not in ("start", "stop", "restart", "delete"):
            raise ManagerError("Unsupported tunnel action.")
        with self.lock():
            state = self.state()
            self.owned(name, state, missing_ok=action == "delete")
            if action in ("start", "restart"):
                self.validate_config(self.config_path(name))
            if action == "delete":
                delete_locked(self, state, name)
            else:
                if action == "start":
                    self.service("enable", name)
                    self.start_service(name)
                elif action == "restart":
                    self.service("stop", name)
                    self.start_service(name)
                else:
                    self.service(action, name)

    def status(self, name: str | None = None) -> list[dict]:
        state = self.state()
        names = [tunnel_id(name)] if name else sorted(state["tunnels"])
        result = []
        for item in names:
            self.owned(item, state)
            result.append({"id": item, "active": self.service("is-active", item)})
        return result

    def manager_payloads(self) -> dict[str, bytes]:
        return {
            "/usr/local/bin/bhmp.py": Path(__file__).read_bytes(),
            "/usr/local/bin/bhmp": b'#!/bin/sh\n# Offline manager by ir_spoof - t.me/ir_spoof\nexec python3 -I /usr/local/bin/bhmp.py "$@"\n',
        }

    def install(self, source: Path, expected: str, replace_existing: bool = False, previous_sha256: str | None = None) -> str:
        safe_file(source)
        if not SHA_RE.fullmatch(expected) or digest(source) != expected.lower():
            raise ManagerError("Local core SHA-256 does not match the expected trusted checksum.")
        expected = expected.lower()
        validate_elf(source)
        with self.lock():
            state = self.state()
            old_state = copy.deepcopy(state)
            target = self.binary
            if target.exists():
                safe_file(target)
                previous = digest(target)
                if state.get("core_sha256") != previous and not (replace_existing and previous_sha256 == previous):
                    raise ManagerError("Existing core is unowned; preserve it or explicitly supply its exact previous SHA-256.")
            payloads = self.manager_payloads()
            snapshots = {}
            for logical in payloads:
                path = self.path(logical)
                if path.exists():
                    safe_file(path)
                    if digest(path) != state["manager_files"].get(logical):
                        raise ManagerError("An existing manager file is not recognized; refusing to overwrite it.")
                    snapshots[logical] = (path.read_bytes(), stat.S_IMODE(path.stat().st_mode))
                else:
                    snapshots[logical] = None
            active = []
            for name in state["tunnels"]:
                self.owned(name, state)
                if self.service("is-active", name):
                    active.append(name)
            candidate = self.path("/usr/local/bin/.bhmp-candidate")
            backup = self.path("/usr/local/bin/.bhmp-rollback")
            if candidate.exists() or backup.exists():
                raise ManagerError("An unfinished installation exists; inspect candidate/rollback files locally.")
            existed = target.exists()
            old_mode = stat.S_IMODE(target.stat().st_mode) if existed else 0o755
            stopped, replaced, managers_changed = [], False, []
            completed = restored = False
            try:
                atomic_bytes(candidate, source.read_bytes(), 0o755)
                if digest(candidate) != expected:
                    raise ManagerError("Core changed during copying; cancelled before installation.")
                version = self.verify_core(candidate)
                for name in state["tunnels"]:
                    self.validate_config(self.config_path(name), core=candidate)
                for name in active:
                    self.service("stop", name)
                    stopped.append(name)
                if existed:
                    atomic_bytes(backup, target.read_bytes(), old_mode)
                os.replace(candidate, target)
                replaced = True
                for logical, content in payloads.items():
                    atomic_bytes(self.path(logical), content, 0o755)
                    managers_changed.append(logical)
                    state["manager_files"][logical] = hashlib.sha256(content).hexdigest()
                for name in active:
                    self.start_service(name)
                state["core_sha256"], state["core_version"] = expected, version
                self.save_state(state)
                completed = True
                return version
            except Exception:
                if replaced:
                    for name in active:
                        with contextlib.suppress(Exception):
                            self.service("stop", name)
                    if existed and backup.exists():
                        os.replace(backup, target)
                        restored = True
                    elif not existed:
                        with contextlib.suppress(FileNotFoundError):
                            target.unlink()
                for logical in managers_changed:
                    prior = snapshots[logical]
                    if prior is None:
                        with contextlib.suppress(FileNotFoundError):
                            self.path(logical).unlink()
                    else:
                        atomic_bytes(self.path(logical), prior[0], prior[1])
                self.save_state(old_state)
                for name in stopped:
                    with contextlib.suppress(Exception):
                        self.start_service(name)
                raise
            finally:
                cleanup = [candidate]
                # A failed restore must retain the last known-good backup for local recovery.
                if not replaced or completed or restored:
                    cleanup.append(backup)
                for path in cleanup:
                    with contextlib.suppress(FileNotFoundError):
                        path.unlink()

    def change_source(self, name: str, local_ips: list[str] | None = None, spoof_source: str | None = None,
                      expected_peer_source: str | None = None, clear_bind: bool = False, clear_spoof: bool = False) -> None:
        if not (local_ips or spoof_source is not None or expected_peer_source is not None or clear_bind or clear_spoof):
            raise ManagerError("Choose an assigned local bind address or an explicit IPX spoof change.")
        if clear_bind and local_ips or clear_spoof and (spoof_source is not None or expected_peer_source is not None):
            raise ManagerError("Clear and set options cannot be combined for the same source setting.")
        with self.lock():
            state = self.state()
            self.owned(name, state)
            target = self.config_path(name)
            previous = target.read_bytes()
            old_state = copy.deepcopy(state)
            config = read_config(target)
            if local_ips or clear_bind:
                if "dialer" not in config or config.get("tun", {}).get("encapsulation") == "ipx":
                    raise ManagerError("Assigned local bind selection requires a non-IPX dialer.")
                for key in ("local_addr", "local_addrs"):
                    config["dialer"].pop(key, None)
                if local_ips:
                    values = [bind_address(value) for value in local_ips]
                    config["dialer"]["local_addr" if len(values) == 1 else "local_addrs"] = values[0] if len(values) == 1 else values
            if spoof_source is not None or expected_peer_source is not None or clear_spoof:
                if config.get("transport", {}).get("type") != "tun" or config.get("tun", {}).get("encapsulation") != "ipx" or "ipx" not in config:
                    raise ManagerError("Raw source spoof settings require an explicitly configured TUN/IPX tunnel.")
                if clear_spoof:
                    config["ipx"].pop("spoof_src_ip", None)
                    config["ipx"].pop("spoof_dst_ip", None)
                for key, value in (("spoof_src_ip", spoof_source), ("spoof_dst_ip", expected_peer_source)):
                    if value is not None:
                        config["ipx"][key] = literal_ip(value, ipv4=True)
            content = config_bytes(config)
            with tempfile.TemporaryDirectory(prefix=".check-", dir=target.parent) as folder:
                check = Path(folder) / "config.toml"
                atomic_bytes(check, content, 0o600)
                self.validate_config(check)
            active = self.service("is-active", name)
            stopped = False
            try:
                if active:
                    self.service("stop", name)
                    stopped = True
                atomic_bytes(target, content, 0o600)
                state["tunnels"][name]["config_sha256"] = digest(target)
                if active:
                    self.start_service(name)
                self.save_state(state)
            except Exception:
                if stopped:
                    with contextlib.suppress(Exception):
                        self.service("stop", name)
                atomic_bytes(target, previous, 0o600)
                self.save_state(old_state)
                if stopped:
                    with contextlib.suppress(Exception):
                        self.start_service(name)
                raise

    def health(self, name: str) -> dict:
        self.owned(name, self.state())
        config = read_config(self.config_path(name))
        port = config.get("tun", {}).get("health_port", 0)
        if type(port) is not int or not 1 <= port <= 65535:
            raise ManagerError("This config has no valid local TUN health port.")
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), LocalHealthOnly())
        with opener.open(f"http://127.0.0.1:{port}/health", timeout=3) as response:
            content = response.read(MAX_CONFIG_BYTES + 1)
        if len(content) > MAX_CONFIG_BYTES:
            raise ManagerError("Local health response is too large.")
        try:
            value = json.loads(content)
        except ValueError as error:
            raise ManagerError("Invalid local health response.") from error
        if not isinstance(value, dict):
            raise ManagerError("Invalid local health response.")
        return value


def literal_ip(value: str, ipv4: bool = False) -> str:
    try:
        result = ipaddress.ip_address(value)
    except ValueError as error:
        raise ManagerError("Expected a literal IP address, never a lookup hostname.") from error
    if ipv4 and result.version != 4:
        raise ManagerError("IPX outer addresses must be IPv4.")
    if result.is_multicast or result.is_unspecified:
        raise ManagerError("Source addresses must be specific unicast IPs.")
    return str(result)


def bind_address(value: str) -> str:
    # Bare IPv4/IPv6, [IPv6]:port or IPv4:port. No DNS lookup occurs here.
    try:
        return literal_ip(value)
    except ManagerError:
        if value.startswith("[") and "]:" in value:
            host, port = value[1:].rsplit("]:", 1)
        elif value.count(":") == 1:
            host, port = value.rsplit(":", 1)
        else:
            raise ManagerError("Local bind must be a literal IP or IP:port; brackets are required for IPv6 ports.")
        host = literal_ip(host)
        if not port.isascii() or not port.isdigit() or not 0 <= int(port) <= 65535:
            raise ManagerError("Invalid local bind port.")
        return f"[{host}]:{int(port)}" if ":" in host else f"{host}:{int(port)}"


def read_secret(path: Path, kind: str) -> str:
    safe_file(path)
    if path.stat().st_size > 4096:
        raise ManagerError("Secret file is too large.")
    if platform.system() == "Linux" and stat.S_IMODE(path.stat().st_mode) & 0o077:
        raise ManagerError("Secret file must have mode 0600 or stricter.")
    try:
        value = path.read_text(encoding="ascii").strip()
    except UnicodeError as error:
        raise ManagerError("Secret must be ASCII text.") from error
    safe_text(value)
    if kind == "psk":
        try:
            if len(base64.b64decode(value, validate=True)) != 32:
                raise ValueError()
        except (ValueError, base64.binascii.Error) as error:
            raise ManagerError("IPX PSK must be base64 encoding exactly 32 random bytes.") from error
    elif not 16 <= len(value) <= 512:
        raise ManagerError("Token must contain 16-512 ASCII characters; use a generated random token.")
    return value


def ports(value: str) -> list[str]:
    result = []
    for item in value.split(","):
        item = item.strip()
        if not item:
            continue
        if not re.fullmatch(r"[0-9]+(?:-[0-9]+)?(?:[=:][0-9]+)?", item):
            raise ManagerError("Port maps use PORT, PORT=TARGET, FIRST-LAST or FIRST-LAST:TARGET.")
        if any(not 1 <= int(number) <= 65535 for number in re.findall(r"[0-9]+", item)):
            raise ManagerError("Mapped ports must be between 1 and 65535.")
        range_part = re.split(r"[=:]", item)[0]
        if "-" in range_part and int(range_part.split("-")[0]) > int(range_part.split("-")[1]):
            raise ManagerError("Port range is reversed.")
        result.append(item)
    return result


def build_config(args: argparse.Namespace) -> dict:
    if args.config:
        return read_config(Path(args.config))
    if args.mode not in ("server", "client") or not args.secret_file:
        raise ManagerError("Supply --config FILE or --mode server/client and a private --secret-file.")
    is_ipx = args.transport == "tun" and args.encapsulation == "ipx"
    if args.encapsulation == "ipx" and args.transport != "tun":
        raise ManagerError("IPX encapsulation requires TUN transport.")
    if (args.spoof_source or args.expected_peer_source or args.local_ip or args.peer_ip or args.interface) and not is_ipx:
        raise ManagerError("Outer IP/interface and raw spoof settings apply only to TUN/IPX.")
    if args.source_bind and (args.mode != "client" or is_ipx):
        raise ManagerError("Assigned source binds apply only to non-IPX dialers.")
    if args.accept_udp and (args.mode != "server" or args.transport != "tcp"):
        raise ManagerError("UDP-over-TCP acceptance applies only to a TCP server.")
    if args.proxy_protocol and (args.mode != "server" or args.transport in ("tun", "ws")):
        raise ManagerError("PROXY protocol applies only to supported non-TUN server transports.")
    if args.edge and (args.mode != "client" or args.transport not in ("ws", "wss", "wsmux", "wssmux", "xwsmux")):
        raise ManagerError("Edge destination applies only to a WebSocket dialer.")
    if (args.cert or args.key or args.ca or args.sni) and args.transport not in TLS_TRANSPORTS:
        raise ManagerError("TLS options apply only to TLS transports.")
    if args.mode == "client" and (args.cert or args.key) or args.mode == "server" and args.ca:
        raise ManagerError("Use certificate/key on the TLS server and CA trust file on its client.")
    if args.mode != "server" and args.ports:
        raise ManagerError("Port mappings belong to the public server role.")
    if not 1 <= args.pool <= 4096:
        raise ManagerError("Connection pool must be between 1 and 4096.")
    secret = read_secret(Path(args.secret_file), "psk" if is_ipx else "token")
    config = {"transport": {"type": args.transport, "heartbeat_interval": 10, "heartbeat_timeout": 25},
              "security": {}, "tuning": {"auto_tuning": False, "tuning_profile": "balanced", "workers": 0},
              "logging": {"log_level": "info"}}
    if is_ipx:
        if not (args.local_ip and args.peer_ip and args.interface):
            raise ManagerError("IPX requires --local-ip, --peer-ip and --interface.")
        config["ipx"] = {"mode": args.mode, "profile": args.ipx_profile,
                         "listen_ip": literal_ip(args.local_ip, ipv4=True), "dst_ip": literal_ip(args.peer_ip, ipv4=True),
                         "interface": safe_text(args.interface)}
        config["security"] = {"enable_encryption": True, "algorithm": "aes-256-gcm", "psk": secret, "kdf_iterations": 100000}
        for key, value in (("spoof_src_ip", args.spoof_source), ("spoof_dst_ip", args.expected_peer_source)):
            if value:
                config["ipx"][key] = literal_ip(value, ipv4=True)
        if args.ipx_profile == "icmp":
            config["ipx"].update({"icmp_type": 0, "icmp_code": 0})
    else:
        config["security"] = {"token": secret}
        config["transport"].update({"nodelay": True, "keepalive_period": 40})
        if args.transport in ("xwsmux", "xtcpmux", "xtcpmux-hybrid"):
            config["transport"].update({"adaptive_pool": True, "keepalive_period": 20,
                                         "heartbeat_interval": 5, "heartbeat_timeout": 15})
        if args.mode == "server":
            config["listener"] = {"bind_addr": safe_text(args.listen)}
            if args.accept_udp:
                if args.transport != "tcp":
                    raise ManagerError("--accept-udp applies only to TCP server transport.")
                config["transport"]["accept_udp"] = True
                config["accept_udp"] = {"ring_size": 64, "frame_size": 2048, "peer_idle_timeout_s": 120, "write_timeout_ms": 3}
            if args.proxy_protocol:
                config["transport"]["proxy_protocol"] = True
        else:
            if not args.peer:
                raise ManagerError("Client requires --peer HOST:PORT.")
            config["dialer"] = {"remote_addr": safe_text(args.peer), "dial_timeout": 10,
                                "retry_interval": 2 if args.transport in ("xwsmux", "xtcpmux", "xtcpmux-hybrid") else 3}
            if args.edge:
                config["dialer"]["edge_ip"] = safe_text(args.edge)
            if args.source_bind:
                values = [bind_address(value) for value in args.source_bind]
                config["dialer"]["local_addr" if len(values) == 1 else "local_addrs"] = values[0] if len(values) == 1 else values
            if args.transport != "tun":
                config["transport"]["connection_pool"] = args.pool
    if args.transport.endswith("mux") or args.transport == "xtcpmux-hybrid":
        config["mux"] = {"mux_version": 2, "mux_concurrency": 8, "mux_framesize": 32768,
                         "mux_recievebuffer": 4194304, "mux_streambuffer": 2097152}
        if args.transport in ("xwsmux", "xtcpmux", "xtcpmux-hybrid"):
            config["mux"].update({"mux_streambuffer": 1048576, "stream_open_timeout": 5})
    if args.transport == "xtcpmux-hybrid":
        # The QUIC UDP sidecar uses the same host and port number as the XTCPMUX
        # TCP listener/dialer. TCP and UDP sockets can safely share a port number.
        if args.mode == "server":
            config["hybrid"] = {"udp_listen_addr": safe_text(args.listen), "udp_fallback": True,
                                "max_udp_flows": 4096, "max_datagram_payload": 1100}
        else:
            config["hybrid"] = {"udp_peer_addr": safe_text(args.peer), "udp_fallback": True,
                                "max_udp_flows": 4096, "max_datagram_payload": 1100}
    if args.transport == "tun":
        local = args.tun_local or ("10.200.0.1/30" if args.mode == "server" else "10.200.0.2/30")
        remote = args.tun_remote or ("10.200.0.2/30" if args.mode == "server" else "10.200.0.1/30")
        ipaddress.ip_interface(local)
        ipaddress.ip_interface(remote)
        config["tun"] = {"encapsulation": args.encapsulation, "name": safe_text(args.tun_name), "local_addr": local,
                         "remote_addr": remote, "health_port": args.health_port, "mtu": args.tun_mtu or (1320 if is_ipx else 1500)}
    if args.transport in TLS_TRANSPORTS:
        config["tls"] = {"insecure_skip_verify": False}
        if args.sni:
            config["tls"]["sni"] = safe_text(args.sni)
        if args.mode == "server":
            if not (args.cert and args.key):
                raise ManagerError("TLS server requires existing --cert and --key files.")
            config["tls"].update({"tls_cert": safe_text(args.cert), "tls_key": safe_text(args.key)})
        elif args.ca:
            config["tls"]["ca_file"] = safe_text(args.ca)
    if args.mode == "server":
        config["ports"] = {"mapping": ports(args.ports)}
        if args.transport == "tun":
            config["ports"]["forwarder"] = "backhaul"
    config_bytes(config)
    return config


def prompt(label: str, default: str = "") -> str:
    return input(label + (f" [{default}]" if default else "") + ": ").strip() or default


def bounded_prompt(label: str, default: int, minimum: int, maximum: int) -> int:
    raw = prompt(f"{label} ({minimum}-{maximum})", str(default))
    if not raw.isdigit():
        raise ManagerError(f"{label} must be a whole number.")
    value = int(raw)
    if not minimum <= value <= maximum:
        raise ManagerError(f"{label} must be between {minimum} and {maximum}.")
    return value


def collect_xtcpmux_manual(role: str) -> dict:
    """Collect explicit XTCPMUX values before creating or storing credentials."""
    print("\n=== Manual XTCPMUX Settings ===")
    print("Manual mode disables adaptive pool resizing and automatic tuning.")
    pool = None
    if role == "client":
        pool = bounded_prompt("Client connection pool sessions", 8, 1, 128)
    else:
        print("Server accepts client-created sessions; connection pool is set on the client.")
    concurrency = bounded_prompt("MUX streams per session", 64, 1, 512)
    capacity = min(pool * concurrency, 32768) if pool is not None else 32768
    maximum = bounded_prompt("XTCP Max - maximum simultaneous streams", min(capacity, 4096), 1, capacity)
    frame_text = prompt("MUX frame size bytes (4096/8192/16384/32768)", "32768")
    if frame_text not in ("4096", "8192", "16384", "32768"):
        raise ManagerError("Frame size must be 4096, 8192, 16384 or 32768 bytes.")
    receive_mib = bounded_prompt("MUX receive buffer MiB", 4, 1, 16)
    stream_mib = bounded_prompt("MUX stream buffer MiB", 1, 1, 4)
    workers = bounded_prompt("Core workers (0 uses core default)", 2, 0, 16)
    return {"pool": pool, "concurrency": concurrency, "maximum": maximum,
            "frame": int(frame_text), "receive_mib": receive_mib,
            "stream_mib": stream_mib, "workers": workers}


def apply_xtcpmux_manual(config: dict, settings: dict) -> None:
    """Apply previously collected fixed XTCPMUX values to a validated base config."""
    if settings["pool"] is not None:
        config["transport"]["connection_pool"] = settings["pool"]
    else:
        config["transport"].pop("connection_pool", None)
    config["transport"].update(adaptive_pool=False, nodelay=True, keepalive_period=20,
                               heartbeat_interval=5, heartbeat_timeout=30)
    config["mux"].update(mux_concurrency=settings["concurrency"],
                         mux_framesize=settings["frame"],
                         mux_recievebuffer=settings["receive_mib"] * 1024 * 1024,
                         mux_streambuffer=settings["stream_mib"] * 1024 * 1024,
                         stream_open_timeout=5)
    config.setdefault("tuning", {}).update(auto_tuning=False, workers=settings["workers"],
                                           tuning_profile="balanced", buffer_profile="balanced",
                                           max_connections=settings["maximum"])
    print("Manual XTCPMUX:", mux_summary(config))
    print("Match streams/session and frame/buffer values on both peers; pool is client-side.")

def add_health(manager, config):
    import socket
    if config["transport"]["type"] == "tun" or config.get("tun", {}).get("health_port"):
        return
    used = set()
    for other in manager.state()["tunnels"]:
        path = manager.config_path(other)
        if path.is_file():
            used.add(read_config(path).get("tun", {}).get("health_port"))
    if "listener" in config:
        used.add(int(config["listener"]["bind_addr"].rsplit(":",1)[-1]))
    for mapping in config.get("ports", {}).get("mapping", []):
        bounds = re.split("[=:]", mapping)[0].split("-")
        used.update(range(int(bounds[0]), int(bounds[-1])+1))
    for port in range(19081, 19337):
        if port in used:
            continue
        with socket.socket() as probe:
            try:
                probe.bind(("127.0.0.1",port))
            except OSError:
                continue
        config["tun"] = {"health_port":port}
        return
    raise ManagerError("No available loopback health port.")


def peer_state(manager, name, active):
    if not active:
        return "STOPPED"
    cfg = read_config(manager.config_path(name))
    if cfg["transport"]["type"] == "tun":
        return "SERVICE UP | TUN peer unverified"
    if not cfg.get("tun", {}).get("health_port"):
        return "SERVICE UP | session unknown (legacy config)"
    if manager.root:
        return "SIMULATED"
    try:
        report = manager.health(name)
        if report.get("channel") != "ir_spoof" or not report.get("ready"):
            return "SERVICE UP | core not ready"
        count = int(report["sessions"])
        rejected = int(report["rejected"])
        if count > 0:
            return f"AUTHENTICATED | sessions={count} streams={int(report['streams'])}"
        if rejected:
            return f"NO SESSION | rejected={rejected} (check token and transport)"
        return "NO SESSION | waiting for peer" if "listener" in cfg else "NO SESSION | check server address, listener and network"
    except (KeyError, ValueError, OSError, TypeError, ManagerError):
        return "SERVICE UP | health unavailable"


def quick_client(manager):
    if not sys.stdin.isatty():
        raise ManagerError("Use a private interactive terminal.")
    peer = prompt("Iran server IP:port (XTCPMUX)")
    host, sep, port = peer.rpartition(":")
    if not host or not sep or not port.isdigit() or not 1 <= int(port) <= 65535 or any(c.isspace() for c in host):
        raise ManagerError("Expected server IP:port")
    name = f"client-{int(port)}"
    for entry in manager.status():
        config = read_config(manager.config_path(entry["id"]))
        if config.get("dialer", {}).get("remote_addr") == peer:
            name = entry["id"]
            break
    else:
        if name in manager.state()["tunnels"]:
            raise ManagerError("Another client uses this ID. Use custom setup (1).")
    existing = name in manager.state()["tunnels"]
    if existing:
        cfg = read_config(manager.config_path(name))
        if cfg["transport"]["type"] != "xtcpmux":
            raise ManagerError("Different transport already configured. No changes made.")
        if not yes(f"Update token and restart only {name}?"):
            return
    token = paste_token()
    if existing:
        rotate_token(manager, name, token)
        if not manager.service("is-active",name):
            manager.action("start", name)
    else:
        with tempfile.TemporaryDirectory() as temp:
            key = Path(temp)/"key"
            atomic_bytes(key, token.encode(), 0o600)
            config = build_config(parser().parse_args(["create", name, "--mode", "client", "--transport", "xtcpmux", "--peer", peer, "--secret-file", str(key), "--pool", "8"]))
            add_health(manager, config)
            manager.create(name,config,start=True)
    print("Client token saved. Checking for an authenticated session...")
    for attempt in range(9):
        result = peer_state(manager,name,manager.service("is-active",name))
        if result.startswith("AUTHENTICATED") or manager.root or attempt == 8:
            break
        time.sleep(1)
    print(name, result)


def _show_tunnel_status(manager: Manager) -> list[dict]:
    tunnels = manager.status()
    print("\n=== Tunnel Status ===")
    if not tunnels:
        print("No Backhaul tunnels have been configured.")
        return tunnels
    for index, item in enumerate(tunnels, 1):
        state = peer_state(manager, item["id"], item["active"])
        print(f"{index}) {item['id']:<28} {state}")
    return tunnels


def _select_tunnel(manager: Manager) -> str | None:
    tunnels = _show_tunnel_status(manager)
    if not tunnels:
        return None
    choice = prompt("Select tunnel number (0 to go back)", "0")
    if choice == "0":
        return None
    if not choice.isdigit() or not 1 <= int(choice) <= len(tunnels):
        print("Invalid selection.")
        return None
    return tunnels[int(choice) - 1]["id"]


def _manage_tunnels(manager: Manager) -> None:
    while True:
        name = _select_tunnel(manager)
        if name is None:
            return
        print(f"\n=== Manage {name} ===")
        print("1) Status")
        print("2) Start")
        print("3) Stop")
        print("4) Restart")
        print("5) Change source settings")
        print("6) Delete tunnel")
        print("0) Back")
        action = prompt("Select action", "0")
        try:
            if action == "0":
                return
            if action == "1":
                print(json.dumps(manager.status(name), indent=2))
            elif action in ("2", "3", "4"):
                operation = {"2": "start", "3": "stop", "4": "restart"}[action]
                manager.action(operation, name)
                print(f"{name}: {operation} completed.")
            elif action == "5":
                kind = prompt("Change assigned local bind or IPX spoof? bind/spoof", "bind")
                if kind == "bind":
                    value = prompt("Assigned local source IP")
                    manager.change_source(name, local_ips=[value])
                elif kind == "spoof":
                    source_ip = prompt("Raw source IPv4; empty keeps current")
                    peer_ip = prompt("Expected peer raw source IPv4; empty keeps current")
                    manager.change_source(name, spoof_source=source_ip or None,
                                          expected_peer_source=peer_ip or None)
                else:
                    raise ManagerError("Unknown source operation.")
                print("Source settings updated.")
            elif action == "6":
                remove_one(manager, name)
                return
            else:
                print("Invalid selection.")
        except ManagerError as error:
            print(str(error), file=sys.stderr)
        except (OSError, ValueError, subprocess.SubprocessError):
            print("Operation failed. Check the tunnel configuration and service logs.", file=sys.stderr)


def show_token(value, label="IRAN SERVER TOKEN"):
    import shutil
    if not (sys.stdout.isatty() and sys.stdin.isatty()):
        print("Use menu 10 in a private terminal to view this token.")
        return
    # DECDWL is line-local. Unsupported terminals still get bold bright blue.
    wide = "\033#6" if shutil.get_terminal_size().columns > 2 * len(value) and os.getenv("TERM") != "dumb" else ""
    print(f"\n\033[1;94m{label}  |  COPY THIS LINE BELOW\033[0m")
    print(f"{wide}\033[1;94m{value}\033[0m\n", flush=True)


def show_existing(manager):
    name = _select_tunnel(manager)
    if name:
        cfg = read_config(manager.config_path(name))
        if "listener" not in cfg or "token" not in cfg.get("security", {}):
            raise ManagerError("Select a server with a token.")
        show_token(cfg["security"]["token"])


def paste_token(kind="token"):
    if not sys.stdin.isatty() or not sys.stdout.isatty():
        raise ManagerError("Use an interactive terminal.")
    label = "TOKEN" if kind == "token" else "PSK"
    while True:
        value = input(f"\033[1;94mPASTE IRAN SERVER {label} HERE (visible) > \033[0m").strip()
        if kind == "token":
            valid = bool(re.fullmatch(r"[A-Za-z0-9_-]{22}|[a-f0-9]{64}", value))
        else:
            try:
                valid = len(base64.b64decode(value, validate=True)) == 32
            except (ValueError, base64.binascii.Error):
                valid = False
        if valid:
            print(f"\033[1;32m{label} RECEIVED | {len(value)} characters\033[0m")
            return value
        print("Paste the complete generated value, or Ctrl+C to cancel.")


def enter_secret(manager, role, name, kind):
    if role == "server":
        return manager.generate_secret(name, kind), True
    raw = paste_token(kind)
    with manager.lock():
        dest = manager.path(f"/etc/bhmp/secrets/{name}.{kind}")
        if dest.exists():
            raise ManagerError("Secret file exists. Retry with a new tunnel ID.")
        dest.parent.mkdir(parents=True, mode=0o700, exist_ok=True)
        atomic_bytes(dest, (raw + "\n").encode("ascii"), 0o600)
        return dest, False


def rotate_token(manager, name=None, supplied=None):
    if name is None:
        name = _select_tunnel(manager)
    if not name:
        return
    if supplied is None and not yes("Replace server token and restart this tunnel if active?"):
        return
    with manager.lock():
        state = manager.state()
        manager.owned(name, state)
        target = manager.config_path(name)
        config = read_config(target)
        if ("listener" if supplied is None else "dialer") not in config or "token" not in config.get("security", {}):
            raise ManagerError("Select a server tunnel using token authentication.")
        dest = manager.path(f"/etc/bhmp/secrets/{name}.token")
        old = dest.read_bytes() if dest.exists() else None
        if old is not None and read_secret(dest, "token") != config["security"]["token"]:
            raise ManagerError("The saved token differs from this tunnel. Refusing to overwrite it.")
        dest.parent.mkdir(parents=True, mode=0o700, exist_ok=True)
        previous = target.read_bytes()
        add_health(manager, config)
        new = supplied or secrets.token_urlsafe(16)
        config["security"]["token"] = new
        content = config_bytes(config)
        with tempfile.TemporaryDirectory(dir=target.parent) as tmp:
            check = Path(tmp) / "config.toml"
            atomic_bytes(check, content, 0o600)
            manager.validate_config(check)
        active = manager.service("is-active", name)
        if active:
            manager.service("stop", name)
        try:
            atomic_bytes(dest, (new + "\n").encode("ascii"), 0o600)
            atomic_bytes(target, content, 0o600)
            state["tunnels"][name]["config_sha256"] = digest(target)
            if active:
                manager.start_service(name)
            manager.save_state(state)
        except BaseException:
            if active:
                with contextlib.suppress(Exception):
                    manager.service("stop", name)
            atomic_bytes(target, previous, 0o600)
            if old is None:
                dest.unlink(missing_ok=True)
            else:
                atomic_bytes(dest, old, 0o600)
            state["tunnels"][name]["config_sha256"] = digest(target)
            manager.save_state(state)
            if active:
                manager.start_service(name)
            raise
    if supplied is not None:
        return
    if not active:
        print("Server is stopped. Use menu 2 to start it.")
    print(f"New token saved in {dest}. Update the peer.")
    show_token(new)


def _configure_tunnel(manager: Manager) -> None:
    print("\n=== Configure a New Tunnel ===")
    print("New tunnels start automatically. Tokens are visible on screen.")
    print("1) Server (Iran side)")
    print("2) Client (remote side)")
    role_choice = prompt("Select role [1/2]", "1")
    if role_choice not in ("1", "2"):
        raise ManagerError("Invalid role selection.")
    role = "server" if role_choice == "1" else "client"

    print("\n=== Transport Configuration ===")
    for index, transport_name in enumerate(TRANSPORTS, 1):
        print(f"{index:2}) {transport_name}")
    transport_choice = prompt("Select transport", "2")
    if transport_choice.isdigit() and 1 <= int(transport_choice) <= len(TRANSPORTS):
        transport = TRANSPORTS[int(transport_choice) - 1]
    elif transport_choice in TRANSPORTS:
        transport = transport_choice
    else:
        raise ManagerError("Invalid transport selection.")

    xtcpmux_mode = "automatic"
    if transport in ("xtcpmux", "xtcpmux-hybrid"):
        print("\nXTCPMUX setup mode")
        print("1) Automatic - current defaults")
        print("2) Manual - customize pool, XTCP Max, concurrency and buffers")
        print("3) Social Browsing - Fast-compatible capacity for high concurrent feeds")
        print("MTU applies to TUN interfaces, not to the XTCPMUX TCP transport.")
        if transport == "xtcpmux-hybrid":
            print("Hybrid uses XTCPMUX over TCP plus authenticated QUIC over UDP on the same port number.")
            print("Allow both TCP and UDP in the server firewall. UDP falls back to XTCPMUX when unavailable.")
        xtcpmux_mode = prompt("Select setup mode [1/3]", "1")
        if xtcpmux_mode not in ("1", "2", "3"):
            raise ManagerError("Invalid XTCPMUX setup mode.")

    argv = ["create", "--mode", role, "--transport", transport]
    if role == "server":
        listen = prompt("Bind address or tunnel port", "0.0.0.0:8443")
        if listen.isdigit():
            listen = "0.0.0.0:" + listen
        port_text = listen.rsplit(":", 1)[-1]
        if not port_text.isdigit() or not 1 <= int(port_text) <= 65535:
            raise ManagerError("Invalid tunnel port.")
        argv += ["--listen", listen]
    else:
        peer = prompt("Iran server IP:port or hostname:port")
        if ":" not in peer:
            raise ManagerError("Server address must include a port.")
        port_text = peer.rsplit(":", 1)[-1]
        if not port_text.isdigit() or not 1 <= int(port_text) <= 65535:
            raise ManagerError("Invalid server port.")
        argv += ["--peer", peer]

    # IDs are generated from the role and port; users never need to invent one.
    base_name = f"{role}-{int(port_text)}"
    existing = {item["id"] for item in manager.status()}
    name = base_name
    suffix = 2
    while name in existing or any(manager.path(f"/etc/bhmp/secrets/{name}.{kind}").exists() for kind in ("token", "psk")):
        name = f"{base_name}-{suffix}"
        suffix += 1
    argv.insert(1, name)

    argv += ["--pool", "8"]

    if transport == "tun":
        encapsulation = prompt("TUN encapsulation [tcp/ipx]", "tcp")
        if encapsulation not in ("tcp", "ipx"):
            raise ManagerError("TUN encapsulation must be tcp or ipx.")
        argv += ["--encapsulation", encapsulation]
        kind = "psk" if encapsulation == "ipx" else "token"
    else:
        kind = "token"



    if role == "server":
        ports_value = prompt("Forwarded ports (example: 443 or 2444=443; empty for TUN only)")
        if ports_value:
            argv += ["--ports", ports_value]
        elif transport != "tun":
            raise ManagerError("At least one forwarded port is required for server mode.")

    if transport == "tun":
        if encapsulation == "ipx":
            profile = prompt("IPX profile " + "/".join(IPX_PROFILES), "udp")
            argv += ["--ipx-profile", profile,
                     "--local-ip", prompt("Actual local outer IPv4"),
                     "--peer-ip", prompt("Actual peer outer IPv4"),
                     "--interface", prompt("Physical interface")]
            spoof = prompt("Raw packet spoof source IPv4; empty disables")
            expected = prompt("Expected peer spoof source IPv4; empty uses actual peer")
            if spoof:
                argv += ["--spoof-source", spoof]
            if expected:
                argv += ["--expected-peer-source", expected]
        local_default = "10.200.0.1/30" if role == "server" else "10.200.0.2/30"
        peer_default = "10.200.0.2/30" if role == "server" else "10.200.0.1/30"
        argv += ["--tun-name", prompt("TUN device name", "bhmp0"),
                 "--tun-local", prompt("Local TUN CIDR", local_default),
                 "--tun-remote", prompt("Peer TUN CIDR", peer_default),
                 "--health-port", prompt("Loopback health port", "19080"),
                 "--tun-mtu", prompt("TUN MTU", "1320" if encapsulation == "ipx" else "1500")]

    if transport in TLS_TRANSPORTS:
        argv += ["--sni", prompt("TLS SNI / certificate name")]
        if role == "server":
            argv += ["--cert", prompt("TLS certificate file"),
                     "--key", prompt("TLS private key file")]
        else:
            ca = prompt("Optional CA/certificate trust file; empty uses system roots")
            if ca:
                argv += ["--ca", ca]

    if role == "server" and transport != "tun":
        for other in existing:
            cfg = read_config(manager.config_path(other))
            if cfg.get("listener", {}).get("bind_addr","").rsplit(":",1)[-1] == port_text:
                raise ManagerError(f"Port already configured by {other}. Use 2 to manage or 7 to replace the token.")
        if not manager.root:
            check_resources({"listener":{"bind_addr":listen},"ports":{"mapping":ports(ports_value)}})
    manual_settings = None
    if transport in ("xtcpmux", "xtcpmux-hybrid") and xtcpmux_mode == "2":
        manual_settings = collect_xtcpmux_manual(role)
    secret_path, generated = enter_secret(manager, role, name, kind)
    argv += ["--secret-file", str(secret_path)]
    config = build_config(parser().parse_args(argv))
    if manual_settings is not None:
        apply_xtcpmux_manual(config, manual_settings)
    elif transport in ("xtcpmux", "xtcpmux-hybrid") and xtcpmux_mode == "3":
        limit = tune_mux(config, "social", MUX_PROFILES["social"][0], adaptive=False)
        print(f"Social Browsing preset applied with Fast-compatible capacity | XTCP Max={limit} streams.")
        print("Apply the same profile on both peers. This preset avoids the former 512-stream ceiling.")
    add_health(manager, config)
    manager.create(name, config, start=True)
    print(f"\nTunnel created: {name}")
    if generated:
        print(f"Saved in {secret_path}")
        show_token(read_secret(secret_path, kind), "IRAN SERVER " + kind.upper())
    else:
        print("Client credentials saved.")
    print(peer_state(manager,name,manager.service("is-active",name)))


def _update_core(manager: Manager) -> None:
    machine = platform.machine().lower()
    if machine in ("x86_64", "amd64"):
        asset = "backhaul-linux-amd64"
    elif machine in ("aarch64", "arm64"):
        asset = "backhaul-linux-arm64"
    else:
        raise ManagerError(f"Unsupported server architecture: {machine}")
    base = "https://github.com/V2grop/backhaul-oneclick/releases/download/v0.2.0-preview"
    with tempfile.TemporaryDirectory(prefix="backhaul-update-") as folder:
        folder_path = Path(folder)
        binary = folder_path / asset
        manifest = folder_path / "SHA256SUMS-linux.txt"
        for url, destination in ((f"{base}/{asset}", binary),
                                 (f"{base}/SHA256SUMS-linux.txt", manifest)):
            with urllib.request.urlopen(url, timeout=45) as response:
                data = response.read(100 * 1024 * 1024)
            destination.write_bytes(data)
        expected = None
        for line in manifest.read_text(encoding="utf-8").splitlines():
            fields = line.split()
            if len(fields) == 2 and fields[1].lstrip("*") == asset:
                expected = fields[0]
                break
        if not expected:
            raise ManagerError("The release checksum manifest does not contain this architecture.")
        version = manager.install(binary, expected)
        print(f"Backhaul core updated successfully: {version}")
        print("Existing owned tunnels were validated and active services were restored.")


def _diagnostics(manager: Manager) -> None:
    try:
        version = manager.verify_core(manager.binary)
        print(f"Backhaul core: {version}")
    except (ManagerError, OSError):
        print("Backhaul core could not be verified.", file=sys.stderr)
    _show_tunnel_status(manager)
    client = False
    for entry in manager.status():
        name = entry["id"]
        cfg = read_config(manager.config_path(name))
        client |= "dialer" in cfg
        print(name, cfg["transport"]["type"])
        if "listener" in cfg:
            print("  Tunnel port:",cfg["listener"]["bind_addr"].rsplit(":",1)[-1])
            print("  Forwarding:", ", ".join(cfg.get("ports",{}).get("mapping",[])))
        elif "dialer" in cfg:
            print("  Remote port:",cfg["dialer"]["remote_addr"].rsplit(":",1)[-1])
    if client and not manager.root:
        local = prompt("Check local target TCP port on 127.0.0.1 (Enter to skip)")
        if local:
            if not local.isdigit() or not 1 <= int(local) <= 65535:
                raise ManagerError("Enter a valid target port.")
            import socket
            try:
                with socket.create_connection(("127.0.0.1", int(local)), timeout=2):
                    print(f"Local target {local} accepts TCP.")
            except OSError:
                print(f"Local target 127.0.0.1:{local} unreachable. Check the application or port mapping.")
    print("An authenticated session does not verify the application behind the forwarded port.")


def yes(label):
    return prompt(label + " [y/yes or Enter to cancel]", "n").strip().lower() in ("y", "yes")


def private_files(manager, name=None):
    folder = manager.path("/etc/bhmp/secrets")
    if not folder.is_dir():
        return []
    result = []
    for path in sorted(folder.iterdir()):
        stem, ext = path.stem, path.suffix
        if not ID_RE.fullmatch(stem) or ext not in (".token", ".psk"):
            continue
        if name is not None and stem != name:
            continue
        if path.is_symlink() or not path.is_file():
            continue
        if path.stat().st_uid != os.geteuid() or path.stat().st_nlink != 1:
            continue
        try:
            value = read_secret(path, ext[1:])
        except (ManagerError, OSError):
            continue
        if name is not None:
            cfg = manager.config_path(name)
            if not cfg.exists() or read_config(cfg)["security"].get(ext[1:]) != value:
                continue
        result.append(path)
    return result


def delete_locked(manager, state, name):
    manager.owned(name, state, missing_ok=True)
    unit = manager.service_path(name)
    config = manager.config_path(name)
    keys = private_files(manager, name)
    if unit.exists():
        manager.service("stop", name)
        manager.service("disable", name)
    elif not manager.root and not manager.openrc() and manager.service("is-active", name):
        raise ManagerError("Active service has no managed unit. Restore it before deletion.")
    for path in keys + [config, unit]:
        path.unlink(missing_ok=True)
    del state["tunnels"][name]
    manager.save_state(state)
    manager.service("daemon-reload")


def remove_one(manager, name):
    with manager.lock():
        state = manager.state()
        manager.owned(name, state)
        print(f"Delete BHMP tunnel {name} on this host only:")
        for path in [manager.service_path(name), manager.config_path(name)] + private_files(manager, name):
            print("  ", path)
        if not yes("Stop and delete this tunnel?"):
            print("Cancelled.")
            return
        delete_locked(manager, state, name)
        print(f"Deleted {name}.")


def _remove_core(manager):
    lock = manager.path("/var/lib/bhmp/lock")
    with manager.lock():
        state = manager.state()
        registry = state["manager_files"]
        if set(registry) != set(manager.manager_payloads()):
            raise ManagerError("Unrecognized registry. Nothing removed.")
        files = []
        for logical, expected in [("/usr/local/bin/bhmp-core", state.get("core_sha256")), *registry.items()]:
            path = manager.path(logical)
            if path.exists():
                safe_file(path)
                if digest(path) != expected:
                    raise ManagerError(f"Modified file preserved: {logical}. Removal cancelled.")
                files.append(path)
        names = sorted(state["tunnels"])
        print("\nUNINSTALL BHMP on THIS HOST. No other Backhaul installations are selected.")
        for name in names:
            manager.owned(name, state)
            print(f"  {name}: {manager.service_path(name)} + {manager.config_path(name)}")
        keys = private_files(manager)
        installer = manager.root / "root/bhmp-easy.sh" if manager.root else Path("/root/bhmp-easy.sh")
        if not installer.parent.is_symlink() and not installer.is_symlink() and installer.is_file() and digest(installer) == "984d0479a223b4e4d574bd8af3adfb7996df3b63b41527417a2cf8e7d9612403":
            files.append(installer)
        for path in keys + files + [manager.state_path, lock]:
            print("  ", path)
        print(f"{len(names)} tunnels, {len(keys)} private files including unused tokens. No undo.")
        if not yes("Stop all BHMP services and permanently remove the listed files?"):
            print("Cancelled.")
            return
        for name in names:
            delete_locked(manager, state, name)
        for path in keys + files + [manager.state_path, lock]:
            path.unlink(missing_ok=True)
    for logical in ("/etc/bhmp/secrets", "/etc/bhmp", "/var/lib/bhmp"):
        folder = manager.path(logical)
        if folder.exists():
            try:
                folder.rmdir()
            except OSError:
                print(f"Kept directory with remaining files: {logical}")
    print("BHMP removed from this host. Other installations and system logs were preserved.")


# Profiles are opt-in, per-tunnel. Never change host-wide networking settings.
MUX_PROFILES = {
    "game": (32, 128, 4096, 2 << 20, 128 << 10, "latency", "low_memory"),
    "fast": (64, 512, 32768, 4 << 20, 512 << 10, "fast", "balanced"),
    # Social traffic uses the proven Fast capacity: the former 8x64 pool capped at 512 streams
    # and was below the observed production load. Keep the same tested transport limits as Fast.
    "social": (64, 512, 32768, 4 << 20, 512 << 10, "fast", "balanced"),
}
MUX_KEYS = {"transport": ("connection_pool", "adaptive_pool", "nodelay", "keepalive_period",
                          "heartbeat_interval", "heartbeat_timeout"),
            "mux": ("mux_concurrency", "mux_framesize", "mux_recievebuffer", "mux_streambuffer", "stream_open_timeout"),
            "tuning": ("auto_tuning","workers","tuning_profile","buffer_profile","max_connections")}


def mux_snapshot(cfg):
    return {section: {k: cfg[section][k] for k in keys if k in cfg.get(section, {})}
            for section, keys in MUX_KEYS.items()}


def restore_mux(cfg, saved):
    for section, keys in MUX_KEYS.items():
        table = cfg.setdefault(section, {})
        for key in keys:
            if key in saved[section]:
                table[key] = saved[section][key]
            else:
                table.pop(key, None)


def tune_mux(cfg, profile, pool, adaptive=False):
    if not cfg["transport"]["type"].endswith("mux") or "mux" not in cfg:
        raise ManagerError("This setting requires a MUX tunnel.")
    if profile not in MUX_PROFILES or not 1 <= pool <= 128:
        raise ManagerError("Choose Game, Fast or Social and 1-128 sessions.")
    _, per, frame, rx, stream, tuning, buffers = MUX_PROFILES[profile]
    maximum = min(pool * per, 32768)
    # Only the client creates carrier sessions. The server accepts them.
    if "dialer" in cfg:
        cfg["transport"].update(connection_pool=pool, adaptive_pool=adaptive)
    else:
        cfg["transport"].pop("connection_pool", None)
        cfg["transport"]["adaptive_pool"] = False
    cfg["transport"].update(nodelay=True, keepalive_period=20,
                            heartbeat_interval=5, heartbeat_timeout=30)
    cfg["mux"].update(mux_concurrency=per, mux_framesize=frame, mux_recievebuffer=rx,
                      mux_streambuffer=stream, stream_open_timeout=5)
    cfg.setdefault("tuning", {}).update(auto_tuning=False, workers=2, tuning_profile=tuning,
                                        buffer_profile=buffers, max_connections=maximum)
    return maximum


def mux_summary(cfg):
    transport = cfg["transport"]
    tuning = cfg.get("tuning", {})
    mux = cfg.get("mux", {})
    pool = transport.get("connection_pool", 4 if "dialer" in cfg else None)
    per = mux.get("mux_concurrency", 64)
    mode = "adaptive" if transport.get("adaptive_pool", False) else "fixed"
    label = {"latency":"Game", "fast":"Fast"}.get(tuning.get("tuning_profile"), "Custom")
    if mux.get("mux_framesize") == MUX_PROFILES["social"][2] and tuning.get("tuning_profile") == "latency":
        label = "Social Browsing"
    limit = tuning.get("max_connections",4096)
    return (f"{label} | {mode} | pool={pool or 'peer'} | streams/session={per} | "
            f"local cap={limit} | frame={mux.get('mux_framesize',32768)} B")


def mux_menu(manager):
    name = _select_tunnel(manager)
    if not name:
        return
    initial = manager.state()
    record = manager.owned(name, initial)
    path = manager.config_path(name)
    cfg = read_config(path)
    if not cfg["transport"]["type"].endswith("mux") or "mux" not in cfg:
        raise ManagerError("Choose a TCPMUX, XTCPMUX, WSMUX, WSSMUX or XWSMUX tunnel.")
    print("Current:", mux_summary(cfg))
    print("1) Game | low-latency game preset")
    print("2) Fast | throughput-oriented preset")
    print("3) Social Browsing | Fast-compatible | 32 KiB frames | 512 streams/session | 64 client sessions")
    print("4) Restore previous MUX settings")
    print("0) Back")
    choice = prompt("Mode", "0")
    if choice == "0":
        return
    saved = mux_snapshot(cfg)
    if choice == "4":
        if not record.get("previous_mux"):
            raise ManagerError("No previous MUX settings stored.")
        restore_mux(cfg,record["previous_mux"])
    elif choice in ("1", "2", "3"):
        profile = {"1": "game", "2": "fast", "3": "social"}[choice]
        default = MUX_PROFILES[profile][0]
        if "dialer" in cfg:
            print("Pool is configured on the client only. Prefix with A for adaptive, e.g. A16.")
            print("Adaptive starts at 1; shrinking can close active streams on this core.")
            value = prompt("Client sessions 1-128", str(default)).lower()
            adaptive = value.startswith("a")
            number = value[1:] if adaptive else value
            if not number.isdigit() or len(number) > 3:
                raise ManagerError("Use e.g. 32 or A32.")
            sessions = int(number)
        else:
            print("Server side: client creates sessions; no connection-pool prompt is needed.")
            sessions, adaptive = default, False
        if profile == "social":
            print("MTU does not apply to XTCPMUX; MTU is a TUN-interface setting.")
        limit = tune_mux(cfg, profile, sessions, adaptive)
        print(f"XTCP Max: {limit} simultaneous streams (configured ceiling, not a throughput guarantee).")
        print("Apply the same profile on both peers; connection pool is set only on the client.")
    else:
        raise ManagerError("Invalid mode.")
    if saved == mux_snapshot(cfg):
        print("Already configured. No restart.")
        return
    print("Proposed:", mux_summary(cfg))
    if not yes("Apply to " + name + "? Active connections on this tunnel will disconnect"):
        return
    with manager.lock():
        state = manager.state()
        current = manager.owned(name, state)
        if current != record:
            raise ManagerError("Config changed. Reopen MUX settings.")
        old_state = copy.deepcopy(state)
        old = path.read_bytes()
        add_health(manager, cfg)
        content = config_bytes(cfg)
        with tempfile.TemporaryDirectory(dir=path.parent) as tmp:
            candidate = Path(tmp) / "mux.toml"
            atomic_bytes(candidate,content,0o600)
            manager.validate_config(candidate)
        active = manager.service("is-active", name)
        if active:
            manager.service("stop", name)
        try:
            atomic_bytes(path,content,0o600)
            current["config_sha256"] = digest(path)
            current["previous_mux"] = saved
            if active:
                manager.start_service(name)
            manager.save_state(state)
        except BaseException:
            if active:
                with contextlib.suppress(Exception):
                    manager.service("stop", name)
            atomic_bytes(path,old,0o600)
            manager.save_state(old_state)
            if active:
                manager.start_service(name)
            raise
    print("MUX saved.",peer_state(manager,name,active))


def resource_sample(manager, name):
    if manager.openrc():
        pid = int(manager.path(f"/run/bhmp-{name}.pid").read_text())
    else:
        unit = manager.service_path(name).name
        pid = int(manager.command(["systemctl","show","-p","MainPID","--value",unit]).stdout)
    if pid <= 0:
        raise ValueError("No running PID")
    proc = Path("/proc") / str(pid)
    if not (proc / "exe").samefile(manager.binary):
        raise ValueError("Unexpected process")
    def ticks():
        fields = (proc/"stat").read_text().rsplit(")",1)[1].split()
        return int(fields[11])+int(fields[12])
    a = ticks()
    start = time.monotonic()
    time.sleep(0.6)
    cpu = 100 * (ticks()-a) / os.sysconf("SC_CLK_TCK") / (time.monotonic()-start)
    rss = int((proc/"statm").read_text().split()[1])*os.sysconf("SC_PAGE_SIZE")/(1<<20)
    fds = sum(1 for _ in (proc/"fd").iterdir())
    limit = next(line.split()[3] for line in (proc/"limits").read_text().splitlines() if line.startswith("Max open files"))
    print(f"Core CPU={cpu:.0f}% (100% per core) | RSS={rss:.0f} MiB | FD={fds}/{limit}")
    if cpu >= 180:
        print("High CPU on 2 cores. More sessions may increase contention.")
    if limit.isdigit() and int(limit) < 33000:
        print("File limit is tight for 30k connections.")


def mux_monitor(manager):
    name = _select_tunnel(manager)
    if not name:
        return
    cfg = read_config(manager.config_path(name))
    if "mux" not in cfg:
        raise ManagerError("Select a MUX tunnel.")
    print(mux_summary(cfg))
    if manager.root or not manager.service("is-active",name):
        return
    try:
        resource_sample(manager,name)
    except (OSError, ValueError, ManagerError, IndexError, StopIteration):
        print("Process statistics unavailable.")
    try:
        mem = Path("/proc/meminfo").read_text().split("MemAvailable:")[1].split()[0]
        print(f"Host RAM available: {int(mem)//1024} MiB")
        if int(mem)<1024*1024:
            print("Low available RAM. Avoid increasing concurrency.")
        if "dialer" in cfg:
            lo,hi = map(int,Path("/proc/sys/net/ipv4/ip_local_port_range").read_text().split())
            print(f"Local ephemeral port range: {lo}-{hi} ({hi-lo+1} before exclusions).")
            if hi-lo+1 < 30000:
                print("A single local backend IP:port may exhaust source ports before 30k.")
    except (OSError,ValueError,IndexError):
        print("Host statistics unavailable.")
    try:
        report = manager.health(name)
        n, used = int(report["sessions"]), int(report["streams"])
        per = cfg["mux"].get("mux_concurrency",64)
        cap = min(n*per,cfg.get("tuning",{}).get("max_connections",4096))
        print(f"Sessions={n} | streams={used} | estimated live ceiling={cap} | rejected={int(report['rejected'])}")
        if cap and used >= cap*0.85:
            print("Above 85% of estimated stream capacity. Check CPU, RAM and peer limits.")
    except (OSError,ManagerError,ValueError,KeyError,TypeError):
        print("Session counters unavailable. Apply a profile to enable loopback health.")


# Only classified event descriptions reach the terminal. The source journal can
# contain secrets or terminal escapes; never echo raw messages or command output.
EVENTS = [
    (r"oom-kill|out of memory|oom killer|killed by the oom", "OOM", "Memory exhaustion reported. Check RAM and cgroup limits."),
    (r"too many open files", "FD", "File descriptor limit reached. Check menu 12."),
    (r"cannot assign requested address", "ADDRESS", "Source address unavailable or local port range exhausted."),
    (r"address already in use", "BUSY", "Port already in use. Check other listeners."),
    (r"forwarding listener could not start", "FORWARD", "Forwarded port failed to bind. Check port and address."),
    (r"carrier listener could not start", "LISTENER", "Tunnel listener failed. Check bind address and port."),
    (r"loopback health listener could not start", "HEALTH", "Local health port could not bind."),
    (r"configuration invalid", "CONFIG", "Core rejected the configuration."),
    (r"permission denied|status=203/exec", "ACCESS", "Check executable and file permissions."),
    (r"no such host|name resolution", "DNS", "Host name resolution failed."),
    (r"no route to host|network is unreachable", "ROUTE", "Host or network unreachable."),
    (r"connection refused", "REFUSED", "TCP connection refused. Check the destination listener."),
    (r"timed out|deadline exceeded|i/o timeout", "TIMEOUT", "Timeout reported. Check peer, network and load."),
    (r"connection reset|broken pipe", "RESET", "Connection closed unexpectedly. Check both ends."),
    (r"certificate|tls handshake", "TLS", "TLS error. Check host name, certificate and time."),
    (r"authentication failed|invalid token", "AUTH", "Authentication failed. Verify both ends."),
    (r"start request repeated too quickly", "LIMIT", "Restart rate limit reached. Inspect earlier failures."),
    (r"status=9/kill|signal=kill", "SIGKILL", "Killed externally. This alone does not establish OOM."),
    (r"main process exited|failed with result|failed to start", "EXIT", "Service exited or failed."),
    (r"scheduled restart", "RETRY", "Service manager scheduled a restart."),
    (r"stopped |stopping |deactivated successfully", "STOP", "Service stopped; may be intentional."),
    (r"started |ready; local configuration only", "START", "Process started; not proof of a connection."),
]


def classify_event(message):
    for pattern, code, explanation in EVENTS:
        if re.search(pattern, message[:2048], re.I):
            return code, explanation
    return None


def journal_snapshot(manager, name):
    if manager.openrc() or manager.root:
        print("No systemd journal for this service. Live counters only.")
        return
    unit = manager.service_path(name).name
    try:
        props = manager.command(["systemctl", "show", unit, "-p", "Result", "-p", "NRestarts",
                                 "-p", "ExecMainStatus", "-p", "SubState"], timeout=3)
        for line in props.stdout.splitlines():
            if re.fullmatch(r"(Result|NRestarts|ExecMainStatus|SubState)=[a-zA-Z0-9_-]{1,40}", line):
                print(line)
    except (OSError, ManagerError, subprocess.SubprocessError):
        print("Service metadata unavailable.")
    try:
        output = manager.command(["journalctl","--no-pager","--quiet","-u",unit,
                                  "--since","24 hours ago","-n","80","-o","json",
                                  "--output-fields=MESSAGE,__REALTIME_TIMESTAMP"],timeout=4)
    except (OSError, ManagerError, subprocess.SubprocessError):
        print("Journal unavailable or timed out. No logging settings changed.")
        return
    events = []
    for row in output.stdout.splitlines()[-80:]:
        try:
            data = json.loads(row)
            stamp = time.strftime("%m-%d %H:%M:%S",time.localtime(int(data["__REALTIME_TIMESTAMP"])/1e6))
            message = data["MESSAGE"]
            event = classify_event(message) if isinstance(message,str) else None
            if event:
                events.append((stamp,*event))
        except (KeyError, TypeError, ValueError, OverflowError, OSError):
            continue
    print("Recent service events | host local time | last 24h, up to 80 records")
    for stamp,code,explanation in events[-12:]:
        print(f"  {stamp}  {code:<9} {explanation}")
    specific = [e for e in events if e[1] not in ("EXIT","RETRY","STOP","START","LIMIT")]
    if specific:
        print("Last specific event (historical, not necessarily current):", *specific[-1])
    else:
        print("No specific failure recorded. An exact past cause is unknown.")


def incident_menu(manager):
    name = _select_tunnel(manager)
    if not name:
        return
    cfg = read_config(manager.config_path(name))
    print(f"\n{name} | {cfg['transport']['type']} | read-only")
    journal_snapshot(manager,name)
    if not manager.service("is-active", name):
        print("NOW: service stopped. Check service events above.")
        return
    if manager.root or cfg["transport"]["type"] == "tun" or not cfg.get("tun",{}).get("health_port"):
        print("No MUX session counters available for this tunnel.")
        return
    try:
        first = manager.health(name)
        time.sleep(1)
        second = manager.health(name)
        if any(s.get("channel") != "ir_spoof" for s in (first,second)):
            raise ValueError()
        sessions = int(second["sessions"])
        streams = int(second["streams"])
        rejected = int(second["rejected"])
        delta = rejected-int(first["rejected"])
        print(f"NOW: sessions={sessions} streams={streams} rejected_total={rejected} change={delta:+d}")
        if not second.get("ready"):
            print("Core not ready.")
        elif sessions:
            print("Peer authenticated. If traffic fails, check the forwarded service on the client (5).")
            if "mux" in cfg:
                maximum = min(sessions*cfg["mux"]["mux_concurrency"],cfg["tuning"].get("max_connections",4096))
                if streams >= 0.85*maximum:
                    print("Possible stream saturation. Check menu 12 on both hosts.")
        else:
            print("No authenticated session. Check the peer service, address, port and reachability.")
        if delta > 0:
            print("New rejections: possible handshake mismatch or capacity limit. Compare transport, token and load.")
        elif delta < 0:
            print("Counters reset during this check. Inspect restart history.")
        if int(first["sessions"]) > sessions:
            print("Session count decreased. Check peer logs and adaptive pool settings.")
    except (OSError,ManagerError,KeyError,ValueError,TypeError):
        print("Local health endpoint unavailable. Peer status unknown.")


def wizard(manager: Manager) -> None:
    print(f"BHMP EASY 4 - ISOLATED BACKHAUL MANAGER - {CHANNEL}")
    print("Independent multi-protocol core")
    while True:
        print("\n1) Configure a new tunnel")
        print("2) Tunnel management")
        print("3) Check all tunnel statuses")
        print("4) Update Backhaul Core")
        print("5) Diagnostics")
        print("6) Uninstall BHMP and all its tunnels on this host")
        print("7) Generate replacement server token")
        print("8) Quick XTCPMUX client: connect or update token")
        print("9) Delete one tunnel")
        print("10) Show existing Iran server token")
        print("11) MUX settings: Game / Fast / pool size / restore")
        print("12) MUX monitor: CPU / RAM / sessions / limits")
        print("13) Connection logs and disconnect diagnostics")
        print("0) Exit")
        choice = prompt("Select [0-13]", "0")
        try:
            if choice == "0":
                return
            if choice == "1":
                _configure_tunnel(manager)
            elif choice == "2":
                _manage_tunnels(manager)
            elif choice == "3":
                _show_tunnel_status(manager)
            elif choice == "4":
                _update_core(manager)
            elif choice == "5":
                _diagnostics(manager)
            elif choice == "8":
                quick_client(manager)
            elif choice == "11":
                mux_menu(manager)
            elif choice == "13":
                incident_menu(manager)
            elif choice == "12":
                mux_monitor(manager)
            elif choice == "10":
                show_existing(manager)
            elif choice == "9":
                name = _select_tunnel(manager)
                if name:
                    remove_one(manager, name)
            elif choice == "7":
                rotate_token(manager)
            elif choice == "6":
                _remove_core(manager)
                if not manager.binary.exists():
                    return
            else:
                print("Invalid selection.")
        except ManagerError as error:
            print(str(error), file=sys.stderr)
        except (OSError, ValueError, subprocess.SubprocessError):
            print("Operation failed. Check the settings and service logs.", file=sys.stderr)


def parser() -> argparse.ArgumentParser:
    result = argparse.ArgumentParser(description=f"Offline independent Linux Backhaul manager - {CHANNEL}")
    result.add_argument("--root", type=Path, help="Simulation directory; never modifies host services")
    result.add_argument("--test-core-command", help=argparse.SUPPRESS)
    sub = result.add_subparsers(dest="command")
    install = sub.add_parser("install", help="Install a local independently rebuilt ELF with trusted checksum")
    install.add_argument("--binary", type=Path, required=True)
    check = install.add_mutually_exclusive_group(required=True)
    check.add_argument("--sha256")
    check.add_argument("--manifest", type=Path)
    install.add_argument("--manifest-entry")
    install.add_argument("--replace-existing", action="store_true")
    install.add_argument("--previous-sha256")
    create = sub.add_parser("create")
    create.add_argument("id", type=tunnel_id)
    create.add_argument("--config")
    create.add_argument("--mode", choices=("server", "client"))
    create.add_argument("--transport", choices=TRANSPORTS, default="tcpmux")
    create.add_argument("--listen", default="0.0.0.0:8443")
    create.add_argument("--peer")
    create.add_argument("--edge")
    create.add_argument("--pool", type=int, default=8)
    create.add_argument("--secret-file")
    create.add_argument("--ports", default="")
    create.add_argument("--accept-udp", action="store_true")
    create.add_argument("--proxy-protocol", action="store_true")
    create.add_argument("--source-bind", action="append")
    create.add_argument("--cert")
    create.add_argument("--key")
    create.add_argument("--ca")
    create.add_argument("--sni")
    create.add_argument("--encapsulation", choices=("tcp", "ipx"), default="tcp")
    create.add_argument("--tun-name", default="bhmp0")
    create.add_argument("--tun-local")
    create.add_argument("--tun-remote")
    create.add_argument("--tun-mtu", type=int)
    create.add_argument("--health-port", type=int, default=19080)
    create.add_argument("--ipx-profile", choices=IPX_PROFILES, default="udp")
    create.add_argument("--local-ip")
    create.add_argument("--peer-ip")
    create.add_argument("--interface")
    create.add_argument("--spoof-source")
    create.add_argument("--expected-peer-source")
    create.add_argument("--replace", action="store_true")
    create.add_argument("--start", action="store_true")
    for operation in ("start", "stop", "restart", "delete", "health"):
        action = sub.add_parser(operation)
        action.add_argument("id", type=tunnel_id)
        if operation == "delete":
            action.add_argument("--yes", required=True, action="store_true")
    status = sub.add_parser("status")
    status.add_argument("id", nargs="?", type=tunnel_id)
    secret = sub.add_parser("secret")
    secret.add_argument("id", type=tunnel_id)
    secret.add_argument("--kind", choices=("token", "psk"), default="token")
    check = sub.add_parser("check")
    check.add_argument("config", type=Path)
    check.add_argument("--binary", type=Path)
    source = sub.add_parser("change-source", help="Assigned local bind and explicit raw IPX spoof are separate settings")
    source.add_argument("id", type=tunnel_id)
    source.add_argument("--local-ip", action="append")
    source.add_argument("--spoof-source")
    source.add_argument("--expected-peer-source")
    source.add_argument("--clear-bind", action="store_true")
    source.add_argument("--clear-spoof", action="store_true")
    sub.add_parser("menu")
    return result


def main(argv: list[str] | None = None) -> int:
    args = parser().parse_args(argv)
    try:
        manager = Manager(args.root, shlex.split(args.test_core_command) if args.test_core_command else None)
        if args.command == "install":
            manager.install(args.binary, expected_digest(args.binary, args.sha256, args.manifest, args.manifest_entry),
                            args.replace_existing, args.previous_sha256)
            print(f"Verified offline core and manager installed - {CHANNEL}")
        elif args.command == "create":
            manager.create(args.id, build_config(args), args.replace, args.start)
            print(f"Tunnel {args.id} validated and created - {CHANNEL}")
        elif args.command in ("start", "stop", "restart", "delete"):
            manager.action(args.command, args.id)
            print(f"Tunnel {args.id}: {args.command} completed.")
        elif args.command == "status":
            print(json.dumps(manager.status(args.id), indent=2))
        elif args.command == "secret":
            manager.generate_secret(args.id, args.kind)
            print(f"Generated /etc/bhmp/secrets/{args.id}.{args.kind}; transfer privately to the peer. Contents are not displayed.")
        elif args.command == "health":
            print(json.dumps(manager.health(args.id), indent=2))
        elif args.command == "check":
            manager.validate_config(args.config, args.binary)
            print("Configuration check passed.")
        elif args.command == "change-source":
            manager.change_source(args.id, args.local_ip, args.spoof_source, args.expected_peer_source, args.clear_bind, args.clear_spoof)
            print("Source configuration validated and updated; previously active service restarted.")
        else:
            wizard(manager)
        return 0
    except KeyboardInterrupt:
        print("Cancelled.", file=sys.stderr)
        return 130
    except ManagerError as error:
        print(f"Error: {error}", file=sys.stderr)
        return 1
    except (OSError, ValueError, subprocess.SubprocessError):
        # Arbitrary exceptions can include host paths, endpoints, config contents or secrets.
        print("Operation failed; inspect local service logs. No host path or configuration contents are printed.", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
