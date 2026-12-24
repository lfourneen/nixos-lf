"""VM-only checks of the managed service and its desktop controller."""
import http.client
import json
import os
import runpy
from pathlib import Path
import pwd
import socket
import subprocess
import sys
from urllib.parse import quote
DESKTOP = runpy.run_path('/etc/netsec_desktop.py')
GUI, HOME, RUNTIME, SOCKET, USER = (DESKTOP[key] for key in ('GUI', 'HOME', 'RUNTIME', 'SOCKET', 'USER'))

CONFIG = GUI / 'mihomo.yaml'
SENTINEL = Path('/run/proxy-mode/desktop-controller-sentinel')


def request(sock, method, path, body=None, headers=None, timeout=5):
    conn = http.client.HTTPConnection('localhost', timeout=timeout)
    conn.sock = socket.socket(socket.AF_UNIX)
    conn.sock.settimeout(timeout)
    conn.sock.connect(sock)
    conn.request(method, path, json.dumps(body) if body is not None else None,
                 headers={'Content-Type': 'application/json', **(headers or {})})
    res = conn.getresponse()
    result = res.status, res.read().decode()
    conn.close()
    return result


def prepare():
    import yaml
    GUI.mkdir(parents=True, exist_ok=True)
    profile = json.loads(Path('/run/netsec-real-profile.json').read_text())
    profile['external-controller-unix'] = str(SENTINEL)
    CONFIG.write_text(yaml.safe_dump(profile, allow_unicode=True, sort_keys=False))
    for path in [GUI, *GUI.parents]:
        os.chown(path, USER.pw_uid, USER.pw_gid)
        path.chmod(0o700)
        if path == HOME:
            break
    os.chown(CONFIG, USER.pw_uid, USER.pw_gid)
    CONFIG.chmod(0o600)
    subprocess.check_call(['systemctl', 'start', f'user-runtime-dir@{USER.pw_uid}.service'])
    RUNTIME.mkdir(parents=True, exist_ok=True)
    os.chown(RUNTIME, USER.pw_uid, USER.pw_gid)
    os.chmod(RUNTIME, 0o700)
    SENTINEL.write_text('root-owned sentinel\n')
    SENTINEL.chmod(0o600)


def start():
    subprocess.check_call(['systemctl', 'start', 'mihomo.service'])


def service_pid(unit):
    value = subprocess.check_output(['systemctl', 'show', '-p', 'MainPID', '--value', unit], text=True)
    pid = int(value)
    assert pid > 0, unit
    return pid


def check():
    core_uid = pwd.getpwnam('mihomo-core').pw_uid
    pid = service_pid('mihomo.service')
    members = Path('/sys/fs/cgroup/system.slice/mihomo.service/cgroup.procs').read_text().split()
    assert str(pid) in members, members
    managed = Path('/etc/netsec-managed.json')
    routing = managed.is_file() and json.loads(managed.read_text())['routing']
    if routing:
        assert json.loads(Path('/run/proxy-mode/routing.json').read_text())['isolation_backend'] == 'microvm'
        assert not Path('/run/netns/lf-mihomo-entry').exists()
        ip = ['ip', '-n', 'lf-mihomo-core', '-j']
        links = json.loads(subprocess.check_output([*ip, 'addr', 'show']))
        assert {link['ifname'] for link in links if link['addr_info']} == {'lo', 'lf-control'}
        for family in ('-4', '-6'):
            assert not json.loads(subprocess.check_output([*ip, family, 'route', 'show', 'default']))
        vmm, = [other for other in members if other != str(pid)]
        assert 'qemu-system-x86_64' in Path(f'/proc/{vmm}/exe').resolve().name
        assert b'microvm,accel=kvm' in Path(f'/proc/{vmm}/cmdline').read_bytes()
        assert 'CapEff:\t0000000000000000' in Path(f'/proc/{vmm}/status').read_text()
    else:
        assert Path(f'/proc/{pid}/exe').resolve().name == 'mihomo'
    namespace = Path('/run/netns/lf-mihomo-core').stat().st_ino
    assert Path(f'/proc/{pid}/ns/net').stat().st_ino == namespace
    assert namespace != Path('/proc/1/ns/net').stat().st_ino
    forwarder = service_pid('mihomo-controller.service')
    assert Path(f'/proc/{forwarder}/ns/net').stat().st_ino == Path('/proc/1/ns/net').stat().st_ino
    status = dict(line.split(':', 1) for line in Path(f'/proc/{pid}/status').read_text().splitlines() if ':' in line)
    assert set(status['Uid'].split()) == {str(core_uid)}, status['Uid']
    for cap in ('CapInh', 'CapPrm', 'CapEff', 'CapBnd', 'CapAmb'):
        assert status[cap].strip() == ('0000000000000000' if routing else '0000000000003000'), (cap, status[cap])
    for option in ('+tcp', '+notcp'):
        result = subprocess.check_output(['dig', '+short', '+time=2', '+tries=1', option,
                                          '@127.0.0.1', '-p', '1053', 'tun.fixture.example', 'A'], text=True)
        assert '198.18.' in result, result
    effective = Path('/run/mihomo-core/effective')
    assert Path('/run/mihomo-core').stat().st_mode & 0o777 == 0o755
    assert subprocess.run(['setpriv', f'--reuid={USER.pw_uid}', '--clear-groups', 'test', '-w',
                           '/run/mihomo-core']).returncode != 0
    assert effective.stat().st_uid == 0 and effective.stat().st_mode & 0o777 == 0o750
    assert (effective / 'mihomo.yaml').stat().st_mode & 0o777 == 0o640
    # The core must not be able to replace the snapshot it was authorized with.
    assert subprocess.run(['setpriv', '--reuid=mihomo-core', '--regid=mihomo-core', '--clear-groups',
                           'test', '-w', str(effective / 'mihomo.yaml')]).returncode != 0
    sock = SOCKET
    assert request(sock, 'PATCH', '/rules/disable', {'0': True})[0] == 403
    assert request(sock, 'PUT', '/configs', {})[0] == 204
    check_gui_controls()
    assert service_pid('mihomo.service') == pid
    assert not Path('/run/proxy-mode/authorize-window').exists(), 'desktop minted an import window'
    assert SENTINEL.read_text() == 'root-owned sentinel\n'
    assert SENTINEL.stat().st_mode & 0o777 == 0o600


