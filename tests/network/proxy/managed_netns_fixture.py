"""Actual registered-source and strict-browser paths across the core netns."""
import fcntl
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import http.client
import importlib.util
import ipaddress
import json
import os
import runpy
from pathlib import Path
import pwd
import signal
import socket
import ssl
import subprocess
import sys
import time
DESKTOP = runpy.run_path('/etc/netsec_desktop.py')
USER = DESKTOP['USER']

SETTINGS = json.loads(Path('/etc/netsec-managed.json').read_text())
SOURCE_ORIGIN = 'https://source.fixture.example'
NODE_PASSWORD = 'fixture-aead-key'


def run(*args, timeout=70, **kwargs):
    result = subprocess.run(list(map(str, args)), text=True, capture_output=True,
                            timeout=timeout, **kwargs)
    if result.returncode:
        raise AssertionError((args, result.returncode, result.stdout, result.stderr))
    return result


def wait(check, timeout=60):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if check():
            return
        time.sleep(.1)
    raise AssertionError('managed namespace fixture timed out')


def desktop_request_arguments(action, **fields):
    return [
        'setpriv', f'--reuid={USER.pw_uid}', f'--regid={USER.pw_gid}', '--clear-groups',
        sys.executable, '-c',
        r"""import json, socket, sys
with socket.socket(socket.AF_UNIX) as client:
    client.settimeout(190)
    client.connect('/run/mihomo-control/control.sock')
    client.sendall((sys.argv[1] + '\n').encode())
    print(json.dumps(json.loads(client.makefile('rb').readline(1048576))))
""",
        json.dumps(dict(action=action, **fields)),
    ]


def observed_core_pid(stage, settings):
    try:
        return stage.core_pid(settings)
    except (OSError, ValueError, subprocess.SubprocessError):
        return None


