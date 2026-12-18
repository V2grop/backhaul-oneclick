#!/usr/bin/env python3
"""Restore the familiar Backhaul menu while keeping the independent core manager."""
import re
import sys
from pathlib import Path

target = Path(sys.argv[1])
source = target.read_text(encoding="utf-8")
start = source.find("def wizard(manager: Manager) -> None:")
end = source.find("\ndef parser() -> argparse.ArgumentParser:", start)
if start < 0 or end < 0:
    raise SystemExit("Could not locate the manager wizard to patch.")

replacement = r'''
def _show_tunnel_status(manager: Manager) -> list[dict]:
    tunnels = manager.status()
    print("\n=== Tunnel Status ===")
    if not tunnels:
        print("No Backhaul tunnels have been configured.")
        return tunnels
    for index, item in enumerate(tunnels, 1):
        state = "Running" if item["active"] else "Stopped"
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
                continue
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
                if prompt(f"Delete {name}? Type YES to confirm", "") == "YES":
                    manager.action("delete", name)
                    print("Tunnel deleted.")
            else:
                print("Invalid selection.")
        except (ManagerError, OSError, ValueError, subprocess.SubprocessError):
            print("Operation failed. Check the tunnel configuration and service logs.", file=sys.stderr)


def _configure_tunnel(manager: Manager) -> None:
    print("\n=== Configure a New Tunnel ===")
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
        peer = prompt("Server address [IP:Port or Domain:Port]")
        if ":" not in peer:
            raise ManagerError("Server address must include a port.")
        port_text = peer.rsplit(":", 1)[-1]
        if not port_text.isdigit() or not 1 <= int(port_text) <= 65535:
            raise ManagerError("Invalid server port.")
        argv += ["--peer", peer]
        bound = prompt("Assigned local source IP; empty uses routing default")
        if bound:
            argv += ["--source-bind", bound]
        if transport in ("ws", "wss", "wsmux", "wssmux", "xwsmux", "anytls"):
            edge = prompt("Optional Edge IP/Domain")
            if edge:
                argv += ["--edge", edge]

    # IDs are generated from the role and port; users never need to invent one.
    base_name = f"{role}-{int(port_text)}"
    existing = {item["id"] for item in manager.status()}
    name = base_name
    suffix = 2
    while name in existing:
        name = f"{base_name}-{suffix}"
        suffix += 1
    argv.insert(1, name)

    pool = prompt("Connection pool", "8")
    if not pool.isdigit() or not 1 <= int(pool) <= 128:
        raise ManagerError("Connection pool must be between 1 and 128.")
    argv += ["--pool", pool]

    if transport == "tun":
        encapsulation = prompt("TUN encapsulation [tcp/ipx]", "tcp")
        if encapsulation not in ("tcp", "ipx"):
            raise ManagerError("TUN encapsulation must be tcp or ipx.")
        argv += ["--encapsulation", encapsulation]
        kind = "psk" if encapsulation == "ipx" else "token"
    else:
        kind = "token"

    secret_path = prompt("Existing shared-secret file; leave blank to create one")
    if not secret_path:
        secret_path = str(manager.generate_secret(name, kind))
        print(f"Created {secret_path}. Transfer this file securely to the other endpoint.")
    argv += ["--secret-file", secret_path]

    if role == "server":
        ports_value = prompt("Forwarded ports (example: 443 or 2444=443; empty for TUN only)")
        if ports_value:
            argv += ["--ports", ports_value]
        elif transport != "tun":
            raise ManagerError("At least one forwarded port is required for server mode.")
        if transport in ("tcp", "tcpmux", "xtcpmux", "wsmux", "wssmux", "xwsmux"):
            if prompt("Enable Proxy Protocol? y/n", "n").lower() == "y":
                argv.append("--proxy-protocol")
        if transport == "tcp" and prompt("Forward UDP over TCP? y/n", "n").lower() == "y":
            argv.append("--accept-udp")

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
        argv += ["--tun-name", prompt("TUN device name", "backhaul0"),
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

    config = build_config(parser().parse_args(argv))
    start_now = prompt("Start and enable this tunnel now? y/n", "y").lower() == "y"
    manager.create(name, config, start=start_now)
    print(f"\nTunnel created: {name}")
    print("Use the same shared-secret file and matching connection settings on the other endpoint.")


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
    print("\nFor detailed service logs, use Tunnel management.")


def _remove_core(manager: Manager) -> None:
    if prompt("This removes all managed tunnels and the Backhaul core. Type REMOVE to confirm", "") != "REMOVE":
        print("Removal cancelled.")
        return
    state = manager.state()
    manager_files = []
    for logical, expected in state.get("manager_files", {}).items():
        target = manager.path(logical)
        if target.exists():
            safe_file(target)
            if digest(target) != expected:
                raise ManagerError(f"Refusing to remove a modified manager file: {logical}")
            manager_files.append(target)
    core_exists = manager.binary.exists()
    if core_exists:
        safe_file(manager.binary)
        if not state.get("core_sha256") or digest(manager.binary) != state["core_sha256"]:
            raise ManagerError("Refusing to remove an unrecognized or modified core binary.")
    lock_path = manager.path("/var/lib/backhaul-manager/lock")
    if lock_path.exists():
        safe_file(lock_path)
    if manager.state_path.exists():
        safe_file(manager.state_path)

    for name in list(state["tunnels"]):
        manager.action("delete", name)
    for target in manager_files:
        target.unlink()
    if core_exists:
        manager.binary.unlink()
    if manager.state_path.exists():
        manager.state_path.unlink()
    if lock_path.exists():
        lock_path.unlink()
    print("Backhaul core and manager-owned tunnels removed.")
    print("The retained source archive under /opt was left untouched.")


def wizard(manager: Manager) -> None:
    print(f"BACKHAUL MANAGER - {CHANNEL}")
    print("Independent multi-protocol core")
    while True:
        print("\n1) Configure a new tunnel")
        print("2) Tunnel management")
        print("3) Check all tunnel statuses")
        print("4) Update Backhaul Core")
        print("5) Diagnostics")
        print("6) Remove Backhaul Core")
        print("0) Exit")
        choice = prompt("Select [0-6]", "0")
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
            elif choice == "6":
                _remove_core(manager)
                if not manager.binary.exists():
                    return
            else:
                print("Invalid selection.")
        except (ManagerError, OSError, ValueError, subprocess.SubprocessError):
            print("Operation failed. Check the settings and service logs.", file=sys.stderr)
'''
source = source[:start] + replacement.strip("\n") + "\n\n" + source[end:]
target.write_text(source, encoding="utf-8")
