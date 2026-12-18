"""Run from repository root on Linux. No host services are modified."""
from pathlib import Path
import tempfile, sys, shutil, copy, importlib.util, contextlib, io, os, json
from unittest.mock import patch
spec = importlib.util.spec_from_file_location('bhmp', 'bhmp-easy.py')
m = importlib.util.module_from_spec(spec)
spec.loader.exec_module(m)
with tempfile.TemporaryDirectory() as tmp, contextlib.redirect_stdout(io.StringIO()), patch.object(sys.stdin, 'isatty', return_value=True):
    root = Path(tmp)
    mgr = m.Manager(root, [sys.executable, '-c', 'print("ir_spoof")'])
    core = root / 'test'
    shutil.copyfile('/bin/true', core)
    mgr.install(core, m.digest(core))
    with patch.object(m, 'prompt', side_effect=['2', '3', '1', '127.0.0.1:860']):
        with patch.object(m, 'paste_token', return_value='a' * 22):
            m._configure_tunnel(mgr)
    n = 'server-860'
    p = mgr.config_path(n)
    original = m.read_config(p)

    def tune(*args):
        with patch.object(m, 'prompt', side_effect=['11', '1', *args, '0']):
            m.wizard(mgr)
        return m.read_config(p)
    for key in ['game', 'fast', 'social']:
        for i in range(1, 129):
            for auto in [True, False]:
                cfg = copy.deepcopy(original)
                mx = m.tune_mux(cfg, key, i, auto)
                assert mx == min(i * (128 if key == 'game' else 512), 32768)
                assert cfg['mux']['mux_streambuffer'] <= cfg['mux']['mux_recievebuffer']
                m.config_bytes(cfg)
    assert tune('2', '64', 'n') == original
    assert tune('2', '129') == original
    fast = tune('2', '64', 'yes')
    assert fast['tuning']['max_connections'] == 32768 and fast['security'] == original['security']
    assert fast['transport']['adaptive_pool'] == False and mgr.status()[0]['active']
    assert tune('4', 'y') == original
    social = tune('3', '64', 'yes')
    assert social['tuning']['max_connections'] == 32768
    assert social['mux'] == fast['mux'] and social['transport'] == fast['transport']
    assert tune('4', 'y') == original
    game = tune('1', 'A8', 'y')
    assert game['transport']['adaptive_pool'] and game['tuning']['max_connections'] == 1024
    assert mgr.state()['tunnels'][n]['previous_mux'] == m.mux_snapshot(original)
    assert original['security']['token'] not in mgr.state_path.read_text()
    with patch.object(mgr, 'start_service', side_effect=[m.ManagerError('mock startup failure'), None]):
        assert tune('2', '64', 'y') == game
    mgr.owned(n, mgr.state())
    mgr.action('start', n)
    mgr.action('stop', n)
    assert tune('1', '32', 'yes')['transport']['connection_pool'] == 32
    assert not mgr.status()[0]['active']
    assert tune('2', '64', 'yes') == fast
    assert not mgr.status()[0]['active']
    with patch.object(m, 'prompt', return_value='y'):
        m._remove_core(mgr)
print('PASS: 512 settings, active, stopped, cancel, restore, limits, invalid input, rollback, cleanup')

class S:
    binary = Path(sys.executable)

    def openrc(self):
        return False

    def service_path(self, n):
        return Path('bhmp-unit')

    def command(self, *a, **kw):
        return type('result', (), {'stdout': str(os.getpid())})
m.resource_sample(S(), 'test')
import runpy, json, io, contextlib, time
from pathlib import Path
from unittest.mock import patch
from types import SimpleNamespace
m = runpy.run_path('bhmp-easy.py')

class Fake:
    root = None

    def openrc(self):
        return False

    def service_path(self, name):
        return Path('/etc/systemd/system/bhmp-test.service')

    def command(self, cmd, timeout):
        assert timeout <= 4
        if cmd[0] == 'systemctl':
            return SimpleNamespace(stdout='NRestarts=4\nResult=oom-kill\nunknown=SENSITIVE')
        assert cmd[cmd.index('-n') + 1] == '80' and '--no-pager' in cmd and (cmd[cmd.index('-u') + 1] == 'bhmp-test.service')
        return SimpleNamespace(stdout='bad-json\n' + '\n'.join((json.dumps({'MESSAGE': e + ' token=SENSITIVE\x1b[2J', '__REALTIME_TIMESTAMP': str(time.time_ns() // 1000)}) for e in ['carrier listener could not start', 'address already in use', 'OOM-kill', 'connection refused', 'no such host', 'other sensitive message'])))
f = Fake()
out = io.StringIO()
with contextlib.redirect_stdout(out):
    m['journal_snapshot'](f, 'test')
msg = out.getvalue()
assert all((t in msg for t in ['NRestarts=4', 'LISTENER', 'BUSY', 'OOM', 'REFUSED', 'DNS']))
assert 'SENSITIVE' not in msg and '\x1b' not in msg
with patch.object(f, 'command', side_effect=FileNotFoundError()), contextlib.redirect_stdout(out):
    m['journal_snapshot'](f, 'test')
assert 'Journal unavailable' in out.getvalue()
print('PASS log filtering, bounded reads, missing journal')