def source():
    data = {'proxies': [{'name': 'Fixture', 'type': 'ss', 'server': 'source-node.fixture.example',
                        'port': 18080, 'udp': True, 'cipher': 'aes-128-gcm', 'password': NODE_PASSWORD}],
            'proxy-groups': [{'name': 'Choice', 'type': 'select', 'proxies': ['Fixture']}],
            'rules': ['MATCH,Choice']}
    if SETTINGS.get('routing'):
        data['rules'] = ['DOMAIN,domestic.fixture.example,DIRECT', 'DOMAIN,denied.fixture.example,REJECT', 'MATCH,Choice']
    if SETTINGS.get('automaticRecovery'):
        data['proxies'].append(dict(data['proxies'][0], name='Standby', port=18084))
        data['proxy-groups'][0]['proxies'].append('Standby')
    if SETTINGS.get('egress'):
        data['proxies'].append(dict(data['proxies'][0], name='Other', port=18081))
        data['proxies'].append(dict(data['proxies'][0], name='NoUDP', port=18081, udp=False))
        data['proxy-groups'][0]['proxies'].extend(['Other', 'NoUDP'])
        if SETTINGS.get('chain'):
            # The host removes DIRECT from this selector before applying Rules.
            data['proxy-groups'][0]['proxies'].append('DIRECT')
            for port, name in enumerate(('Identity', 'BackupEntry', 'BackupExit', 'BackupIdentity'), 18082):
                data['proxies'].append(dict(data['proxies'][0], name=name, port=port))
                data['proxy-groups'][0]['proxies'].append(name)
    elif SETTINGS.get('ipTunnel'):
        data['proxies'].append({'name': 'TunnelRelay', 'type': 'socks5', 'server': 'source-node.fixture.example',
                                'port': 18081, 'udp': True})
        data['proxy-groups'][0]['proxies'].append('TunnelRelay')
    class Handler(BaseHTTPRequestHandler):
        protocol_version = 'HTTP/1.1'
        def do_GET(self):
            if SETTINGS.get('routing') and self.path == '/recovery-stream':
                self.send_response(200)
                self.send_header('Connection', 'close')
                self.end_headers()
                self.close_connection = True
                try:
                    for _ in range(700):
                        self.wfile.write(b'heartbeat\n')
                        time.sleep(.1)
                except (BrokenPipeError, ConnectionResetError):
                    pass
                return
            if self.path.startswith('/echo?'):
                body = self.path.split('?', 1)[1].encode()
                self.send_response(200)
                self.send_header('Content-Length', str(len(body)))
                self.end_headers()
                self.wfile.write(body)
                return
            if self.path not in ('/one', '/two', '/provider-two'):
                self.send_error(404)
                return
            with open('/run/managed-source-requests', 'a') as requests:
                requests.write(self.path + '\n')
            if Path('/run/managed-source-unavailable').exists():
                self.send_error(503)
                return
            hold = Path('/run/managed-revocation-hold')
            try:
                paused_path = hold.read_text()
            except FileNotFoundError:
                paused_path = None
            if self.path == paused_path:
                Path('/run/managed-revocation-fetching').touch()
                deadline = time.monotonic() + 40
                while hold.exists() and time.monotonic() < deadline:
                    time.sleep(.1)
            if SETTINGS.get('routing') and self.path == '/one' and Path('/run/managed-source-recover-hold').exists():
                Path('/run/managed-source-recover-active').touch()
                deadline = time.monotonic() + 70
                while Path('/run/managed-source-recover-hold').exists() and time.monotonic() < deadline:
                    time.sleep(.1)
            if SETTINGS.get('egress') and Path('/run/managed-source-hold').exists():
                Path('/run/managed-source-fetching').touch()
                deadline = time.monotonic() + 30
                while Path('/run/managed-source-hold').exists() and time.monotonic() < deadline:
                    time.sleep(.1)
            candidate = json.loads(json.dumps(data))
            rename = Path('/run/managed-source-rename')
            if self.path == '/one' and rename.exists():
                name = rename.read_text()
                candidate['proxies'][0]['name'] = name
                candidate['proxy-groups'][0]['proxies'] = [name]
            if not SETTINGS.get('routing') and self.path in ('/two', '/provider-two'):
                if self.path == '/two':
                    candidate['proxy-providers'] = {
                        'fixture': {'type': 'http', 'url': SOURCE_ORIGIN + '/provider-two'}}
                    candidate['proxies'] = []
                    candidate['proxy-groups'][0].update(proxies=[], use=['fixture'])
                else:
                    candidate = {'proxies': data['proxies']}
            if self.path == '/one' and Path('/run/managed-source-change').exists():
                candidate['proxies'][0]['server'] = 'source-node-updated.fixture.example'
                if Path('/run/managed-source-block').exists():
                    candidate['hosts'] = {'blocked.fixture.example': '1.1.1.1'}
            rotation = Path('/run/managed-source-rotation')
            if SETTINGS.get('automaticRecovery') and self.path == '/one' and rotation.exists():
                change = rotation.read_text()
                # The selected Standby is the only live peer. An incorrect
                # password can pass the parser but must fail probation.
                candidate['proxies'][1 if change == 'selected' else 0]['port'] = 18086
                if change == 'bad-auth':
                    candidate['proxies'][1]['password'] += '-rejected'
            if self.path == '/one' and Path('/run/managed-source-cached-fixture').exists():
                good = dict(candidate['proxies'][0], name='Recovered', port=18081)
                candidates = [dict(good, name=f'Unavailable-{port}', port=port) for port in range(18084, 18089)]
                # Rules keep the application selection fixed. The generated
                # DNS selector starts on the second leaf and can recover on its own.
                candidate['proxies'] = [good, *candidates]
                candidate['proxy-groups'][0]['proxies'] = [node['name'] for node in candidate['proxies']]
            pretty = Path('/run/managed-source-format').exists()
            body = json.dumps(candidate, indent=2 if pretty else None).encode()
            self.send_response(200)
            self.send_header('Content-Length', str(len(body)))
            self.end_headers()
            try:
                self.wfile.write(body)
            except (BrokenPipeError, ConnectionResetError):
                pass  # The recovery fixture deliberately cancels in-flight requests.
        def log_message(self, *args):
            pass
    # Bootstrap resolves to 1.1.1.1 while B's application resolver uses
    # 203.0.113.10. Both addresses belong to this isolated fixture namespace.
    server = ThreadingHTTPServer(('1.1.1.1' if SETTINGS.get('routing') else '0.0.0.0', 443), Handler)
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.load_cert_chain(Path(SETTINGS['tls'])/'trusted.pem', Path(SETTINGS['tls'])/'trusted.key')
    server.socket = context.wrap_socket(server.socket, server_side=True)
    Path('/run/managed-source-ready').touch()
    server.serve_forever()


def setup():
    node = Path('/run/netsec-node.json')
    # A wildcard UDP listener chooses the peer link's primary source address
    # for replies, which is outside the strict mode's declared node tuple.
    profile = json.loads(node.read_text())
    profile.update({'mixed-port': 0, 'listeners': [{
        'name': 'Fixture', 'type': 'shadowsocks', 'listen': '1.1.1.1' if SETTINGS.get('routing') else '0.0.0.0',
        'port': 18080, 'udp': True, 'cipher': 'aes-128-gcm', 'password': NODE_PASSWORD,
    }]})
    if SETTINGS.get('automaticRecovery'):
        profile['ipv6'] = True
    node.write_text(json.dumps(profile))
    registry = Path('/run/managed-source-definition.json')
    for identity in ('one', 'two'):
        definition = {'id': identity,
                      'subscription': {'url': SOURCE_ORIGIN + '/' + identity}}
        if identity == 'two' and not SETTINGS.get('routing'):
            definition['providers'] = {'fixture': {'url': SOURCE_ORIGIN + '/provider-two'}}
        registry.write_text(json.dumps(definition))
        registry.chmod(0o600)
        review = json.loads(run('mihomo-source-admin', 'review', registry).stdout)
        run('mihomo-source-admin', 'register', registry, '--digest', review['digest'], '--previous', 'none')
    run('mihomo-source-admin', 'refresh')
    assert Path('/var/lib/mihomo-source/selected').resolve().name == 'one'