def check_gui_controls():
    user = USER
    subprocess.check_call(['setpriv', f'--reuid={USER.pw_uid}', f'--regid={user.pw_gid}', '--init-groups',
                           sys.executable, __file__, 'gui_controls'])


def gui_controls():
    """Use the desktop UID through the managed Unix forwarder."""
    assert os.geteuid() == USER.pw_uid
    sock = SOCKET
    status, body = request(sock, 'GET', '/configs')
    assert status == 200, (status, body)
    before = json.loads(body)
    assert before['mode'] == 'rule', before['mode']
    assert before['tcp-concurrent'] is True and before['interface-name'] == 'lf-host'
    for patch in ({'tcp-concurrent': False}, {'interface-name': 'Mihomo'}):
        status, body = request(sock, 'PATCH', '/configs', patch)
        assert status == 403, (patch, status, body)
    files = [GUI / 'mihomo.yaml',
             Path('/run/proxy-mode/routing.json')]
    original = {path: path.read_bytes() if path.exists() else None for path in files}
    for patch in ([{'mode': mode} for mode in ('rule', 'global', 'direct')]
                  + [{'tun': {'enable': value}} for value in (True, False)]):
        status, body = request(sock, 'PATCH', '/configs', patch)
        assert status == 204 and not body, (patch, status, body)
    status, body = request(sock, 'PUT', '/configs', {'path': str(CONFIG)})
    assert status == 204 and not body, (status, body)
    status, body = request(sock, 'GET', '/configs')
    after = json.loads(body)
    assert status == 200 and after['mode'] == 'rule' and after['tun'] == before['tun']
    assert after['tcp-concurrent'] is True and after['interface-name'] == 'lf-host'
    assert original == {path: path.read_bytes() if path.exists() else None for path in files}
    for action in ('start', 'stop', 'restart'):
        command = subprocess.run(['systemctl', '--no-ask-password', action, 'mihomo.service'],
                                 capture_output=True)
        assert command.returncode != 0, action
    with socket.socket(socket.AF_UNIX) as private:
        try:
            private.connect('/run/mihomo-core/core/mihomo.sock')
        except PermissionError:
            pass
        else:
            raise AssertionError('desktop reached the private controller without the forwarder')
    status, body = request(sock, 'GET', '/proxies')
    assert status == 200, (status, body)
    selectors = [(name, group) for name, group in json.loads(body)['proxies'].items()
                 if group.get('type') == 'Selector' and group.get('now') in group.get('all', [])]
    assert selectors, 'no managed selector remains available'
    name, group = selectors[0]
    routing = Path('/run/proxy-mode/routing.json')
    fixed = routing.exists() and json.loads(routing.read_text()).get('routing_requested') == 'proxy-only'
    assert request(sock, 'PUT', '/proxies/' + quote(name, safe=''), {'name': group['now']})[0] == (403 if fixed else 204)
    for api in ('/connections', '/connections/lf-nonexistent-test-connection'):
        assert request(sock, 'DELETE', api)[0] == 403
    for api in ('/connections', '/logs', '/traffic', '/debug/pprof/'):
        assert request(sock, 'GET', api)[0] == 403
    print('Desktop controller preserves selection and protects core settings and connection data', flush=True)

