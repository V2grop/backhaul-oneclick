"""Integration test for the local BHMP core: local sockets only, no service changes."""
import asyncio
import json
import os
import runpy
import secrets
import socket
import sys
import tempfile
import time
from pathlib import Path

api = runpy.run_path(str(Path(__file__).resolve().parents[1] / "bhmp-easy.py"))
HOST = "127.0.0.1"


async def echo(reader, writer):
    try:
        while data := await reader.read(8192):
            writer.write(data)
            await writer.drain()
    finally:
        writer.close()


def ports():
    sockets = [socket.socket() for _ in range(5)]
    try:
        for sock in sockets:
            sock.bind((HOST, 0))
        return [sock.getsockname()[1] for sock in sockets]
    finally:
        for sock in sockets:
            sock.close()


async def health(port):
    reader, writer = await asyncio.open_connection(HOST, port)
    try:
        writer.write(b"GET /health HTTP/1.0\r\nHost: localhost\r\n\r\n")
        raw = await reader.read()
        return json.loads(raw.split(b"\r\n\r\n", 1)[1])
    finally:
        writer.close()


async def run(core, mode, folder):
    backend = await asyncio.start_server(echo, HOST, 0)
    destination = backend.sockets[0].getsockname()[1]
    backend2 = await asyncio.start_server(echo, HOST, 0)
    destination2 = backend2.sockets[0].getsockname()[1]
    tunnel, frontend, hs, hc, frontend2 = ports()
    total = 30000 if mode in ("fast", "social") and "--capacity" in sys.argv else 512
    secret = folder / "token"
    api["atomic_bytes"](secret, secrets.token_urlsafe(16).encode(), 0o600)
    pool = api["MUX_PROFILES"][mode][0]
    children, connections = [], []
    try:
        for role, monitor in [("server", hs), ("client", hc)]:
            args = ["create", "demo", "--mode", role, "--transport", "xtcpmux", "--secret-file", str(secret)]
            endpoint = f"{HOST}:{tunnel}"
            args += ["--listen", endpoint, "--ports", str(frontend)] if role == "server" else ["--peer", endpoint]
            cfg = api["build_config"](api["parser"]().parse_args(args))
            if role == "server":
                cfg["ports"]["mapping"] = [f"{HOST}:{frontend}={destination}", f"{HOST}:{frontend2}={destination2}"]
            cfg["tun"] = {"health_port":monitor}
            api["tune_mux"](cfg, mode, pool)
            path = folder / (role + ".toml")
            api["atomic_bytes"](path, api["config_bytes"](cfg), 0o600)
            check = await asyncio.create_subprocess_exec(core, "-c", str(path), "-check")
            if await check.wait():
                raise RuntimeError("core rejected profile")
            children.append(await asyncio.create_subprocess_exec(core, "-c", str(path)))
        for attempt in range(120):
            if any(p.returncode is not None for p in children):
                raise RuntimeError("core exited")
            try:
                if (await health(hs))["sessions"] == pool:
                    break
            except OSError:
                pass
            await asyncio.sleep(0.25)
        else:
            raise RuntimeError("pool did not reach requested size")

        async def exchange(pair):
            r,w = pair
            payload = os.urandom(1024)
            w.write(payload)
            await w.drain()
            if await r.readexactly(len(payload)) != payload:
                raise RuntimeError("echo mismatch")

        start = time.monotonic()
        for offset in range(0,total,64):
            if offset % 1024 == 0:
                mem = int(Path("/proc/meminfo").read_text().split("MemAvailable:")[1].split()[0])
                if mem < 1200*1024:
                    raise RuntimeError(f"Stopping at {offset} to preserve host memory")
                print(f"progress {offset} available {mem//1024} MiB", flush=True)
            group = await asyncio.gather(*(asyncio.open_connection(HOST, frontend if i%2 else frontend2) for i in range(min(64,total-offset))))
            connections.extend(group)
            await asyncio.gather(*(exchange(pair) for pair in group))
        if total > 512:
            await asyncio.sleep(8)
        for base in range(0,total,128):
            await asyncio.gather(*(exchange(pair) for pair in connections[base:base+128]))
        for proc in children:
            rss = Path(f"/proc/{proc.pid}/status").read_text().split("VmRSS:")[1].split()[0]
            print("core RSS MiB", int(rss)//1024)
        for port in (hs, hc):
            status = await health(port)
            print(mode, "sessions",status["sessions"],"streams",status["streams"],"elapsed",round(time.monotonic()-start,3))
            assert status["streams"] == len(connections) and status["sessions"] == pool
    finally:
        for r,w in connections:
            w.close()
        backend.close()
        backend2.close()
        for p in children:
            if p.returncode is None:
                p.terminate()
                try:
                    await asyncio.wait_for(p.wait(), 4)
                except asyncio.TimeoutError:
                    p.kill()
                    await p.wait()


async def main():
    with tempfile.TemporaryDirectory() as folder:
        for mode in (("fast", "social") if "--capacity" in sys.argv else ("game", "fast", "social")):
            await asyncio.wait_for(run(sys.argv[1], mode, Path(folder)), 180)


if __name__ == "__main__":
    asyncio.run(main())