def state_is(mode):
    return json.loads(Path('/run/proxy-mode/state.json').read_text())['mode'] == mode


def ready():
    return json.loads(run('proxy-control', 'status', 'proxy').stdout)['ready'] is True


def observer_restart():
    state = Path('/run/proxy-mode/state.json')
    authorization = Path('/run/proxy-mode/authorization.json')
    observer_service = 'mihomo-network-observer.service'

    def read(path):
        return json.loads(path.read_text())

    wait(lambda: read(authorization)['until'] > time.clock_gettime(time.CLOCK_BOOTTIME) + 35 and ready())
    version = read(state)['policy_version']
    run('systemctl', 'stop', observer_service)
    try:
        started = time.clock_gettime(time.CLOCK_BOOTTIME)
        run('systemctl', 'start', 'proxy-net-wake.service')
        wait(lambda: read(state)['reason'] == 'observer-unavailable', 12)
        old_lease = read(authorization)
        run('systemctl', 'start', 'nftables-verify.service', timeout=20)
        for service in ('dns-upstream', 'gost-relay'):
            path = Path('/run') / service / 'state.json'
            wait(lambda: read(path)['monotonic_seconds'] > started, 10)
            assert read(path)['mode'] == 'proxy', read(path)
        assert read(state)['mode'] == 'proxy' and read(state)['policy_version'] == version
        assert read(authorization) == old_lease
        assert ready()
    finally:
        run('systemctl', 'start', observer_service)
    wait(lambda: read(authorization)['until'] > old_lease['until'] and ready())
    assert read(state)['policy_version'] == version
    browser_request()
    print('Observer restart retained the live B lease and recovered without changing policy generation.')


def stage_tool():
    spec = importlib.util.spec_from_file_location('refresh_stage', SETTINGS['stage'])
    stage = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(stage)
    return stage


def advance_refresh_window(state, stage):
    path = state / 'source-refresh-stable.json'

    def advance():
        with (state / 'source-refresh.lock').open('a') as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            if not (state / 'source-refresh-pending').exists():
                return True
            binding = stage.read_record(path)
            now = time.clock_gettime(time.CLOCK_BOOTTIME)
            if not binding or now < 90:
                return False
            if now - binding['since'] < 90:
                stage.atomic_record(path, dict(binding, since=now - 90), mode=0o600)
            return True

    wait(advance, 20)


def refresh():
    state = Path('/run/proxy-mode')
    stage = stage_tool()
    def application_dns():
        policy = json.loads((state / 'state.json').read_text())
        health = stage.read_record(state / 'health.json')
        try:
            if (not ready() or health.get('ok') is not True
                    or health.get('policy_version') != policy['policy_version']
                    or health.get('digest') != (state / 'config-digest').read_text().strip()):
                return False
            answers = {host: {item[4][0] for item in socket.getaddrinfo(host, 443, type=socket.SOCK_STREAM)}
                       for host in ('source.fixture.example', 'source-node.fixture.example')}
        except (FileNotFoundError, socket.gaierror):
            return False
        if not ready() or json.loads((state / 'state.json').read_text())['policy_version'] != policy['policy_version']:
            return False
        for host, addresses in answers.items():
            assert addresses and all(ipaddress.ip_address(ip) in ipaddress.ip_network('198.18.0.0/16')
                                     for ip in addresses), (host, addresses)
        return True
    wait(application_dns, 45)
    denied = subprocess.run(['setpriv', f'--reuid={USER.pw_uid}', '--clear-groups', 'dig',
                             '+time=1', '+tries=1', '@127.0.0.1', '-p', '1056',
                             'source.fixture.example', 'A'], capture_output=True, timeout=5)
    assert denied.returncode != 0, 'desktop borrowed source-worker DNS access'
    run('systemctl', 'start', 'mihomo-source-refresh.service')
    wait(ready, 90)
    assert Path('/var/lib/mihomo-source/selected').resolve().name == 'one'
    print('B fake-IP answers cannot poison source fetch or node pinning; source DNS stays UID-scoped')


def browser_request(allowed=True):
    connection = http.client.HTTPConnection('localhost', timeout=6)
    connection.sock = socket.socket(socket.AF_UNIX)
    connection.sock.settimeout(6)
    connection.sock.connect('/run/mihomo-strict/proxy.sock')
    try:
        connection.request('GET', 'http://node.fixture.example:8080/')
        result = connection.getresponse()
        body = result.read()
        assert (result.status == 200 and bool(body)) == allowed, (result.status, body)
    except (OSError, http.client.HTTPException):
        assert not allowed
    finally:
        connection.close()


