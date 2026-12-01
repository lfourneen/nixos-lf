"""VM-only profile refresh and rollback through the managed systemd service."""
import json
import runpy
from pathlib import Path
import subprocess
import sys
import time

import yaml
GUI = runpy.run_path('/etc/netsec_desktop.py')['GUI']

CONFIG = GUI / 'clash-verge.yaml'
STATE = Path('/run/proxy-mode')
UNIT = 'mihomo.service'


def core_pid():
    value = subprocess.check_output(['systemctl', 'show', '-p', 'MainPID', '--value', UNIT], text=True)
    return int(value)


def record(name='profile-refresh.json'):
    try:
        return json.loads((STATE / name).read_text())
    except (OSError, ValueError):
        return {}


def digest():
    return (STATE / 'config-digest').read_text().strip()


def wait(predicate, timeout=95):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            if predicate():
                return
        except (OSError, ValueError, KeyError, subprocess.SubprocessError):
            pass
        time.sleep(.25)
    raise AssertionError('refresh condition did not settle')


def ready():
    if record('state.json').get('mode') != 'proxy' or not record('health.json').get('ok'):
        return False
    pid = core_pid()
    members = Path('/sys/fs/cgroup/system.slice/mihomo.service/cgroup.procs').read_text().split()
    return pid > 0 and str(pid) in members


def restart_root(expected=True):
    process = subprocess.run(['systemctl', 'restart', UNIT], capture_output=True, text=True, timeout=50)
    if (process.returncode == 0) != expected:
        print('Refresh state at failed restart: ' + json.dumps(record()), flush=True)
        subprocess.run(['journalctl', '-u', UNIT, '--no-pager', '-n', '35'], check=False)
    assert (process.returncode == 0) == expected, process.stderr[-2000:]


def strict():
    original = CONFIG.read_bytes()
    try:
        CONFIG.write_bytes(original + b'\n# strict candidate\n')
        restart_root(expected=False)
        assert core_pid() == 0
        assert record()['result'] == 'refused' and record()['policy'] == 'strict'
        assert record()['reason'] == 'operator authorization required'
        wait(lambda: record('state.json').get('mode') == 'blocked', timeout=25)
        CONFIG.write_bytes(original)
        subprocess.run(['systemctl', 'reset-failed', UNIT], check=True)
        restart_root()
        wait(ready)
        print('Strict mode rejected changed input and restored the original authorized snapshot', flush=True)
    finally:
        CONFIG.write_bytes(original)


def auto():
    wait(lambda: record().get('result') == 'accepted')
    CONFIG.write_bytes(CONFIG.read_bytes() + b'\n# automatic refresh\n')
    restart_root()
    pid = core_pid()
    subprocess.run(['systemctl', 'start', UNIT], check=True)
    assert core_pid() == pid
    wait(lambda: record().get('result') == 'accepted')
    wait(ready)
    original, settled = CONFIG.read_bytes(), digest()
    assert record()['policy'] == 'auto'
    print('Auto mode accepted a valid refresh and repeated starts kept the running core', flush=True)
    for kind in ('invalid', 'audit'):
        candidate = yaml.safe_load(original)
        if kind == 'invalid':
            candidate['mixed-port'] = 7888
        else:
            candidate['hosts']['undeclared.fixture.example'] = '1.1.1.1'
        CONFIG.write_text(yaml.safe_dump(candidate, sort_keys=False))
        restart_root()
        assert record()['result'] == 'fallback' and digest() == settled
        assert record()['reason'] == ('configuration invalid' if kind == 'invalid' else 'blocked by audit')
        validator = Path('/run/clash-verge-rev/validator.log').stat().st_mtime_ns
        summary = record()
        restart_root()
        assert digest() == settled and record() == summary
        assert Path('/run/clash-verge-rev/validator.log').stat().st_mtime_ns == validator
        subprocess.run(['systemctl', 'restart', 'mihomo.service'], check=True)
        wait(ready)
        assert digest() == settled and record() == summary
        assert Path('/run/clash-verge-rev/validator.log').stat().st_mtime_ns == validator
        print('auto: ' + kind + ' candidate rejected; repeated restart reused pin', flush=True)
    for port in (18081, 18082):
        candidate = yaml.safe_load(original)
        candidate['proxies'][0]['port'] = port
        CONFIG.write_text(yaml.safe_dump(candidate, sort_keys=False))
        restart_root()
        transaction = record()
        assert transaction['result'] == 'verifying'
        rejected = digest()
        assert rejected != settled
        bad_pid = core_pid()
        assert bad_pid > 0
        wait(lambda: record().get('result') == 'rolled_back' and digest() == settled)
        rollback_elapsed = time.time() - transaction['at']
        assert 20 <= rollback_elapsed < 80, rollback_elapsed
        wait(ready, timeout=20)
        elapsed = time.time() - transaction['at']
        assert elapsed - rollback_elapsed < 21, elapsed
        assert core_pid() != bad_pid
        assert not (STATE / 'profile-refresh-restart.json').exists()
        assert record('profile-refresh-pin.json')['digest'] == rejected
        restart_root()
        wait(ready)
        subprocess.run(['systemctl', 'restart', 'mihomo.service'], check=True)
        wait(ready)
        assert digest() == settled and record()['result'] == 'rolled_back'
        print(f'Auto mode rolled back a failed node on port {port} and recovered in {elapsed:.1f}s', flush=True)
    CONFIG.write_bytes(original)
    subprocess.run(['proxy-control', 'off'], check=True)
    assert not (STATE / 'profile-refresh-pin.json').exists()
    assert not (STATE / 'profile-refresh-verifying.json').exists()
    assert not (STATE / 'effective-config.json').exists()
    subprocess.run(['proxy-control', 'on'], check=True)
    wait(ready)
    policy = subprocess.check_output(['proxy-policy'], text=True)
    assert 'profile_refresh' in policy and 'http://' not in policy and 'Fixture' not in policy
    print('auto: on/off cancelled pending work; public policy remained sanitized', flush=True)


if __name__ == '__main__':
    {'strict': strict, 'auto': auto}[sys.argv[1]]()