def refuse():
    state = Path('/run/proxy-mode')
    intent = state / 'intent'
    assert not intent.exists() or intent.read_text().strip() != 'proxy'
    start = subprocess.run(['systemctl', 'start', 'mihomo.service'], capture_output=True, timeout=40)
    assert start.returncode != 0, start.stdout
    assert subprocess.run(['systemctl', 'is-active', '--quiet', 'mihomo.service']).returncode != 0
    assert not (state / 'authorize-window').exists()
    assert SENTINEL.read_text() == 'root-owned sentinel\n'
    subprocess.check_call(['systemctl', 'reset-failed', 'mihomo.service'])


def preflight_rejection():
    import yaml
    original = CONFIG.read_bytes()
    try:
        profile = yaml.safe_load(original)
        profile['proxies'][0]['skip-cert-verify'] = True
        CONFIG.write_text(yaml.safe_dump(profile, sort_keys=False))
        result = subprocess.run(['proxy-control', 'on'], text=True, capture_output=True)
        assert result.returncode != 0, result.stdout
        verdict = json.loads(result.stdout)
        assert verdict['phase'] == 'prepare-policy', verdict
        assert verdict['subscription']['certificate_exceptions_rejected'] == 1, verdict
        assert json.loads(Path('/run/proxy-mode/state.json').read_text())['mode'] == 'direct'
        shown = subprocess.check_output(['setpriv', f'--reuid={USER.pw_uid}', '--clear-groups',
                                         'proxy-status', '--plain'], text=True)
        assert 'Certificate or subscription policy rejected' in shown, shown
        assert 'rejected 1' in shown, shown
    finally:
        CONFIG.write_bytes(original)


def provider_setup():
    import yaml
    profile = yaml.safe_load(CONFIG.read_bytes())
    profile['proxy-providers'] = {'ProviderSource': {
        'type': 'http', 'url': 'http://100.67.0.1:18095/provider.json',
        'path': 'proxies/fixture.yaml', 'interval': 1,
    }}
    profile['proxy-groups'].append({'name': 'ProviderChoice', 'type': 'select', 'use': ['ProviderSource']})
    CONFIG.write_text(yaml.safe_dump(profile, sort_keys=False))
    sentinel = Path('/tmp/provider-root-sentinel')
    sentinel.mkdir(mode=0o700)
    # Model a compromised core replacing a child of its writable state.
    # The root launcher must never chown/chmod through this link.
    Path('/var/lib/mihomo-core/proxies').symlink_to(sentinel)
    provider_contents(False)


def provider_contents(insecure):
    directory = Path('/tmp/netsec-provider')
    directory.mkdir(exist_ok=True)
    (directory / 'provider.json').write_text(json.dumps({'proxies': [{
        'name': 'ProviderFixture', 'type': 'socks5', 'server': '100.67.0.1', 'port': 18080,
        'skip-cert-verify': insecure,
    }]}))


def provider_check():
    status, content = request('/run/mihomo-core/core/mihomo.sock', 'GET', '/providers/proxies/ProviderSource')
    assert status == 200, status
    assert [p['name'] for p in json.loads(content)['proxies']] == ['ProviderFixture']
    cached = Path('/var/lib/mihomo-core/proxies/fixture.yaml')
    assert cached.stat().st_uid == pwd.getpwnam('mihomo-core').pw_uid
    assert json.loads(cached.read_text())['proxies'][0]['skip-cert-verify'] is False


def provider_cache_boundary():
    sentinel = Path('/tmp/provider-root-sentinel')
    assert sentinel.stat().st_uid == 0
    assert sentinel.stat().st_mode & 0o777 == 0o700
    assert not list(sentinel.iterdir()), 'core wrote through a root-only directory'
    cache = Path('/var/lib/mihomo-core/proxies')
    cache.unlink()
    cache.mkdir(mode=0o700)
    account = pwd.getpwnam('mihomo-core')
    os.chown(cache, account.pw_uid, account.pw_gid)


def provider_reject_refresh():
    # Subscribe before changing the source, using the same bounded log stream
    # as the health probe.
    connection = http.client.HTTPConnection('localhost', timeout=12)
    connection.sock = socket.socket(socket.AF_UNIX)
    connection.sock.settimeout(12)
    connection.sock.connect('/run/mihomo-core/core/mihomo.sock')
    try:
        connection.request('GET', '/logs?level=error')
        provider_contents(True)
        response = connection.getresponse()
        assert response.status == 200
        for _ in range(20):
            line = response.readline(65536)
            if b'ProviderSource' in line and b'requires TLS certificate validation' in line:
                return
        raise AssertionError('no certificate-policy rejection for provider refresh')
    finally:
        connection.close()


{'prepare': prepare, 'start': start, 'check': check, 'refuse': refuse,
 'gui_controls': gui_controls, 'check_gui_controls': check_gui_controls,
 'preflight-rejection': preflight_rejection,
 'provider-setup': provider_setup, 'provider-check': provider_check,
 'provider-cache-boundary': provider_cache_boundary,
 'provider-reject-refresh': provider_reject_refresh,
 'provider-good': lambda: provider_contents(False)}[sys.argv[1]]()