def recover():
    source = Path('/var/lib/mihomo-source/selected')
    settled = source / 'approved/settled.json'
    wait(settled.exists, 90)
    state = Path('/run/proxy-mode')
    def accepted_and_healthy():
        health = json.loads((state / 'health.json').read_text())
        policy = json.loads((state / 'state.json').read_text())
        return (not (state / 'profile-refresh-verifying.json').exists()
                and health.get('ok') is True and health.get('policy_version') == policy.get('policy_version')
                and ready())
    wait(accepted_and_healthy, 90)
    baseline = json.loads(settled.read_text())['digest']
    marker = Path('/run/managed-source-change')
    stage = stage_tool()
    stage_settings = json.loads(Path(SETTINGS['stageSettings']).read_text())
    before_pid = stage.core_pid(stage_settings)
    before_version = json.loads((state / 'state.json').read_text())['policy_version']
    before_authority = (state / 'authorized-config').read_bytes()
    context = ssl.create_default_context(cafile=str(Path(SETTINGS['tls']) / 'ca.pem'))
    client = socket.socket(socket.AF_UNIX)
    client.settimeout(6)
    client.connect('/run/mihomo-strict/proxy.sock')
    client.sendall(b'CONNECT source.fixture.example:443 HTTP/1.1\r\nHost: source.fixture.example:443\r\n\r\n')
    with http.client.HTTPResponse(client, method='CONNECT') as reply:
        reply.begin()
        assert reply.status == 200, reply.status
    stream = http.client.HTTPConnection('source.fixture.example', timeout=6)
    stream.sock = context.wrap_socket(client, server_hostname='source.fixture.example')
    stream.auto_open = False  # Losing this TLS stream must fail the request.
    stream.request('GET', '/echo?before-refresh')
    assert stream.getresponse().read() == b'before-refresh'
    held_socket = stream.sock
    assert held_socket is not None
    refused = json.loads(run(*desktop_request_arguments('source.use', id='unregistered')).stdout)
    assert refused == {'ok': False, 'error': 'source-not-found'}, refused
    formatting = Path('/run/managed-source-format')
    original_generation = (source / 'current').resolve()
    started = time.time()
    source_log = Path('/run/managed-source-requests')
    downloads = source_log.read_text().splitlines().count('/one')
    formatting.touch()
    try:
        first_proof = stage.read_record(state / 'authorization.json')['proof_id']
        requests = [subprocess.Popen(desktop_request_arguments('source.refresh'), stdout=subprocess.PIPE,
                                     stderr=subprocess.PIPE, text=True) for _ in range(2)]
        for request in requests:
            stdout, stderr = request.communicate(timeout=20)
            assert request.returncode == 0, (stdout, stderr)
            queued = json.loads(stdout)
            assert queued == {'ok': True, 'result': {'result': 'queued'}}, queued
        wait(lambda: (state / 'source-refresh-pending').exists()
             or stage.read_record(state / 'source-apply-status.json').get('at', 0) >= started, 20)
        advance_refresh_window(state, stage)
        def equivalent_applied():
            stream.request('GET', '/echo?renewal')
            assert stream.getresponse().read() == b'renewal' and stream.sock is held_socket
            result = stage.read_record(state / 'source-apply-status.json')
            return ((source / 'current').resolve() != original_generation
                    and result.get('result') == 'submitted' and result['at'] >= started
                    and stage.read_record(state / 'authorization.json')['proof_id'] != first_proof)
        wait(equivalent_applied, 120)
        assert source_log.read_text().splitlines().count('/one') == downloads + 1
        assert stage.core_pid(stage_settings) == before_pid
        assert (state / 'authorized-config').read_bytes() == before_authority
        assert stage.read_record(state / 'state.json')['policy_version'] == before_version
    finally:
        formatting.unlink()
    rename = Path('/run/managed-source-rename')
    try:
        for name in ('Fixture-second', 'Fixture-third'):
            rename.write_text(name)
            original_generation = (source / 'current').resolve()
            first_proof = stage.read_record(state / 'authorization.json')['proof_id']
            started = time.time()
            run('systemctl', 'start', 'mihomo-source-refresh.service')
            advance_refresh_window(state, stage)

            def renamed_without_restart():
                stream.request('GET', '/echo?rename')
                assert stream.getresponse().read() == b'rename' and stream.sock is held_socket
                current = stage.read_record(state / 'state.json')
                assert current['mode'] == 'proxy' and current['policy_version'] == before_version
                result = stage.read_record(state / 'source-apply-status.json')
                if result.get('at', 0) < started or result.get('result') == 'pending':
                    return False
                assert result.get('decision') == 'names-deferred', result
                return stage.read_record(state / 'authorization.json')['proof_id'] != first_proof

            wait(renamed_without_restart, 90)
            assert (source / 'current').resolve() != original_generation
            assert stage.read_record(source / 'current/source-data.json')['proxies'][0]['name'] == name
            assert stage.read_record(settled)['digest'] == baseline
            assert (state / 'authorized-config').read_bytes() == before_authority
            assert stage.core_pid(stage_settings) == before_pid
            assert not (state / 'profile-refresh-verifying.json').exists()
        print('Two renamed downloads kept B, the same core and TLS stream across fresh lease proofs')
    finally:
        rename.unlink(missing_ok=True)
    marker.touch()
    blocked = Path('/run/managed-source-block')
    blocked.touch()
    try:
        run('systemctl', 'start', 'mihomo-source-refresh.service')
        advance_refresh_window(state, stage)
        wait(lambda: json.loads((state / 'profile-refresh.json').read_text()).get('result') == 'fallback', 150)
        wait(ready, 90)
        rejection = json.loads((state / 'profile-refresh.json').read_text())
        assert rejection['result'] == 'fallback' and rejection['audit']['deny']['node_identity'] == 1
        assert rejection['audit']['deny']['hosts_override'] == 1
        assert stage.core_pid(stage_settings) == before_pid
        assert json.loads((state / 'state.json').read_text())['policy_version'] == before_version
        assert (state / 'authorized-config').read_bytes() == before_authority
        stream.request('GET', '/echo?after-refresh')
        assert stream.getresponse().read() == b'after-refresh'
        assert stream.sock is held_socket
        stream.close()
        print('Rejected source kept the same core, B generation, authority and established TLS stream')
        run('proxy-control', 'off')
        wait(lambda: state_is('direct'))
        assert not (state / 'authorized-config').exists()
        assert not (state / 'config-digest').exists()
        assert Path('/run/mihomo-core/effective').is_symlink()
        for family, target in ((4, '1.1.1.1'), (6, '2606:4700:4700::1111')):
            for uid in (0, USER.pw_uid):
                route = json.loads(run('ip', f'-{family}', '-j', 'route', 'get', target,
                                       'uid', uid, 'mark', '0').stdout)
                assert len(route) == 1 and route[0]['dev'] == 'ens1', route
        # Public TLS from the desktop must work without the stopped core.
        run('setpriv', f'--reuid={USER.pw_uid}', '--clear-groups', 'curl', '--noproxy', '*',
            '--fail', '--silent', '--max-time', '8', '--cacert', Path(SETTINGS['tls'])/'ca.pem',
            '--resolve', 'source.fixture.example:443:1.1.1.1', 'https://source.fixture.example/one')
        wait(lambda: '1.1.1.1' in run('dig', '+short', '+time=1', '+tries=1',
             '@127.0.0.1', '-p', '1054', 'source.fixture.example', 'A').stdout, 60)
        unavailable = Path('/run/managed-source-unavailable')
        unavailable.touch()
        blocklist = Path('/etc/netsec/dns-blocklist.txt')
        new_link = blocklist.with_name('dns-blocklist.next')
        new_link.symlink_to(Path('/etc/netsec-rotated-blocklist.txt').resolve())
        new_link.replace(blocklist)
        run('proxy-control', 'on')
        wait(ready, 90)
        assert not run('dig', '+short', '+time=1', '+tries=1', '@127.0.0.1', '-p',
                       '1053', 'rotated-block.fixture.example', 'A').stdout.strip()
        stable_pid = run('systemctl', 'show', '-p', 'MainPID', '--value', 'mihomo.service').stdout.strip()
        core_pid = stage.core_pid(stage_settings)
        time.sleep(5)
        assert json.loads((state / 'source-fetch.json').read_text())['result'] == 'deferred'
        assert stage.core_pid(stage_settings) == core_pid
        assert run('systemctl', 'show', '-p', 'MainPID', '--value', 'mihomo.service').stdout.strip() == stable_pid
        assert json.loads((state / 'profile-refresh.json').read_text())['result'] == 'restored'
        wait(lambda: json.loads((state / 'source-fetch.json').read_text()).get('result') == 'failed', 130)
        restored = json.loads((state / 'profile-refresh.json').read_text())
        assert restored['result'] == 'restored' and restored['digest'] == baseline, restored
        assert not (state / 'profile-refresh-verifying.json').exists()
        download = json.loads((state / 'source-fetch.json').read_text())
        assert download['reason'] == 'http rejected' and download['http_status'] == 503, download
        status = run('setpriv', f'--reuid={USER.pw_uid}', '--clear-groups', 'proxy-status', '--plain').stdout
        assert 'restored accepted snapshot' in status and 'HTTP 503' in status
        print('Explicit on restored accepted source while cached input was rejected and background download returned HTTP 503')
        unavailable.unlink()
        # The failed request exhausted its retries and this VM has no periodic refresh timer.
        run('systemctl', 'start', 'mihomo-source-refresh.service')
        wait(lambda: json.loads((state / 'profile-refresh.json').read_text()).get('result') == 'fallback', 90)
        wait(ready, 90)
        assert (state / 'authorized-config').read_text().strip() == baseline
        rejection = json.loads((state / 'profile-refresh.json').read_text())
        assert rejection['result'] == 'fallback' and rejection['audit']['deny']['node_identity'] == 1
        assert json.loads(settled.read_text())['digest'] == baseline
        print('Off restores dual-stack main routing and direct TLS/DNS; on retains the settled baseline after audit denial')
        reviewed = json.loads(run('mihomo-diff', '--json').stdout)
        assert reviewed['audit_current'] and reviewed['audit']['deny'] == {'node_identity': 1, 'hosts_override': 1}
        assert reviewed['nodes'][0]['changes'] == [{'field': 'logical-server', 'hidden': False,
            'before': 'source-node.fixture.example', 'after': 'source-node-updated.fixture.example'}]
        assert not (source / 'approval.json').exists(), 'comparison approved the update'
        assert (state / 'authorized-config').read_text().strip() == baseline
        blocked.unlink()
        rotation_core = stage.core_pid(stage_settings)
        run('systemctl', 'start', 'mihomo-source-refresh.service')
        wait(lambda: json.loads((state / 'profile-refresh.json').read_text()).get('result') in
             ('verifying', 'accepted') and observed_core_pid(stage, stage_settings)
             not in (None, rotation_core), 90)
        wait(ready, 90)
        wait(accepted_and_healthy, 90)
        imported = json.loads((state / 'profile-refresh.json').read_text())
        assert imported['result'] == 'accepted', imported
        assert imported['audit']['deny'] == {}, imported
        assert imported['last_auto_approval']['categories'] == {'node_identity': 1}
        assert imported['last_auto_approval']['nodes'] == 1
        assert (state / 'authorized-config').read_text().strip() != baseline
        assert stage.core_pid(stage_settings) != rotation_core
        assert not (source / 'approval.json').exists()
        status = run('setpriv', f'--reuid={USER.pw_uid}', '--clear-groups', 'proxy-status', '--plain').stdout
        assert 'Last auto approval:' in status and 'node_identity=1' in status
        browser_request()
        print('Root refresh auto-imported node rotation through normal audit and health gates; read-only diff retained authority')
        run('systemctl', 'stop', 'mihomo.service')
        wait(lambda: state_is('blocked'), 45)
        print(run(sys.executable, '/etc/netsec-core-network.py', 'host-input-boundary', 'blocked').stdout,
              end='', flush=True)
        browser_request(False)
        run('systemctl', 'start', 'mihomo.service')
        wait(ready, 90)
        browser_request()
        print('Stopping Mihomo retained C protection and restarting it recovered the accepted source')
    except Exception:
        # This VM contains synthetic source data only.
        for name in ('profile-refresh.json', 'source-validator.log'):
            path = state / name
            if path.exists():
                print(name, path.read_text()[-8192:], flush=True)
        raise
    finally:
        stream.close()
        marker.unlink(missing_ok=True)
        Path('/run/managed-source-unavailable').unlink(missing_ok=True)


