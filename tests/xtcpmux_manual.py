"""Unit tests for the interactive, manual XTCPMUX setup. No host services are touched."""
import importlib.util
from pathlib import Path
from unittest.mock import patch

source = Path(__file__).resolve().parents[1] / "bhmp-easy.py"
spec = importlib.util.spec_from_file_location("bhmp_easy", source)
bhmp = importlib.util.module_from_spec(spec)
spec.loader.exec_module(bhmp)


def base_config(role):
    cfg = {
        "transport": {"type": "xtcpmux", "adaptive_pool": True, "connection_pool": 8},
        "mux": {"mux_version": 2, "mux_concurrency": 8, "mux_framesize": 32768,
                "mux_recievebuffer": 4194304, "mux_streambuffer": 1048576,
                "stream_open_timeout": 5},
        "tuning": {"auto_tuning": False, "workers": 0, "tuning_profile": "balanced"},
        "security": {"token": "T" * 22},
    }
    if role == "client":
        cfg["dialer"] = {"remote_addr": "192.0.2.1:8880"}
    else:
        cfg["listener"] = {"bind_addr": "0.0.0.0:8880"}
    return cfg


# Client: pool * concurrency defines the maximum selectable stream ceiling.
client = base_config("client")
with patch.object(bhmp, "prompt", side_effect=["16", "128", "2048", "16384", "8", "2", "4"]):
    settings = bhmp.collect_xtcpmux_manual("client")
bhmp.apply_xtcpmux_manual(client, settings)
assert client["transport"]["connection_pool"] == 16
assert client["transport"]["adaptive_pool"] is False
assert client["mux"]["mux_concurrency"] == 128
assert client["mux"]["mux_framesize"] == 16384
assert client["mux"]["mux_recievebuffer"] == 8 * 1024 * 1024
assert client["mux"]["mux_streambuffer"] == 2 * 1024 * 1024
assert client["tuning"]["max_connections"] == 2048
assert client["tuning"]["workers"] == 4
assert client["tuning"]["auto_tuning"] is False
assert client["security"]["token"] == "T" * 22
bhmp.config_bytes(client)

# Server: no client pool is written; the server-side cap is still configurable.
server = base_config("server")
with patch.object(bhmp, "prompt", side_effect=["128", "8192", "8192", "4", "1", "2"]):
    settings = bhmp.collect_xtcpmux_manual("server")
bhmp.apply_xtcpmux_manual(server, settings)
assert "connection_pool" not in server["transport"]
assert server["tuning"]["max_connections"] == 8192
assert server["mux"]["mux_concurrency"] == 128
bhmp.config_bytes(server)

# Reject a max larger than the configured client pool capacity.
with patch.object(bhmp, "prompt", side_effect=["2", "16", "33"]):
    try:
        bhmp.collect_xtcpmux_manual("client")
    except bhmp.ManagerError:
        pass
    else:
        raise AssertionError("max streams above pool capacity was accepted")

# Reject unsupported frame sizes and keep credentials untouched.
with patch.object(bhmp, "prompt", side_effect=["8", "64", "512", "12345"]):
    try:
        bhmp.collect_xtcpmux_manual("client")
    except bhmp.ManagerError:
        pass
    else:
        raise AssertionError("unsupported frame size was accepted")

# Social-browsing preset: client pool is fixed; server does not get a client pool.
social_client = base_config("client")
social_limit = bhmp.tune_mux(social_client, "social", 8, adaptive=False)
assert social_limit == 512
assert social_client["transport"]["connection_pool"] == 8
assert social_client["transport"]["adaptive_pool"] is False
assert social_client["transport"]["nodelay"] is True
assert social_client["transport"]["keepalive_period"] == 20
assert social_client["transport"]["heartbeat_interval"] == 5
assert social_client["transport"]["heartbeat_timeout"] == 30
assert social_client["mux"]["mux_concurrency"] == 64
assert social_client["mux"]["mux_framesize"] == 16384
assert social_client["mux"]["mux_recievebuffer"] == 4 * 1024 * 1024
assert social_client["mux"]["mux_streambuffer"] == 1 * 1024 * 1024
assert social_client["mux"]["stream_open_timeout"] == 5
assert social_client["tuning"]["max_connections"] == 512
assert social_client["tuning"]["tuning_profile"] == "latency"
assert "Social Browsing" in bhmp.mux_summary(social_client)
bhmp.config_bytes(social_client)

social_server = base_config("server")
social_limit = bhmp.tune_mux(social_server, "social", 8, adaptive=False)
assert social_limit == 512
assert "connection_pool" not in social_server["transport"]
assert social_server["transport"]["adaptive_pool"] is False
assert social_server["tuning"]["max_connections"] == 512
bhmp.config_bytes(social_server)

# Snapshot/restore must include stream_open_timeout.
saved_social = bhmp.mux_snapshot(social_client)
social_client["mux"]["stream_open_timeout"] = 12
bhmp.restore_mux(social_client, saved_social)
assert social_client["mux"]["stream_open_timeout"] == 5

print("PASS: manual XTCPMUX settings and Social Browsing preset on client/server")