def receive_queue():
    owner = str(pwd.getpwnam('gost').pw_uid)
    queues = []
    for line in Path('/proc/net/tcp').read_text().splitlines()[1:]:
        fields = line.split()
        if len(fields) > 9 and fields[2].endswith(f':{7898:04X}') and fields[3] == '01' and fields[7] == owner:
            queues.append(int(fields[4].split(':')[1], 16))
    assert len(queues) == 1, queues
    return queues[0]


def stream_server():
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as server:
        server.bind(('203.0.113.10', 18099))
        server.listen()
        Path('/run/managed-stream-ready').touch()
        stream, _ = server.accept()
        with stream:
            assert stream.recv(4096) == b'hold'
            stream.sendall(b'ready')
            wait(lambda: Path('/run/managed-stream-release').exists(), 120)
            stream.sendall(b'post-C-data')
            time.sleep(15)


def strict():
    browser_request()
    run('systemd-run', '--unit=managed-stream', 'ip', 'netns', 'exec', 'outside',
        sys.executable, __file__, 'stream')
    wait(lambda: Path('/run/managed-stream-ready').exists())
    client = socket.socket(socket.AF_UNIX)
    client.settimeout(6)
    client.connect('/run/mihomo-strict/proxy.sock')
    client.sendall(b'CONNECT 203.0.113.10:18099 HTTP/1.1\r\nHost: 203.0.113.10:18099\r\n\r\n')
    header = b''
    while b'\r\n\r\n' not in header:
        header += client.recv(4096)
    assert b' 200 ' in header, header
    client.sendall(b'hold')
    assert client.recv(4096) == b'ready'
    pid = int(run('systemctl', 'show', '-p', 'MainPID', '--value', 'mihomo-strict.service').stdout)
    assert pid > 0 and receive_queue() == 0
    original = run('nft', '-s', 'list', 'chain', 'inet', 'lf_filter', 'lf_strict_reply_guard').stdout

    def independent_drops():
        chain = json.loads(run('nft', '-j', 'list', 'chain', 'inet', 'lf_policy_guard',
                               'lf_guard_require_input').stdout)
        return sum(expr['counter']['packets'] for entry in chain['nftables']
                   for expr in entry.get('rule', {}).get('expr', []) if 'counter' in expr)

    os.kill(pid, signal.SIGSTOP)
    coordinator = None
    try:
        run('systemctl', 'stop', 'control-http-8080.service')
        wait(lambda: state_is('blocked'), 90)
        pending = Path('/run/proxy-mode/source-refresh-pending')
        assert not pending.exists()
        # The guard acquires the policy lock. Exercise it before freezing a
        # coordinator that might otherwise be stopped while holding that lock.
        run('systemctl', 'start', 'mihomo-source-guard.service')
        assert not pending.exists(), 'an update activation guard must not enqueue another download'
        coordinator = int(run('systemctl', 'show', '-p', 'MainPID', '--value', 'proxy-mode.service').stdout)
        os.kill(coordinator, signal.SIGSTOP)
        source_status = Path('/var/lib/mihomo-source/selected/status.json')
        before_download = source_status.read_bytes()
        before_authority = Path('/run/proxy-mode/authorized-config').read_bytes()
        run('systemctl', 'start', 'mihomo-source-refresh.service')
        download = json.loads(Path('/run/proxy-mode/source-fetch.json').read_text())
        assert download['result'] == 'deferred' and download['reason'] == 'network protection active', download
        assert source_status.read_bytes() == before_download
        assert Path('/run/proxy-mode/authorized-config').read_bytes() == before_authority
        assert pending.exists()
        # This subtest holds C to inspect receive revocation. Startup's B
        # trigger is covered by recover(); cancel this separate test request.
        pending.unlink()
        print('C deferred automatic source download without changing candidate or runtime authority', flush=True)
        Path('/run/managed-stream-release').touch()
        time.sleep(.8)
        assert receive_queue() == 0, 'strict core replies entered the stopped host relay in C'
        # The independent guard still cuts the existing TCP stream in C.
        before = independent_drops()
        run('nft', 'flush', 'chain', 'inet', 'lf_filter', 'lf_strict_reply_guard')
        wait(lambda: independent_drops() > before, 10)
        assert receive_queue() == 0, 'strict core replies crossed the independent guard in C'
    finally:
        run('nft', 'flush', 'chain', 'inet', 'lf_filter', 'lf_strict_reply_guard')
        run('nft', '-f', '-', input=original)
        if coordinator is not None:
            os.kill(coordinator, signal.SIGCONT)
        os.kill(pid, signal.SIGKILL)
        client.close()
        run('systemctl', 'stop', 'managed-stream.service')
    browser_request(False)
    run('systemd-run', '--unit=control-http-8080', 'ip', 'netns', 'exec', 'outside',
        sys.executable, '-m', 'http.server', '8080', '--bind', '0.0.0.0')
    wait(ready, 90)
    browser_request()
    print('Production strict inlet identity, host socket UID, kernel C receive revocation and B recovery passed')


def switch():
    # Readiness precedes the asynchronous health-acceptance commit. A refresh
    # deliberately defers while that worker owns an import or rollback.
    state = Path('/run/proxy-mode')
    wait(lambda: not any((state / name).exists() for name in (
        'profile-refresh-verifying.json', 'profile-refresh-restart.json',
        'profile-refresh-commit.json')), 90)
    original = json.loads(Path('/run/mihomo-core/effective/source-manifest.json').read_text())
    assert original['source_id'] == 'one'
    requests = Path('/run/managed-source-requests')
    before = requests.read_text().splitlines()
    switched = json.loads(run(*desktop_request_arguments('source.use', id='two'), timeout=195).stdout)
    assert switched['ok'], switched
    wait(lambda: json.loads(Path('/run/mihomo-core/effective/source-manifest.json').read_text())['source_id'] == 'two', 180)
    wait(ready, 90)
    browser_request()
    assert Path('/var/lib/mihomo-source/selected').resolve().name == 'two'
    after = requests.read_text().splitlines()
    assert after[len(before):].count('/two') == after[len(before):].count('/provider-two') == 1
    print('Actual TLS registration, source worker, desktop selection of a registered source and core restart passed')


def revoke():
    state = Path('/run/proxy-mode')
    root = Path('/var/lib/mihomo-source')
    stage = stage_tool()
    settings = json.loads(Path(SETTINGS['stageSettings']).read_text())
    initial = json.loads(run('mihomo-source-admin', 'list').stdout)
    identity = initial['active_source']
    assert identity and identity == initial['selected'], initial
    other, = [item['id'] for item in initial['sources'] if item['id'] != identity]
    active_snapshot = (state / 'authorized-config').read_text()
    core_pid = stage.core_pid(settings)

    run('mihomo-source-admin', 'use', '--select-only', other)
    mismatch = json.loads(run('mihomo-source-admin', 'list').stdout)
    assert (mismatch['selected'], mismatch['active_source']) == (other, identity), mismatch
    inactive = json.loads(run('mihomo-source-admin', 'revoke', other).stdout)
    assert inactive['active_source'] == identity and inactive['upstream_signature'] == 'not-verified', inactive
    assert (root / 'selected').resolve().name == identity
    assert (state / 'authorized-config').read_text() == active_snapshot
    assert stage.core_pid(settings) == core_pid
    browser_request()

    tls = ssl.create_default_context(cafile=str(Path(SETTINGS['tls']) / 'ca.pem'))
    stream = http.client.HTTPSConnection('127.0.0.1', 7897, timeout=6, context=tls)
    stream.set_tunnel('source.fixture.example', 443)
    stream.request('GET', '/echo?before-revoke')
    assert stream.getresponse().read() == b'before-revoke' and stream.sock is not None
    lease = ['nft', '-j', 'list', 'set', 'inet', 'lf_filter', 'b_authorization']
    def lease_elements():
        return next(item['set'] for item in json.loads(run(*lease).stdout)['nftables'] if 'set' in item).get('elem', [])
    assert lease_elements(), 'B must hold kernel authorization before revocation'

    run('systemctl', 'stop', 'mihomo-source-apply.path')
    stage.atomic_record(state / 'source-apply.json', dict(binding=dict(source_id=identity),
        at=time.time()), mode=0o600)
    hold = Path('/run/managed-revocation-hold')
    hold.write_text('/' + identity)
    process = subprocess.Popen(['mihomo-source-admin', 'refresh'], stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    try:
        wait(Path('/run/managed-revocation-fetching').exists, 20)
        revision = next(item['revision'] for item in initial['sources'] if item['id'] == identity)
        active = json.loads(run('mihomo-source-admin', 'revoke', identity, '--revision', revision).stdout)
        assert active['active_source'] is None and active['result'] == 'revoked', active
        assert state_is('blocked') and not lease_elements()
        assert (state / 'intent').read_text().strip() == 'proxy'
        assert all(not (state / name).exists() for name in (
            'authorized-config', 'config-digest', 'source-apply.json', 'source-refresh-pending'))
        assert not (root / 'selected').is_symlink() and not (root / 'sources' / identity).exists()
        assert not (Path(settings['runtime']) / 'effective').exists()
        assert subprocess.run(['systemctl', 'is-active', '--quiet', 'mihomo.service'],
            timeout=5, check=False).returncode != 0
        try:
            stream.request('GET', '/echo?after-revoke')
            reply = stream.getresponse().read()
        except (OSError, http.client.HTTPException):
            pass
        else:
            assert reply != b'after-revoke', 'revoked TLS connection carried application traffic'
        browser_request(False)
    finally:
        hold.unlink(missing_ok=True)
        stream.close()
        output, error = process.communicate(timeout=60)
    assert process.returncode != 0, (output, error)
    assert not (root / 'sources' / identity).exists()

    run('systemctl', 'start', 'mihomo-source-apply.path')
    start = subprocess.run(['systemctl', 'start', 'mihomo.service'], capture_output=True, timeout=45)
    assert start.returncode != 0
    assert observed_core_pid(stage, settings) is None
    assert state_is('blocked') and not lease_elements() and not (state / 'authorized-config').exists()
    status = json.loads(run('mihomo-source-admin', 'list').stdout)
    assert status['selected'] is None and status['active_source'] is None and status['sources'] == [], status
    print('Inactive selection kept the current core. Active revocation cut B, discarded a live fetch and stayed blocked on a subsequent start attempt.')


def revoke_direct():
    state = Path('/run/proxy-mode')
    registration = Path('/run/managed-source-definition.json')
    review = json.loads(run('mihomo-source-admin', 'review', registration).stdout)
    run('mihomo-source-admin', 'register', registration, '--digest', review['digest'], '--previous', 'none')
    status = json.loads(run('mihomo-source-admin', 'list').stdout)
    assert status['selected'] == 'two' and status['active_source'] is None, status
    before = json.loads((state / 'state.json').read_text())
    run('mihomo-source-admin', 'revoke', 'two', '--revision', review['digest'])
    after = json.loads((state / 'state.json').read_text())
    assert before['mode'] == after['mode'] == 'direct'
    assert before['policy_version'] == after['policy_version']
    print('Revoking a selected source in Mode A kept its direct firewall policy.')


if __name__ == '__main__':
    {'source': source, 'setup': setup, 'refresh': refresh, 'recover': recover, 'strict': strict,
     'stream': stream_server, 'switch': switch, 'revoke': revoke, 'revoke-direct': revoke_direct,
     'observer-restart': observer_restart}[sys.argv[1]]()
