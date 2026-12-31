"""Two protected exits and independent target observations in the VM."""
from concurrent.futures import ThreadPoolExecutor
import http.client
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import importlib.util
import ipaddress
import os
import json
from pathlib import Path
import runpy
import select
import signal
import shutil
import socket
import ssl
import struct
import subprocess
import sys
import tempfile
import threading
import time

ROOT = Path('/tmp/egress-evidence')
EXITS = {1: ('9.9.9.11', '2606:4700:1111::11'), 2: ('9.9.9.12', '2606:4700:1111::12')}
if Path('/etc/netsec-managed.json').exists() and json.loads(Path('/etc/netsec-managed.json').read_text()).get('chain'):
    EXITS[3] = ('9.9.9.13', '2606:4700:1111::13')
    EXITS[4] = ('9.9.9.14', '2606:4700:1111::14')
    EXITS[5], EXITS[6] = EXITS[2], EXITS[3]
TARGETS = ('203.0.113.10', '2001:db8:ffff::10')
TRACE_TARGETS = ('1.0.0.1', '2606:4700:4700::1001')
BACKUP_TRACE = ('9.9.9.15', '2606:4700:1111::15')
DELAY_PEERS = Path('/run/fixture-exit-delay-peers')
SPEED_PEERS = Path('/run/fixture-exit-speed-peers')


def run(*args, timeout=180, required=True, **kwargs):
    result = subprocess.run(list(map(str, args)), capture_output=True, text=True, timeout=timeout, **kwargs)
    if required:
        assert result.returncode == 0, (args, result.stdout, result.stderr)
    return result


def wait(check, timeout=100):
    until = time.monotonic() + timeout
    while not check():
        assert time.monotonic() < until, 'egress observation deadline'
        time.sleep(.2)


def status():
    return json.loads(run('proxy-status', '--json').stdout)


def core_index():
    return json.loads(run('ip', '-j', 'link', 'show', 'dev', 'Mihomo').stdout)[0]['ifindex']


def api(method, path, body=None, inlet='/run/mihomo-core/core/mihomo.sock'):
    connection = http.client.HTTPConnection('localhost', timeout=8)
    connection.sock = socket.socket(socket.AF_UNIX)
    connection.sock.settimeout(8)
    connection.sock.connect(inlet)
    try:
        connection.request(method, path, json.dumps(body) if body is not None else None,
                           headers={'Content-Type': 'application/json'})
        response = connection.getresponse()
        return response.status, response.read()
    finally:
        connection.close()


def exact(stream, count):
    data = b''
    while len(data) < count:
        part = stream.recv(count - len(data))
        if not part:
            raise EOFError()
        data += part
    return data


def address(stream, kind):
    if kind == 1:
        return socket.inet_ntop(socket.AF_INET, exact(stream, 4))
    if kind == 4:
        return socket.inet_ntop(socket.AF_INET6, exact(stream, 16))
    if kind == 3:
        return exact(stream, exact(stream, 1)[0]).decode()
    raise ValueError('address type')


def header(host, port):
    ip = ipaddress.ip_address(host)
    return bytes([1 if ip.version == 4 else 4]) + ip.packed + struct.pack('!H', port)


def node(number, association_override=None):
    bind_address, port = '1.1.1.1', 18079 + number
    if association_override is None:
        bind_address, port = '127.0.0.1', 19079 + number
        # Reuse the fixture's address-specific exit over a real AEAD outer hop.
        directory = Path(f'/run/netsec-egress-{number}')
        directory.mkdir(exist_ok=True)
        config = directory / 'node.json'
        config.write_text(json.dumps({
            'mode': 'rule', 'log-level': 'info', 'ipv6': True,
            'listeners': [{'name': 'Outer', 'type': 'shadowsocks', 'listen': '1.1.1.1',
                           'port': 18079 + number, 'udp': True, 'cipher': 'aes-128-gcm',
                           'password': 'fixture-aead-key'}],
            'proxies': [{'name': 'Local', 'type': 'socks5', 'server': bind_address,
                         'port': port, 'udp': True}],
            'rules': ['MATCH,Local'],
        }))
        subprocess.Popen([Path('/etc/netsec-core').read_text().strip(), '-d', str(directory), '-f', str(config)])
    udp = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    udp.bind((bind_address, port))
    def relay(packet, peer):
        try:
            if packet[:3] != b'\0\0\0' or Path(f'/tmp/egress-drop-udp-{number}').exists():
                return
            kind = packet[3]
            size = 4 if kind == 1 else 16 if kind == 4 else 0
            assert size, 'node received an unpinned UDP name'
            host = str(ipaddress.ip_address(packet[4:4+size]))
            target_port = struct.unpack('!H', packet[4+size:6+size])[0]
            family = socket.AF_INET if kind == 1 else socket.AF_INET6
            with socket.socket(family, socket.SOCK_DGRAM) as remote:
                remote.settimeout(2)
                remote.bind((EXITS[number][0 if kind == 1 else 1], 0))
                remote.sendto(packet[6+size:], (host, target_port))
                reply, _ = remote.recvfrom(65535)
                udp.sendto(packet[:6+size] + reply, peer)
        except OSError:
            pass
    def packets():
        while True:
            packet, peer = udp.recvfrom(65535)
            threading.Thread(target=relay, args=(packet, peer), daemon=True).start()
    threading.Thread(target=packets, daemon=True).start()
    listener = socket.socket()
    listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    listener.bind((bind_address, port))
    listener.listen()
    def connection(client):
        remote = None
        try:
            client.settimeout(30)
            assert exact(client, 1) == b'\5'
            exact(client, exact(client, 1)[0])
            client.sendall(b'\5\0')
            version, command, _, kind = exact(client, 4)
            host = address(client, kind)
            target_port = struct.unpack('!H', exact(client, 2))[0]
            assert version == 5
            if command == 3:
                bind = (bind_address, port)
                if association_override is not None and association_override.exists():
                    host, bound_port = association_override.read_text().split()
                    bind = (host, int(bound_port))
                client.sendall(b'\5\0\0' + header(*bind))
                while client.recv(1024):
                    pass
                return
            assert command == 1 and kind in (1, 4), 'node received an unpinned TCP name'
            if number == 6 and target_port == 18081:
                # This candidate can reach trace but cannot carry the system exit.
                return
            if 3 in EXITS and number == 2 and host == '203.0.113.53' and target_port in (443, 444):
                if Path('/run/chain-no-doh').exists():
                    time.sleep(6)
                    return
                if target_port == 443 and Path('/run/chain-fallback').exists():
                    return
            family = socket.AF_INET if kind == 1 else socket.AF_INET6
            remote = socket.socket(family, socket.SOCK_STREAM)
            remote.settimeout(5)
            # The spare shares the application address of node 2. Give the
            # observer a separate path so its country can fail independently.
            source = BACKUP_TRACE if number == 5 and host in TRACE_TARGETS else EXITS[number]
            remote.bind((source[0 if kind == 1 else 1], 0))
            # The backup fixture reaches the same local authenticated service.
            backup = 3 in EXITS and host == '203.0.113.53' and target_port == 444
            remote.connect((host, 443 if backup else target_port))
            if 3 in EXITS:
                with Path('/run/chain-hops').open('a') as log:
                    print(number, host, target_port, file=log)
            client.sendall(b'\5\0\0' + header(bind_address, port))
            client.settimeout(None)
            remote.settimeout(None)
            while True:
                for source in select.select([client, remote], [], [], 30)[0]:
                    data = source.recv(65536)
                    if not data:
                        return
                    (remote if source is client else client).sendall(data)
        except (OSError, EOFError, AssertionError):
            pass
        finally:
            client.close()
            if remote:
                remote.close()
    while True:
        client, _ = listener.accept()
        threading.Thread(target=connection, args=(client,), daemon=True).start()


def origin():
    settings = json.loads(Path('/etc/netsec-egress.json').read_text())
    class Handler(BaseHTTPRequestHandler):
        protocol_version = 'HTTP/1.1'

        def do_HEAD(self):
            if self.path != '/delay':
                self.send_error(404)
                return
            with DELAY_PEERS.open('a') as output:
                output.write(self.client_address[0] + '\n')
            self.send_response(204)
            self.end_headers()

        def speed_reply(self, body):
            with SPEED_PEERS.open('a') as output:
                output.write(self.client_address[0] + ' ' + self.command + '\n')
            self.send_response(200)
            self.send_header('Content-Length', str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_POST(self):
            if self.path != '/__up' or self.headers.get('Content-Length') != '524288':
                self.send_error(400)
                return
            body = self.rfile.read(524288)
            if len(body) != 524288 or not any(body):
                self.send_error(400)
                return
            self.speed_reply(b'')

        def do_GET(self):
            if self.path == '/cdn-cgi/trace' and 3 in EXITS:
                assert self.headers['Host'] == 'one.one.one.one'
                peer = self.client_address[0]
                mismatch = (peer in EXITS[4] and Path('/run/chain-wrong-country').exists()
                            or peer in BACKUP_TRACE and Path('/run/chain-wrong-spare').exists())
                country = 'DE' if mismatch else 'JP'
                if peer == EXITS[3][1] and Path('/run/chain-incomplete').exists():
                    country = 'XX'
                if peer == EXITS[2][0] and Path('/run/chain-await-session').exists():
                    # A serial session check could never release this response.
                    until = time.monotonic() + 3
                    while not Path('/run/chain-session-seen').exists():
                        if time.monotonic() >= until:
                            self.send_error(504)
                            return
                        time.sleep(.02)
                # Return addresses in the pinned DB-IP Tokyo and Osaka ranges.
                # No traffic leaves the outside fixture namespace.
                number = 2 if peer in BACKUP_TRACE else next(index for index, pair in EXITS.items() if peer in pair)
                prefixes = ('13.208.0.', '2406:da16::') if number == 2 else ('13.112.0.', '2406:da14::')
                address = prefixes[int(':' in peer)] + str(10 + number)
                if peer == EXITS[4][1] and Path('/run/chain-split-city').exists():
                    address = '2406:da16::14'
                body = f'ip={address}\nloc={country}\n'.encode()
                self.send_response(200)
                self.send_header('Content-Length', str(len(body)))
                self.end_headers()
                self.wfile.write(body)
                return
            if self.path == '/__down?bytes=1048576':
                self.speed_reply(b'x' * 1048576)
                return
            if self.path == '/push':
                self.send_response(200)
                self.send_header('Connection', 'close')
                self.end_headers()
                try:
                    while True:
                        self.wfile.write(json.dumps({'peer': self.client_address[0]}).encode() + b'\n')
                        self.wfile.flush()
                        time.sleep(.1)
                except OSError:
                    return
            body = json.dumps({'peer': self.client_address[0], 'path': self.path}).encode()
            self.send_response(200)
            self.send_header('Content-Length', str(len(body)))
            self.end_headers()
            self.wfile.write(body)
        def log_message(self, *_):
            pass
    def server(family, port, address=None):
        class Server(ThreadingHTTPServer):
            address_family = family
            def server_bind(self):
                if family == socket.AF_INET6:
                    self.socket.setsockopt(socket.IPPROTO_IPV6, socket.IPV6_V6ONLY, 1)
                super().server_bind()
        bind = TARGETS[0] if port == 443 else ('0.0.0.0' if family == socket.AF_INET else '::')
        http = Server((address or bind, port), Handler)
        if port in (443, 18443):
            context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
            context.load_cert_chain(settings['tls'] + '/trusted.pem', settings['tls'] + '/trusted.key')
            http.socket = context.wrap_socket(http.socket, server_side=True)
        http.serve_forever()
    def datagrams(family):
        with socket.socket(family, socket.SOCK_DGRAM) as stream:
            stream.bind((TARGETS[0 if family == socket.AF_INET else 1], 18090))
            while True:
                packet, peer = stream.recvfrom(4096)
                stream.sendto(json.dumps({'peer': peer[0], 'payload': packet.decode()}).encode(), peer)
    if 3 in EXITS:
        for family, address in ((socket.AF_INET, '1.0.0.1'), (socket.AF_INET6, '2606:4700:4700::1001')):
            threading.Thread(target=server, args=(family, 443, address), daemon=True).start()
    if 'speedCommand' in settings:
        threading.Thread(target=server, args=(socket.AF_INET, 443), daemon=True).start()
    for family in (socket.AF_INET, socket.AF_INET6):
        for port in (18090, 18443):
            threading.Thread(target=server, args=(family, port), daemon=True).start()
        threading.Thread(target=datagrams, args=(family,), daemon=True).start()
    threading.Event().wait()


def check_speed(**selector):
    # Exercise the broker's routing subprocess and the real protected exits.
    settings = json.loads(Path('/etc/netsec-egress.json').read_text())
    generation = runpy.run_path(settings['authorization'])['speed_binding']()
    assert generation, 'missing current speed authorization'
    previous = SPEED_PEERS.read_text().splitlines() if SPEED_PEERS.exists() else []
    sender, receiver = socket.socketpair()
    with sender, receiver:
        fd = receiver.fileno()
        for direction, size in (('download', 1 << 20), ('upload', 1 << 19)):
            request = dict(selector, direction=direction, sample='batch', generation=generation)
            response = run(settings['speedCommand'], 'probe-speed', fd, pass_fds=(fd,),
                           input=json.dumps(request), timeout=60)
            value = json.loads(response.stdout)
            assert value.get('status') == 'ok' and value.get('bytes') == size, (direction, value)
            assert value['elapsed_ms'] > 0 and value['setup_ms'] > 0, value
    assert SPEED_PEERS.read_text().splitlines() == previous + [EXITS[2][0] + ' GET', EXITS[2][0] + ' POST']
    print('Download and upload reached the requested secondary exit:', list(selector), flush=True)


def check_candidate_delays(current):
    desktop = runpy.run_path('/etc/netsec-managed.py')['desktop_request_arguments']

    def request(action, **fields):
        return json.loads(run(*desktop(action, **fields), timeout=65).stdout)

    choices = request('egress.list')['result']
    binding = choices['binding']
    candidates = {item['name']: item['id'] for item in choices['nodes']}
    other = candidates['Other']
    active = candidates['Fixture']
    assert current['egress_requested'] == active
    check_speed(id=other, binding=binding)
    invalid = request('egress.delay', binding='0' * 64, id=other)
    assert invalid == {'ok': False, 'error': 'egress-selection-changed'}, invalid
    pid = run('systemctl', 'show', 'mihomo.service', '-p', 'MainPID', '--value').stdout
    single = request('egress.delay', binding=binding, id=other)
    assert single['ok'] and single['result']['binding'] == binding, single
    assert list(single['result']['delays']) == [other] and single['result']['delays'][other] > 0, single
    assert DELAY_PEERS.read_text().splitlines() == [EXITS[2][0]] * 2
    batch = request('egress.delay', binding=binding)
    assert batch['ok'] and batch['result']['binding'] == binding, batch
    delays = batch['result']['delays']
    assert delays.keys() == set(candidates.values()) and all(delay > 0 for delay in delays.values()), batch
    assert sorted(DELAY_PEERS.read_text().splitlines()[2:]) == sorted([EXITS[1][0]] * 2 + [EXITS[2][0]] * 4)
    assert run('systemctl', 'show', 'mihomo.service', '-p', 'MainPID', '--value').stdout == pid
    after = status()
    assert after['ready'] and after['egress_requested'] == active and after['routing_epoch'] == current['routing_epoch'], after
    for family in (4, 6):
        lease = json.loads(run('nft', '-j', 'list', 'set', 'inet', 'lf_filter', f'exit_probe{family}').stdout)
        assert not next(item['set'] for item in lease['nftables'] if 'set' in item).get('elem'), lease
    print('Candidate and batch delay probes reached their own exits with forwarding unchanged and leases removed', flush=True)


def probe(protocol, host):
    family = socket.AF_INET6 if ':' in host else socket.AF_INET
    with socket.socket(family, socket.SOCK_DGRAM if protocol == 'udp' else socket.SOCK_STREAM) as stream:
        stream.settimeout(4)
        stream.connect((host, 18090))
        stream.sendall(b'egress' if protocol == 'udp' else b'GET /native HTTP/1.0\r\nHost: fixture\r\n\r\n')
        result = stream.recv(65535)
        if protocol == 'tcp':
            while part := stream.recv(65535):
                result += part
            result = result.split(b'\r\n\r\n', 1)[1]
        print(result.decode(), flush=True)


def flows():
    def tcp():
        try:
            with socket.create_connection((TARGETS[0], 18090), timeout=5) as stream:
                stream.settimeout(None)
                stream.sendall(b'GET /push HTTP/1.0\r\nHost: fixture\r\n\r\n')
                with stream.makefile('rb') as reader:
                    while reader.readline().strip():
                        pass
                    while packet := reader.readline():
                        with Path('/tmp/egress-old-tcp').open('a') as output:
                            output.write(packet.decode())
        except (ConnectionResetError, BrokenPipeError):
            pass
        finally:
            Path('/tmp/egress-old-tcp-closed').touch()
    threading.Thread(target=tcp, daemon=True).start()
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as stream:
        stream.settimeout(.5)
        stream.connect((TARGETS[0], 18090))
        while True:
            try:
                stream.send(b'flow')
                packet = stream.recv(4096)
                with Path('/tmp/egress-old-udp').open('a') as output:
                    output.write(packet.decode() + '\n')
            except OSError:
                pass
            time.sleep(.1)


def browser():
    item = json.loads(Path('/etc/netsec-egress.json').read_text())
    spec = importlib.util.spec_from_file_location('driver', '/etc/netsec-firefox-driver.py')
    driver = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(driver)
    settings = json.loads(Path(item['browser']['settings']).read_text())
    with tempfile.TemporaryDirectory(prefix='egress-firefox-') as work:
        profile = Path(work) / 'profile'
        profile.mkdir()
        run('certutil', '-N', '--empty-password', '-d', 'sql:' + str(profile))
        run('certutil', '-A', '-n', 'Fixture CA', '-t', 'C,,', '-d', 'sql:' + str(profile), '-i', item['tls'] + '/ca.pem')
        port = 2829
        (profile / 'user.js').write_text(f'user_pref("marionette.port", {port});\n')
        launcher = driver.confined_launcher(item['browser']['package'], settings, work)
        with (Path(work) / 'log').open('w') as log:
            process = subprocess.Popen([str(launcher), '--headless', '--no-remote', '--profile', str(profile),
                '--marionette', '--remote-allow-system-access', 'about:blank'], stdout=log, stderr=log)
            client = None
            try:
                client = driver.Marionette(process, port)
                client.call('WebDriver:NewSession', {'capabilities': {'alwaysMatch': {'acceptInsecureCerts': False}}})
                client.call('WebDriver:Navigate', {'url': 'https://v4.egress.fixture.example:18443/browser'})
                print(client.execute('return document.body.innerText;'), flush=True)
            finally:
                if client:
                    client.socket.close()
                process.terminate()
                try:
                    process.wait(timeout=8)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait()


def check():
    ROOT.mkdir(exist_ok=True)
    evidence = dict(json.loads(Path('/etc/netsec-egress.json').read_text())['identity'], observations=[])
    def save():
        (ROOT / 'observations.json').write_text(json.dumps(evidence, indent=2) + '\n')
    save()
    for address in ('1.1.1.1', '203.0.113.10', '203.0.113.53'):
        run('ip', '-n', 'outside', 'addr', 'del', address + '/32', 'dev', 'peer0')
        run('ip', '-n', 'outside', 'addr', 'add', address + '/32', 'dev', 'lo')
    run('ip', '-n', 'outside', '-6', 'addr', 'add', TARGETS[1] + '/128', 'dev', 'lo', 'nodad')
    for v4, v6 in EXITS.values():
        run('ip', '-n', 'outside', 'addr', 'add', v4 + '/32', 'dev', 'lo')
        run('ip', '-n', 'outside', '-6', 'addr', 'add', v6 + '/128', 'dev', 'lo', 'nodad')
    run('systemctl', 'stop', 'control-node.service')
    for number in (1, 2):
        run('systemd-run', f'--unit=egress-node-{number}', 'ip', 'netns', 'exec', 'outside', sys.executable, __file__, 'node', number)
    run('systemd-run', '--unit=egress-origin', 'ip', 'netns', 'exec', 'outside', sys.executable, __file__, 'origin')
    wait(lambda: run('ip', 'netns', 'exec', 'outside', 'curl', '--noproxy', '*', '-fsS',
                     'http://203.0.113.10:18090/', required=False).returncode == 0)
    wait(lambda: status()['ready'])
    source = Path('/var/lib/mihomo-source/selected').resolve()
    wait(lambda: (source / 'approved/rules/settled.json').exists())
    # Reproduce independent selectors in rules before binding the strict leaf.
    assert api('PUT', '/proxies/Choice', {'name': 'Other'})[0] == 204
    assert api('PUT', '/proxies/lf-remote', {'name': 'Fixture'})[0] == 204
    ordinary = run('curl', '--noproxy', '', '-x', 'http://127.0.0.1:33332', '-fsS',
                   'http://203.0.113.10:18090/rules').stdout
    strict = api('GET', 'http://203.0.113.10:18090/identity', inlet='/run/mihomo-strict/proxy.sock')
    assert json.loads(ordinary)['peer'] == EXITS[2][0], ordinary
    assert strict[0] == 200 and json.loads(strict[1])['peer'] == EXITS[1][0], strict
    evidence['rules_split'] = [EXITS[2][0], EXITS[1][0]]
    check_speed(name='Other')
    assert json.loads(api('GET', '/proxies/lf-remote')[1])['now'] == 'Fixture'
    choices = json.loads(run('proxy-control', 'egress', 'list').stdout)
    assert len(choices) == 3, choices
    catalog = json.loads(run('proxy-control', 'egress', 'desktop-list').stdout)
    assert catalog['nodes'] == choices
    capture_binary = shutil.which('tcpdump')
    assert capture_binary, 'tcpdump missing from the VM package closure'
    core_indexes = {core_index()}
    for label, namespace, interface in (('host', None, 'any'), ('core', None, 'any'), ('remote', 'outside', 'any')):
        command = ['ip', 'netns', 'exec', namespace] if namespace else []
        filename = 'core-all.pcap' if label == 'core' else label + '.pcap'
        run('systemd-run', f'--unit=egress-capture-{label}', *command, capture_binary, '-U', '-n', '-i', interface,
            '-w', ROOT / filename, 'tcp or udp')
    wait(lambda: all((ROOT / name).exists() and (ROOT / name).stat().st_size >= 24
                    for name in ('host.pcap', 'core-all.pcap', 'remote.pcap')), timeout=10)
    for number, name in ((1, 'Fixture'), (2, 'Other'), (1, 'Fixture')):
        print('Checking fixed exit:', name, flush=True)
        choice = next(item for item in choices if item['name'] == name)
        before = status()
        if number == 2:
            run('systemd-run', '--unit=egress-old-flows', '--uid=1000', sys.executable, __file__, 'flows')
            wait(lambda: Path('/tmp/egress-old-tcp').exists() and Path('/tmp/egress-old-udp').exists())
            Path('/run/managed-source-hold').touch()
            with ThreadPoolExecutor(max_workers=2) as pool:
                refresh = pool.submit(run, 'mihomo-source-admin', 'refresh', required=False)
                wait(lambda: Path('/run/managed-source-fetching').exists())
                change = pool.submit(run, 'proxy-control', 'egress', choice['id'])
                wait(lambda: json.loads(Path('/run/proxy-mode/state.json').read_text())['mode'] == 'blocked')
                Path('/run/managed-source-hold').unlink()
                change.result()
                assert refresh.result().returncode != 0, 'an interrupted old-epoch download was published'
            evidence['concurrent_download'] = 'wire request started before exit change; interrupted download refused'
            wait(lambda: Path('/tmp/egress-old-tcp-closed').exists())
            time.sleep(.7)
            offset = Path('/tmp/egress-old-udp').stat().st_size
            time.sleep(1)
            received = Path('/tmp/egress-old-udp').read_text()[offset:]
            assert all(json.loads(line)['peer'] == EXITS[2][0] for line in received.splitlines()), received
            run('systemctl', 'stop', 'egress-old-flows.service')
            evidence['old_flows'] = 'TCP closed; UDP old exit stopped across concurrent source refresh'
        elif before['routing_applied'] == 'rules':
            run('proxy-control', 'desktop-fixed', choice['id'], catalog['binding'],
                env=dict(os.environ, LF_DESKTOP_AUTH_UID='1000'))
        else:
            run('proxy-control', 'egress', choice['id'])
        # The routing transaction finishes before DNS priming publishes ready B.
        # Establish that precondition before testing rejection of a stale choice.
        wait(lambda: status()['ready'])
        current = status()
        if before['routing_applied'] == 'rules':
            pid = run('systemctl', 'show', 'mihomo.service', '-p', 'MainPID', '--value').stdout
            stale = run('proxy-control', 'desktop-egress', choice['id'], catalog['binding'], required=False)
            assert stale.returncode == 65, (stale.stdout, stale.stderr)
            assert run('systemctl', 'show', 'mihomo.service', '-p', 'MainPID', '--value').stdout == pid
            assert status()['ready'] and status()['routing_epoch'] == current['routing_epoch']
            check_candidate_delays(current)
        core_indexes.add(core_index())
        assert current['ready'] and current['egress_requested'] == choice['id'], current
        assert current['egress_epoch'] > before.get('egress_epoch', 0)
        assert api('PUT', '/proxies/lf-remote', {'name': 'Other'})[0] == 403
        assert api('DELETE', '/proxies/lf-remote')[0] == 403
        assert len(json.loads(api('GET', '/proxies')[1])['proxies']['lf-remote']['all']) == 1
        for uid in (1000, 1100, 600001):
            for family, target in enumerate(TARGETS):
                for protocol in ('tcp', 'udp'):
                    reply = run('setpriv', f'--reuid={uid}', '--clear-groups', sys.executable, __file__, 'probe', protocol, target)
                    observation = json.loads(reply.stdout)
                    assert observation['peer'] == EXITS[number][family], (uid, protocol, observation)
                    evidence['observations'].append(dict(uid=uid, protocol=protocol, family=(4, 6)[family],
                        peer=observation['peer'], at=time.time(),
                        snapshot=Path('/run/proxy-mode/config-digest').read_text().strip(),
                        **{key: current[key] for key in
                        ('routing_epoch', 'routing_policy_digest', 'egress_requested', 'egress_epoch')}))
        for host in ('v4.egress.fixture.example', 'v6.egress.fixture.example'):
            reply = run('curl', '--noproxy', '', '-x', 'http://127.0.0.1:33332', '-fsS',
                        '--cacert', json.loads(Path('/etc/netsec-egress.json').read_text())['tls'] + '/ca.pem',
                        f'https://{host}:18443/explicit').stdout
            assert json.loads(reply)['peer'] == EXITS[number][int(host.startswith('v6'))], reply
        response = api('GET', 'http://203.0.113.10:18090/identity', inlet='/run/mihomo-strict/proxy.sock')
        assert response[0] == 200 and json.loads(response[1])['peer'] == EXITS[number][0], response
        # A UDP-only fault does not claim a continuous UDP health guarantee.
        run('ip', 'netns', 'exec', 'outside', 'touch', f'/tmp/egress-drop-udp-{number}')
        failed = run('setpriv', '--reuid=1000', '--clear-groups', sys.executable, __file__, 'probe', 'udp', TARGETS[0], required=False)
        assert failed.returncode and status()['capabilities']['udp'] == 'not-probed'
        run('ip', 'netns', 'exec', 'outside', 'unlink', f'/tmp/egress-drop-udp-{number}')
        evidence.update(boot=Path('/run/proxy-mode/boot-id').read_text().strip(),
                        snapshot=Path('/run/proxy-mode/config-digest').read_text().strip())
        save()
    no_udp = next(item for item in choices if item['name'] == 'NoUDP')
    print('Checking unsupported UDP and Firefox', flush=True)
    run('proxy-control', 'egress', no_udp['id'])
    core_indexes.add(core_index())
    assert status()['capabilities']['udp'] == 'unsupported'
    assert run('setpriv', '--reuid=1000', '--clear-groups', sys.executable, __file__,
               'probe', 'udp', TARGETS[0], required=False).returncode
    run('proxy-control', 'egress', next(item['id'] for item in choices if item['name'] == 'Fixture'))
    core_indexes.add(core_index())
    evidence['unsupported_udp'] = 'unsupported leaf refused datagrams without selecting another node'
    # Use the actual packaged Firefox through its production filesystem sandbox.
    reply = run('setpriv', '--reuid=1000', '--regid=users', '--init-groups', 'env',
        'HOME=/home/lfour', 'XDG_RUNTIME_DIR=/run/user/1000', 'WAYLAND_DISPLAY=wayland-0',
        'DBUS_SESSION_BUS_ADDRESS=unix:path=/run/user/1000/bus', 'PULSE_SERVER=unix:/run/user/1000/pulse/native',
        sys.executable, __file__, 'browser', timeout=90)
    assert json.loads(reply.stdout)['peer'] == EXITS[1][0], reply.stdout
    evidence['firefox_peer'] = EXITS[1][0]
    # Literal ICMP cannot be mistaken for a tunnelled echo.
    for target in TARGETS:
        assert run('setpriv', '--reuid=1000', '--clear-groups', 'ping', '-c', '1', '-W', '1', target, required=False).returncode
    fake = run('dig', '+short', '@127.0.0.1', '-p', '1053', 'v4.egress.fixture.example').stdout.strip()
    assert fake.startswith('198.18.') and run('setpriv', '--reuid=1000', '--clear-groups',
        'ping', '-c', '1', '-W', '1', fake, required=False).returncode
    # Change the physical route while retaining the same approved exit.
    print('Checking dual-stack uplink loss and recovery', flush=True)
    run('ip', 'link', 'add', 'wlo1', 'type', 'veth', 'peer', 'name', 'egress-alt')
    run('ip', 'link', 'set', 'egress-alt', 'netns', 'outside')
    run('ip', 'addr', 'add', '100.68.0.2/24', 'dev', 'wlo1')
    run('ip', '-6', 'addr', 'add', '2001:db8:beef::2/64', 'dev', 'wlo1', 'nodad')
    run('ip', 'link', 'set', 'wlo1', 'up')
    run('ip', '-n', 'outside', 'addr', 'add', '100.68.0.1/24', 'dev', 'egress-alt')
    run('ip', '-n', 'outside', '-6', 'addr', 'add', '2001:db8:beef::1/64', 'dev', 'egress-alt', 'nodad')
    run('ip', '-n', 'outside', 'link', 'set', 'egress-alt', 'up')
    run('ip', 'route', 'add', 'default', 'via', '100.68.0.1', 'dev', 'wlo1', 'metric', '2')
    run('ip', '-6', 'route', 'add', 'default', 'via', '2001:db8:beef::1', 'dev', 'wlo1', 'metric', '2')
    previous_proof = json.loads(Path('/run/proxy-mode/health.json').read_text())['monotonic_seconds']
    run('ip', 'link', 'set', 'ens1', 'down')
    wait(lambda: json.loads(Path('/run/proxy-mode/health.json').read_text()).get('monotonic_seconds', 0) > previous_proof
        and status()['ready'] and run('setpriv', '--reuid=1000', '--clear-groups', sys.executable, __file__,
                                     'probe', 'tcp', TARGETS[0], required=False).returncode == 0)
    reply = run('setpriv', '--reuid=1000', '--clear-groups', sys.executable, __file__, 'probe', 'tcp', TARGETS[0])
    assert json.loads(reply.stdout)['peer'] == EXITS[1][0]
    previous_proof = json.loads(Path('/run/proxy-mode/health.json').read_text())['monotonic_seconds']
    run('ip', 'link', 'set', 'ens1', 'up')
    run('ip', '-6', 'addr', 'replace', '2001:db8:dead::2/64', 'dev', 'ens1', 'nodad')
    run('ip', '-6', 'addr', 'replace', 'fd42:96::2/64', 'dev', 'ens1', 'nodad')
    run('ip', 'route', 'replace', 'default', 'via', '100.67.0.1', 'dev', 'ens1', 'metric', '1')
    run('ip', '-6', 'route', 'replace', 'default', 'via', '2001:db8:dead::1', 'dev', 'ens1', 'metric', '1')
    run('ip', 'route', 'del', 'default', 'via', '100.68.0.1', 'dev', 'wlo1')
    run('ip', '-6', 'route', 'del', 'default', 'via', '2001:db8:beef::1', 'dev', 'wlo1')
    run('ip', 'link', 'del', 'wlo1')
    wait(lambda: json.loads(Path('/run/proxy-mode/health.json').read_text()).get('monotonic_seconds', 0) > previous_proof
        and status()['ready'] and run('setpriv', '--reuid=1000', '--clear-groups', sys.executable, __file__,
                                     'probe', 'tcp', TARGETS[0], required=False).returncode == 0)
    evidence['uplink_switch'] = 'ens1 loss -> wlo1 -> ens1 with unchanged exit identity'
    # Failure of the chosen node cannot activate the other approved node.
    print('Checking selected-node failure without fallback', flush=True)
    run('systemctl', 'stop', 'egress-node-1.service')
    wait(lambda: status()['mode'] == 'blocked', 90)
    run('systemd-run', '--unit=egress-node-1', 'ip', 'netns', 'exec', 'outside', sys.executable, __file__, 'node', 1)
    wait(lambda: status()['ready'])
    evidence['node_failure'] = 'C without fallback; fresh recovery'
    evidence['udp_failure'] = 'request refused; continuous scope remains not-probed'
    evidence['icmp'] = 'IPv4/IPv6 and fake-IP echo refused'
    core_indexes.add(core_index())
    for label in ('host', 'core', 'remote'):
        run('systemctl', 'stop', f'egress-capture-{label}.service')
    # SLL2 preserves interface indexes across veth removal and recreation.
    run(capture_binary, '-nn', '-r', ROOT / 'core-all.pcap', '-w', ROOT / 'core.pcap',
        ' or '.join('ifindex ' + str(index) for index in sorted(core_indexes)))
    assert (ROOT / 'core.pcap').stat().st_size > 24, 'core veth capture is empty'
    evidence['core_ifindexes'] = sorted(core_indexes)
    dns_wire = run(capture_binary, '-nn', '-r', ROOT / 'remote.pcap', 'dst host 203.0.113.53 and dst port 443').stdout
    for v4, _ in EXITS.values():
        assert v4 in dns_wire, ('DNS exit missing', v4, dns_wire)
    evidence['dns_peers'] = [pair[0] for pair in EXITS.values()]
    (ROOT / 'dns-wire.txt').write_text(dns_wire)
    save()
    print('Fixed egress evidence:', json.dumps(evidence), flush=True)
    # Restore the original node service for the remaining routing regressions.
    run('proxy-control', 'routing', 'rules')
    assert api('PUT', '/proxies/Choice', {'name': 'Fixture'})[0] == 204
    assert api('PUT', '/proxies/lf-remote', {'name': 'Fixture'})[0] == 204
    run('systemctl', 'stop', 'egress-node-1.service', 'egress-node-2.service')
    run('systemd-run', '--unit=control-node', 'ip', 'netns', 'exec', 'outside',
        Path('/etc/netsec-core').read_text().strip(), '-d', '/run/netsec-node', '-f', '/run/netsec-node.json')
    wait(lambda: status()['ready'])
    run('proxy-control', 'off')
    before = status()
    assert before['mode'] == 'direct'
    denied = run('setpriv', '--reuid=1000', '--regid=users', '--clear-groups',
                 'mihomo-routing', 'proxy-only', choices[0]['id'], required=False)
    assert denied.returncode and 'proxy-enable-required' in denied.stderr, denied
    after = status()
    assert after['mode'] == 'direct' and after['routing_epoch'] == before['routing_epoch'], after
    run('proxy-control', 'on')
    wait(lambda: status()['ready'])



def guest_report():
    # Run in the test host's core namespace with both real data TAPs.
    # Only the untrusted observer response is replaced with a socket pair.
    from unittest.mock import patch
    settings = json.loads(Path('/etc/netsec-egress.json').read_text())
    topology = json.loads(Path(settings['network']).read_text())
    network = runpy.run_path(topology['microvmNetworkModule'])
    def receive(request):
        client, sender = socket.socketpair()
        with client, sender, patch.object(socket, 'create_connection', return_value=client):
            sender.sendall(json.dumps(dict(ok=True, ready=True, proof_id='guest', until=10**12,
                                           route_ok=True, tun_ok=True, authorization_epoch='guest')).encode())
            sender.shutdown(socket.SHUT_WR)
            return network['observe'](request, 'tun', time.monotonic() + 4)
    assert receive(topology) == {}
    try:
        # Both peers exist, but the entry peer cannot attest the exit data TAP.
        receive(dict(topology, peer='lf-entry'))
    except network['Mismatch']:
        pass
    else:
        raise AssertionError('guest success masked a mismatched host data link')


def check_chain():
    assert status()['isolation_backend'] == 'microvm'
    def group(unit):
        parent = 'untrusted.slice' if unit == 'mihomo-entry' else 'system.slice'
        return Path('/sys/fs/cgroup', parent, unit + '.service')

    def vmm(unit):
        members = (group(unit) / 'cgroup.procs').read_text().split()
        pid, = [int(p) for p in members if b'microvm,accel=kvm' in Path(f'/proc/{p}/cmdline').read_bytes()]
        assert 'CapEff:\t0000000000000000' in Path(f'/proc/{pid}/status').read_text()
        return pid

    # Keep all endpoints within the existing outside namespace.
    for address in ('1.1.1.1', '203.0.113.10', '203.0.113.53'):
        run('ip', '-n', 'outside', 'addr', 'del', address + '/32', 'dev', 'peer0')
        run('ip', '-n', 'outside', 'addr', 'add', address + '/32', 'dev', 'lo')
    run('ip', '-n', 'outside', '-6', 'addr', 'add', TARGETS[1] + '/128', 'dev', 'lo', 'nodad')
    run('systemctl', 'stop', 'control-node.service')
    for v4, v6 in {*EXITS.values(), TRACE_TARGETS, BACKUP_TRACE}:
        run('ip', '-n', 'outside', 'addr', 'add', v4 + '/32', 'dev', 'lo')
        run('ip', '-n', 'outside', '-6', 'addr', 'add', v6 + '/128', 'dev', 'lo', 'nodad')
    for number in EXITS:
        run('systemd-run', f'--unit=chain-node-{number}', 'ip', 'netns', 'exec', 'outside',
            sys.executable, __file__, 'node', number)
    run('systemd-run', '--unit=chain-origin', 'ip', 'netns', 'exec', 'outside', sys.executable, __file__, 'origin')
    wait(lambda: status()['ready'])
    wait(lambda: Path('/var/lib/mihomo-source/selected/approved/rules/settled.json').exists())
    cli = ['setpriv', '--reuid=1000', '--regid=users', '--clear-groups', 'mihomo-routing']
    def catalog():
        return json.loads(run(*cli, '--chain', 'list').stdout)
    def preview(first, last=None, *, expected=None, reject=None, attempts=1, more=None, fixed=False, web=False,
                no_doh=False):
        # Use the root-only worker socket. The web session and generation
        # ticket are checked separately in the desktop tests.
        tools = json.loads(Path('/etc/netsec-egress.json').read_text())
        binding = runpy.run_path(tools['authorization'])['speed_binding']
        wait(binding, 30)
        generation = binding()
        assert generation and generation == binding(public_snapshot=True)
        if fixed:
            choices = json.loads(run('proxy-control', 'egress', 'desktop-list').stdout)
            payload = dict(id=first, generation=generation, binding=choices['binding'], sample='batch')
        else:
            payload = dict(entry=first, generation=generation, binding=catalog()['binding'], sample='batch')
        if last:
            payload['exit'] = last
        if more:
            payload['more'] = more
        def test(direction):
            with socket.socket(socket.AF_UNIX) as sock:
                sock.settimeout(40)
                sock.connect('/run/mihomo-chain-measure.sock')
                sock.sendall(json.dumps(dict(payload, direction=direction)).encode() + b'\n')
                with sock.makefile('rb') as reader:
                    return json.loads(reader.readline(2048))
        result = test('delay')
        if reject:
            assert result.get('error') == reject, result
            return
        if more:
            assert len(result.get('results', [])) == 1 + len(more), result
            assert all(item.get('delay') and item['reason'] == 'ok' for item in result['results']), result
            print('Parallel path measurement passed', len(result['results']), flush=True)
            return
        if no_doh:
            assert not result.get('delay') and result['attempts'] == 2, result
            assert result['primary'] == 'timeout' and result['reason'] in ('timeout', 'transport'), result
            comparison = test('web-delay')
            assert comparison.get('delay') and comparison['reason'] == 'ok', comparison
            assert DELAY_PEERS.read_text().splitlines()[-1] == EXITS[expected][0]
            print('Both DoH sessions failed while the same preview path returned HTTP 204.', flush=True)
            return
        assert result.get('delay') and 0 < result['delay'] <= 4500, (expected, result)
        assert result['attempts'] == attempts and result['reason'] == 'ok', result
        if attempts == 2:
            assert result['primary'] in ('transport', 'timeout'), result
        if web:
            result = test('web-delay')
            assert result.get('delay') and result['reason'] == 'ok', result
            assert DELAY_PEERS.read_text().splitlines()[-1] == EXITS[expected][0]
        elif last and status()['mode'] == 'blocked':
            assert test('web-delay').get('error') == 'controller-denied'
        if expected:
            previous = SPEED_PEERS.read_text().splitlines() if SPEED_PEERS.exists() else []
            for direction, size in (('download', 1 << 20), ('upload', 1 << 19)):
                result = test(direction)
                assert result.get('status') == 'ok' and result.get('bytes') == size, (direction, expected, result)
            assert SPEED_PEERS.read_text().splitlines() == previous + [EXITS[expected][0] + ' GET', EXITS[expected][0] + ' POST']
        print('Path measurement passed', expected, flush=True)

    def change(mode, **request):
        started = time.monotonic()
        run('proxy-control', 'routing', mode, env=dict(os.environ, LF_CHAIN_REQUEST=json.dumps(request)))
        wait(lambda: status()['ready'])
        print('Route ready', mode, request.get('action', 'keep'), round(time.monotonic() - started, 2), flush=True)
    def target(url='http://203.0.113.10:18090/', ok=True):
        result = run('curl', '--noproxy', '', '-x', 'http://127.0.0.1:33332', '-fsS', '--max-time', '6', url,
                     required=ok)
        if ok:
            return json.loads(result.stdout)['peer']
        assert result.returncode != 0, result.stdout

    def watch(result, role=None):
        info = Path('/run/proxy-mode/chain-watch.json')
        data = json.loads(info.read_text()) if info.exists() else {}
        return (data.get('result') == result and data.get('role') == role
                and data.get('routing_epoch') == status()['routing_epoch'])
    desktop = ['setpriv', '--reuid=1000', '--regid=users', '--clear-groups']
    state_tool = json.loads(Path('/etc/netsec-egress.json').read_text())['stateTool']

    def portal_allowed():
        code = "import runpy, sys; print(runpy.run_path(sys.argv[1])['portal_authority']() is not None)"
        return run(*desktop, sys.executable, '-c', code, state_tool).stdout.strip() == 'True'

    def off():
        assert not portal_allowed()
        started = time.monotonic()
        run(*desktop, 'mihomo-off')
        assert status()['mode'] == 'direct'
        for unit in ('mihomo', 'mihomo-entry'):
            procs = group(unit) / 'cgroup.procs'
            assert not procs.exists() or not procs.read_text().strip(), unit
        devices = json.loads(run('ip', '-n', 'lf-mihomo-core', '-j', 'link').stdout)
        assert not any(d['ifname'] == 'lf-chain' or
                       (d['ifname'] == 'lf-data' and 'LOWER_UP' in d['flags']) for d in devices)
        assert not Path('/run/netns/lf-mihomo-entry').exists()
        assert not Path('/run/mihomo-core/chain').exists()
        assert not Path('/run/proxy-mode/chain-entry').exists()
        for name in ('chain-stopping', 'chain-watch.json', 'chain-checks.json', 'chain-fault.json', 'chain-cities.json', 'chain-boundary.json', 'entry-network-owner'):
            assert not (Path('/run/proxy-mode') / name).exists(), name
        assert not run('ip', 'route', 'show', '198.18.0.0/16').stdout
        assert not json.loads(Path('/run/proxy-mode/routing.json').read_text()).get('chain')
        # Use the portal launcher's real Mode A check before relying on DNS.
        wait(portal_allowed)
        run(*desktop, 'curl', '--noproxy', '*', '-fsS', '--max-time', 5, 'http://203.0.113.10/')
        wait(lambda: run('proxy-control', 'status', 'direct', '--check', required=False).returncode == 0)
        run('python3', '/etc/netsec-assurance.py', 'direct')
        assert status()['mode'] == 'direct' and portal_allowed()
        print('Portal ready', round(time.monotonic() - started, 2), flush=True)
        checks = run('journalctl', '-b', '-u', 'nftables-verify', '--no-pager', '-o', 'cat').stdout
        assert 'FAIL: routing outer-transport boundary differs' not in checks

    options = catalog()['nodes']
    assert all(node['location']['city'] == 'Sydney' for node in options), options
    items = {item['name']: item['id'] for item in options}
    entry, second, third = items['Fixture'], items['Other'], items['Identity']
    def desktop_policy(fixed):
        # Exercise the unprivileged socket, including its separate VM bridge.
        front = runpy.run_path('/etc/netsec_desktop.py')['SOCKET']
        def request(method, path, *args):
            return run(*desktop, 'curl', '--noproxy', '*', '--max-time', '4', '--unix-socket', front,
                       '-sS', '-o', '/dev/null', '-w', '%{http_code}', '-X', method, *args,
                       'http://localhost/' + path).stdout
        assert request('GET', 'proxies') == '200'
        assert request('GET', 'connections', '-H', 'X-Forwarded-For: 127.0.0.1') == '403'
        assert request('GET', 'logs') == '403'
        assert request('DELETE', 'connections') == '403'
        assert request('PUT', 'proxies/lf-remote', '-H', 'Content-Type: application/json',
                       '-d', '{"name":"Fixture"}') == ('403' if fixed else '204')
        assert api('GET', '/connections')[0] == 200
        assert run(*desktop, 'test', '-r', '/run/mihomo-core/effective/mihomo.yaml', required=False).returncode

    def preflight(mode, request, expected):
        result = run('proxy-control', 'desktop-chain', mode, required=False,
                     env=dict(os.environ, LF_CHAIN_REQUEST=json.dumps(dict(request, binding='0' * 64))))
        assert result.returncode == expected, (mode, request, result)

    desktop_policy(False)
    assert target() == EXITS[1][0]
    baseline = status()['routing_epoch']
    preflight('rules', dict(action='on', entry=entry, exit=second), 78)
    assert run('proxy-control', 'desktop-fixed', entry, required=False).returncode == 78
    assert run('proxy-control', 'desktop-egress', entry, required=False).returncode == 65
    for pair in ((entry, entry), (second, items['NoUDP'])):
        bad = dict(action='on', entry=pair[0], exit=pair[1])
        assert run('proxy-control', 'routing', 'proxy-only', required=False,
                   env=dict(os.environ, LF_CHAIN_REQUEST=json.dumps(bad))).returncode != 0
        assert status()['routing_epoch'] == baseline and status()['ready']
    rejected = run(*cli, 'rules', '--chain', 'on', second, items['NoUDP'], required=False)
    assert rejected.returncode and 'overlapping-chain-endpoints' in rejected.stderr, rejected.stderr
    assert status()['routing_epoch'] == baseline and status()['ready']
    pair = dict(action='on', entry=entry, exit=second)
    # Only count what reached the physical peer. Inner hops use its loopback.
    outside = ['ip', 'netns', 'exec', 'outside', 'nft']
    # Break the selected Rules node (including its DNS), arm C, then
    # exercise the independent recovery controller through a different leaf.
    tools = json.loads(Path('/etc/netsec-egress.json').read_text())
    assert api('PUT', '/proxies/lf-dns', {'name': 'Fixture'})[0] == 204
    run(*outside, '-f', '-', input="""table inet rules_outage {
chain peer { type filter hook input priority -10; policy accept;
 iifname "peer0" ip daddr 1.1.1.1 tcp dport 18080 reject with tcp reset
}
}
""")
    run(tools['arm'], '--request-proxy')
    wait(lambda: status()['mode'] == 'blocked')
    wait(runpy.run_path(tools['authorization'])['speed_binding'], 45)
    front = runpy.run_path('/etc/netsec_desktop.py')['SOCKET']
    def desktop_probe(endpoint):
        result = run(*desktop, 'curl', '--noproxy', '*', '--max-time', '8', '--unix-socket', front,
                     '-sS', '-w', '\n%{http_code}', 'http://localhost/proxies/Other/' + endpoint)
        data, code = result.stdout.rsplit('\n', 1)
        return int(code), json.loads(data)
    for _ in range(8):
        code, result = desktop_probe('recovery-delay')
        if code != 403:
            break
        time.sleep(.25)
    assert code == 200 and result['delay'] > 0, (code, result)
    assert desktop_probe('delay?timeout=2200&url=https://v4.egress.fixture.example:18443/delay')[0] == 403
    assert desktop_probe('speed?direction=download&sample=batch')[0] == 403
    check_speed(name='Other')
    assert status()['mode'] == 'blocked' and status()['routing_epoch'] == baseline
    assert run(*desktop, 'curl', '--noproxy', '*', '-fsS', '--max-time', 3,
               'http://203.0.113.10/', required=False).returncode
    run(*outside, 'delete', 'table', 'inet', 'rules_outage')
    wait(lambda: status()['ready'])
    assert target() == EXITS[1][0]
    # No fixed single hop has been chosen yet. Leaving the chain for
    # Proxy-only must require a selection and leave the live route intact.
    change('proxy-only', **pair)
    assert run('proxy-control', 'routing', 'proxy-only', required=False,
               env=dict(os.environ, LF_CHAIN_REQUEST=json.dumps({'action': 'off'}))).returncode == 65
    assert status()['ready'] and status()['chain']['exit'] == second
    # Rules can independently select an exit as its DNS node during the
    # concurrent previews. Pin the single hop before starting packet counts.
    run(*cli, 'proxy-only', entry, '--chain', 'off')
    wait(lambda: status()['ready'] and status()['routing_applied'] == 'proxy-only' and not status().get('chain'))
    assert target() == EXITS[1][0]
    baseline = status()['routing_epoch']
    run(*outside, '-f', '-', input="""table inet chain_observe {
chain peer { type filter hook input priority -10; policy accept;
 iifname "peer0" ip daddr 1.1.1.1 tcp dport 18080 counter
 iifname "peer0" ip daddr 1.1.1.1 tcp dport { 18081, 18082, 18085 } counter
}
}
""")
    def physical_counts():
        observe = json.loads(run(*outside, '-j', 'list', 'chain', 'inet', 'chain_observe', 'peer').stdout)
        return [expr['counter']['packets'] for item in observe['nftables'] if 'rule' in item
                for expr in item['rule']['expr'] if 'counter' in expr]

    def check_chain_traffic(before):
        first, exits = physical_counts()
        assert first > before[0] and exits == before[1], (before, first, exits)

    before_chain = physical_counts()
    assert run(*desktop, 'test', '-w', '/run/mihomo-chain-measure.sock', required=False).returncode != 0
    # A broker can disconnect before the worker flushes its answer.
    with socket.socket(socket.AF_UNIX) as cancelled:
        cancelled.connect('/run/mihomo-chain-measure.sock')
        cancelled.sendall(b'{}\n')
    preview(entry, second, expected=2)
    with ThreadPoolExecutor(max_workers=4) as pool:
        attempts = [pool.submit(preview, entry, second, more=[third]) for _ in range(4)]
        for attempt in attempts:
            attempt.result()
    fallback = Path('/run/chain-fallback')
    fallback.touch()
    try:
        preview(entry, second, attempts=2)
        assert '2 203.0.113.53 444' in Path('/run/chain-hops').read_text()
    finally:
        fallback.unlink()
    no_doh = Path('/run/chain-no-doh')
    no_doh.touch()
    try:
        preview(entry, second, expected=2, no_doh=True)
    finally:
        no_doh.unlink()
    assert not run('systemctl', '--failed', '--no-legend', 'list-units', 'mihomo-chain-measure@*').stdout.strip()
    assert target() == EXITS[1][0] and status()['routing_epoch'] == baseline
    incomplete = Path('/run/chain-incomplete')
    incomplete.touch()
    gate = Path('/run/chain-await-session')
    gate.write_text(EXITS[2][0])
    run(*cli, 'proxy-only', '--chain', 'on', entry, second, '--identity-exit', third)
    wait(lambda: status()['ready'])
    wait(lambda: watch('unavailable', 'identity'))
    assert status()['auto_update']['schedule'] == 'paused-chain'
    assert Path('/run/chain-session-seen').exists()
    gate.unlink()
    print('The selected exit reached DoH before its trace completed. Refresh paused on chain.', flush=True)
    lines = run('journalctl', '-b', '-u', 'mihomo-chain-watch', '--no-pager', '-o', 'cat').stdout
    assert 'role=identity ipv4=ok ipv6=invalid-country comparison=incomplete' in lines
    assert not any(address in lines for pair_ips in EXITS.values() for address in pair_ips)
    assert status()['chain_checks']['checks'] == dict(entry='ok', exit='ok', identity='ipv6')
    incomplete.unlink()
    desktop_policy(True)
    # A missing approval must stop before C. A node-only edit proceeds to
    # the ordinary stale catalog check without asking for authorization.
    preflight('rules', dict(action='keep'), 78)
    preflight('proxy-only', dict(action='off'), 78)
    preflight('proxy-only', dict(action='keep', identity='follow'), 78)
    preflight('proxy-only', dict(pair, identity=third), 65)
    assert run('proxy-control', 'desktop-egress', entry, required=False).returncode == 65
    assert run('proxy-control', 'desktop-fixed', entry, required=False).returncode == 65
    preview(second, entry, reject='overlapping-chain-endpoints')
    preview(entry, expected=1, web=True)
    preview(entry, third, expected=3, web=True)
    assert target() == EXITS[2][0]
    assert target('http://[2001:db8:ffff::10]:18090/') == EXITS[2][1]
    for family, address in enumerate(TARGETS):
        reply = run('setpriv', '--reuid=1000', '--clear-groups', sys.executable, __file__, 'probe', 'tcp', address)
        assert json.loads(reply.stdout)['peer'] == EXITS[2][family]
    epoch = status()['routing_epoch']
    change('proxy-only', **pair)
    assert status()['routing_epoch'] == epoch
    for uid, denied in (('mihomo-entry', '/run/mihomo-core/effective/mihomo.yaml'),
                        ('mihomo-core', '/run/proxy-mode/chain-entry/mihomo.yaml'),
                        ('mihomo-core', '/run/mihomo-core/snapshots')):
        assert run('setpriv', '--reuid=' + uid, '--regid=' + uid, '--clear-groups',
                   'test', '-r', denied, required=False).returncode != 0
    for uid in ('mihomo-entry', 'mihomo-core'):
        for path in ('/run/proxy-mode', '/run/proxy-mode/status', '/run/proxy-mode/chain-watch.json'):
            assert Path(path).exists()
            assert run('setpriv', '--reuid=' + uid, '--regid=' + uid, '--clear-groups',
                       'test', '-w', path, required=False).returncode != 0
    assert not Path('/run/mihomo-core/effective/source-data.json').exists()
    entry_pid = run('systemctl', 'show', 'mihomo-entry', '-p', 'MainPID', '--value').stdout.strip()
    assert 'CapEff:\t0000000000000000' in Path(f'/proc/{entry_pid}/status').read_text()
    assert os.stat(f'/proc/{entry_pid}/ns/net').st_ino == os.stat('/run/netns/lf-mihomo-entry').st_ino
    assert vmm('mihomo') != vmm('mihomo-entry') == int(entry_pid)
    assert Path('/var/lib/mihomo-core/microvm.raw').stat().st_mode & 0o777 == 0o600
    for unit in ('mihomo', 'mihomo-entry', 'mihomo-chain-watch'):
        usage = group(unit) / 'memory.current'
        if usage.exists():
            print('Chain memory', unit, usage.read_text().strip(), flush=True)
    # A regular TCP connect here is intercepted by TUN. Force the physical
    # route and require an actual drop at the host boundary for each port.
    def drops():
        rules = json.loads(run('nft', '-j', 'list', 'chain', 'inet', 'lf_routing', 'chain_forward').stdout)
        return sum(expr['counter']['packets'] for item in rules['nftables'] if 'rule' in item
                   for expr in item['rule']['expr'] if 'counter' in expr)
    def denied_endpoint(port):
        before = drops()
        # Inject a prohibited SYN on the unnumbered exit veth.
        run('ip', 'netns', 'exec', 'lf-mihomo-core', sys.executable, '-c', """
import socket, struct, sys
def checksum(buf):
    n = sum(struct.unpack('!' + str(len(buf)//2) + 'H', buf))
    return 65535 - ((n & 65535) + (n >> 16))
ip = bytes.fromhex('4500002800010000400600000afffd0201010101')
ip = ip[:10] + struct.pack('!H', checksum(ip)) + ip[12:]
tcp = struct.pack('!HHIIBBHHH', 30001, int(sys.argv[1]), 1, 0, 80, 2, 8192, 0, 0)
tcp = tcp[:16] + struct.pack('!H', checksum(ip[12:] + bytes.fromhex('00060014') + tcp)) + tcp[18:]
with socket.socket(socket.AF_PACKET, socket.SOCK_RAW) as sock:
    sock.bind(('lf-host', 0))
    sock.send(bytes.fromhex('024c46000001024c460000020800') + ip + tcp)
""", port)
        wait(lambda: drops() > before)
    for port in (18080, 18081, 18082):
        denied_endpoint(port)
    assert '1 1.1.1.1 18081' in Path('/run/chain-hops').read_text()
    assert '2 203.0.113.53 443' in Path('/run/chain-hops').read_text()
    assert '2 203.0.113.10 18090' in Path('/run/chain-hops').read_text()
    assert status()['chain']['identity'] == third
    run(*cli, 'rules', '--chain', 'on', entry, second, '--identity-exit', third,
        '--entry-backup', items['BackupEntry'], '--identity-backup', items['BackupIdentity'])
    wait(lambda: status()['ready'] and status()['routing_applied'] == 'rules')
    assert catalog()['chain']['backups'] == dict(entry=[items['BackupEntry']], identity=[items['BackupIdentity']])
    # Force a verification during the short window a preview lease exists,
    # regardless of whether the periodic verifier overlaps the real transfer.
    routing_tool = json.loads(Path('/etc/netsec-egress.json').read_text())['speedCommand']
    run('nft', '-f', '-', input='add element inet lf_routing preview4 { 1.1.1.1 . 18083 }\n')
    try:
        lease = json.loads(run('nft', '-j', 'list', 'set', 'inet', 'lf_routing', 'preview4').stdout)
        assert next(item['set'] for item in lease['nftables'] if 'set' in item).get('elem'), lease
        check = run(routing_tool, 'check', 'proxy', required=False)
        assert check.returncode == 0, (lease, check.stderr)
    finally:
        run('nft', 'flush', 'set', 'inet', 'lf_routing', 'preview4')
    preview(items['BackupEntry'], second, expected=2)
    assert status()['chain']['entry'] == entry
    for family in (4, 6):
        lease = json.loads(run('nft', '-j', 'list', 'set', 'inet', 'lf_routing', f'preview{family}').stdout)
        assert not next(item['set'] for item in lease['nftables'] if 'set' in item).get('elem'), lease
    for port in (18080, 18081, 18082):
        denied_endpoint(port)
    assert target() == EXITS[2][0]
    assert target('http://domestic.fixture.example:18090/') not in {v[0] for v in EXITS.values()}
    target('http://denied.fixture.example:18090/', ok=False)
    def identity():
        try:
            code, body = api('GET', 'http://domestic.fixture.example:18090/', inlet='/run/mihomo-identity/proxy.sock')
            return json.loads(body)['peer'] if code == 200 else None
        except (OSError, ValueError, http.client.HTTPException):
            return None
    wait(lambda: identity() == EXITS[3][0])
    with ThreadPoolExecutor(max_workers=2) as pool:
        daily = pool.submit(api, 'GET', 'http://domestic.fixture.example:18090/', inlet='/run/mihomo-strict/proxy.sock')
        assert identity() == EXITS[3][0]
        code, body = daily.result()
        assert code == 200 and json.loads(body)['peer'] == EXITS[2][0]
    assert '1 1.1.1.1 18082' in Path('/run/chain-hops').read_text()
    assert '3 203.0.113.53 443' in Path('/run/chain-hops').read_text()
    assert '3 203.0.113.10 18090' in Path('/run/chain-hops').read_text()
    wait(lambda: watch('ready'))
    places = catalog()['observed']
    assert places['entry']['region'] == 'Tokyo' and places['exit']['city'] == 'Osaka', places
    # Split the two listeners across four distinct leaves, including DNS.
    dedicated = items['BackupEntry']
    preflight('rules', dict(action='keep', identity_entry=dedicated), 78)
    run(*cli, '--identity-entry', dedicated, '--entry-backup', 'none')
    wait(lambda: status()['ready'] and status()['chain'].get('identity_entry') == dedicated)
    wait(lambda: watch('ready'))
    preflight('rules', dict(action='keep', identity_entry='follow'), 78)
    hops = Path('/run/chain-hops')
    offset = hops.stat().st_size
    wait(lambda: identity() == EXITS[3][0])
    assert target() == EXITS[2][0]
    fresh = hops.read_text()[offset:]
    assert '4 1.1.1.1 18082' in fresh and '1 1.1.1.1 18081' in fresh, fresh
    assert '1 1.1.1.1 18082' not in fresh and '4 1.1.1.1 18081' not in fresh, fresh
    preview(dedicated, third, expected=3, web=True)
    spare = Path('/run/chain-wrong-spare')
    spare.touch()
    run(*outside, '-f', '-', input="""table inet single_entry_loss {
chain peer { type filter hook input priority -10; policy accept;
 iifname "peer0" ip daddr 1.1.1.1 tcp dport 18083 reject with tcp reset
}
}
""")
    wait(lambda: status().get('identity_ready') is False)
    assert identity() is None
    assert status()['ready'] and target() == EXITS[2][0]
    # The only unreserved candidate reports a conflicting country. It
    # must be tested through a temporary entry slot and then discarded.
    wait(lambda: watch('different', 'identity_entry'))
    assert status()['chain_checks']['checks'] == dict(
        entry='ok', exit='ok', identity_entry='unreachable', identity='upstream')
    assert status()['chain']['identity_entry'] == dedicated and identity() is None
    assert target() == EXITS[2][0]
    run(*outside, 'delete', 'table', 'inet', 'single_entry_loss')
    wait(lambda: identity() == EXITS[3][0])
    print('Independent identity path and isolation passed', flush=True)
    # A successful guest claim cannot grant access or prolong the kernel
    # lease without a fresh host proof, including on the identity inlet.
    grant = Path('/run/proxy-mode/authorization.json')
    run('systemctl', 'freeze', 'proxy-mode.service')
    try:
        lease = json.loads(grant.read_text())
        run('ip', 'netns', 'exec', 'lf-mihomo-core', sys.executable, __file__, 'guest-report')
        wait(lambda: time.clock_gettime(time.CLOCK_BOOTTIME) > lease['until'] + 1, 40)
        assert json.loads(grant.read_text()) == lease
        assert 'elements' not in run('nft', 'list', 'set', 'inet', 'lf_filter', 'b_authorization').stdout
        assert run(*desktop, 'curl', '--noproxy', '', '-x', 'http://127.0.0.1:33332', '-fsS',
                   '--max-time', '3', 'http://203.0.113.10:18090/', required=False).returncode
        assert identity() is None
    finally:
        run('systemctl', 'thaw', 'proxy-mode.service')
    wait(lambda: status()['ready'] and json.loads(grant.read_text())['proof_id'] != lease['proof_id'])
    wait(lambda: identity() == EXITS[3][0])
    assert target() == EXITS[2][0]
    print('Guest claim, host TAP mismatch, lease expiry and regrant passed', flush=True)
    run(*cli, '--identity-entry', 'follow', '--entry-backup', dedicated)
    wait(lambda: status()['ready'] and not status()['chain'].get('identity_entry'))
    wait(lambda: watch('ready'))
    wait(lambda: identity() == EXITS[3][0])
    shared_epoch = status()['routing_epoch']
    run('systemctl', 'stop', 'chain-node-3.service')
    wait(lambda: status().get('identity_ready') is False)
    assert identity() is None
    assert status()['ready'] and target() == EXITS[2][0]
    wait(lambda: status()['ready'] and status()['chain']['identity'] == items['BackupIdentity'], 180)
    assert status()['chain']['anchors']['identity'] == third
    assert status()['chain_fault']['role'] == 'identity' and status()['chain_fault']['node'] == third
    probes = run('journalctl', '-b', '-u', 'mihomo-chain-watch', '--no-pager', '-o', 'cat').stdout
    phase = f'epoch={shared_epoch} phase='
    assert probes.index(phase + 'candidate role=identity ') < probes.index(phase + 'reserve role=identity ')
    wait(lambda: identity() == EXITS[3][0])
    assert '1 1.1.1.1 18085' in Path('/run/chain-hops').read_text()
    assert status()['chain']['entry'] == entry and status()['chain']['exit'] == second
    assert target() == EXITS[2][0]
    change('proxy-only', identity='follow')
    wait(lambda: identity() == EXITS[2][0])
    run('systemctl', 'stop', 'mihomo-entry.service')
    wait(lambda: status()['mode'] == 'blocked')
    target(ok=False)
    check_chain_traffic(before_chain)
    run(*cli, 'rules', '--chain', 'off')
    wait(lambda: status()['ready'] and status()['routing_applied'] == 'rules' and not status().get('chain'))
    assert not Path('/run/netns/lf-mihomo-entry').exists()
    assert target() == EXITS[1][0]
    # Plain Rules may use Other as its independent lf-dns leaf. Count
    # every physical packet during each chain, excluding this single hop.
    assert api('PUT', '/proxies/lf-dns', {'name': 'Fixture'})[0] == 204
    before_chain = physical_counts()
    change('proxy-only', **pair)
    # This time the explicit single-hop choice must be remembered.
    assert catalog()['single_egress'] == entry
    run(*cli, 'proxy-only', '--chain', 'off')
    wait(lambda: status()['ready'] and status()['routing_applied'] == 'proxy-only' and not status().get('chain'))
    desktop_policy(True)
    assert run('proxy-control', 'desktop-fixed', second, '0' * 64, required=False).returncode == 65
    assert target() == EXITS[1][0]
    assert not Path('/run/netns/lf-mihomo-entry').exists() and not Path('/run/proxy-mode/chain-entry').exists()
    check_chain_traffic(before_chain)
    run('systemctl', 'stop', 'mihomo.service')
    wait(lambda: status()['mode'] == 'blocked')
    preview(second, expected=2, fixed=True)
    assert status()['mode'] == 'blocked'
    target(ok=False)
    change('proxy-only', **pair, entry_backup=[items['BackupEntry']])
    wait(lambda: watch('ready'))
    Path('/run/chain-split-city').touch()
    wrong = Path('/run/chain-wrong-country')
    wrong.touch()
    run('systemctl', 'stop', 'chain-node-1.service')
    target(ok=False)
    wait(lambda: status()['mode'] == 'blocked')
    wait(lambda: 'phase=reserve role=entry ipv4=ok ipv6=ok comparison=ipv4+ipv6+country' in
         run('journalctl', '-b', '-u', 'mihomo-chain-watch', '--no-pager', '-o', 'cat').stdout, 180)
    assert status()['chain']['entry'] == entry
    target(ok=False)
    preview(items['BackupEntry'], second, expected=2)
    assert status()['mode'] == 'blocked' and status()['chain']['entry'] == entry
    target(ok=False)
    wrong.unlink()
    backup = items['BackupEntry']
    wait(lambda: status()['ready'] and status()['chain']['entry'] == backup, 180)
    assert status()['chain']['anchors']['entry'] == entry
    assert status()['chain_fault']['role'] == 'entry' and status()['chain_fault']['node'] == entry
    assert target() == EXITS[2][0]
    assert '4 1.1.1.1 18081' in Path('/run/chain-hops').read_text()
    wait(lambda: watch('ready'))
    checks = status()['chain_checks']
    assert checks['checks'] == dict(entry='ok', exit='ok') and checks['city_issues'] == dict(entry='family-mismatch'), checks
    assert status()['chain_recovery']['result'] == 'ready'
    # The entry has different IPv4 and IPv6 cities. Recovery must still
    # compare a new exit through that entry, then reconfirm both roles in C.
    spare.unlink()
    run('systemctl', 'stop', 'chain-node-2.service')
    target(ok=False)
    wait(lambda: status()['mode'] == 'blocked')
    wait(lambda: status()['ready'] and status()['chain']['exit'] == items['BackupExit'], 180)
    assert target() == EXITS[2][0]
    assert '4 1.1.1.1 18084' in Path('/run/chain-hops').read_text()
    assert status()['chain_fault']['role'] == 'exit' and status()['chain_fault']['node'] == second
    # Freeze both nested VMMs inside this test OS. Off must not require
    # a guest acknowledgement or a responsive virtual controller.
    os.kill(vmm('mihomo-entry'), signal.SIGSTOP)
    os.kill(vmm('mihomo'), signal.SIGSTOP)
    off()
    wrong.touch()
    change('proxy-only', action='on', entry=backup, exit=items['BackupExit'])
    wait(lambda: watch('unknown-city', 'entry'))
    recovery = status()['chain_recovery']
    assert recovery['next_retry'] - recovery['at'] == 30, recovery
    assert status()['chain_checks']['city_issues'] == dict(entry='country-mismatch')
    assert status()['ready'] and target() == EXITS[2][0]
    # No safe automatic promotion is possible without a city baseline.
    # A stalled pair must still be recoverable in place, entirely in C.
    epoch = status()['routing_epoch']
    original = vmm('mihomo')
    run('systemctl', 'stop', 'chain-node-4.service')
    wait(lambda: status()['mode'] == 'blocked')
    wait(lambda: 'retry current route in C ' + str(epoch) in
         run('journalctl', '-b', '-u', 'mihomo-chain-watch', '--no-pager', '-o', 'cat').stdout, 155)
    wait(lambda: run('systemctl', 'is-active', 'mihomo.service', required=False).returncode == 0
         and vmm('mihomo') != original)
    assert status()['mode'] == 'blocked' and status()['chain']['entry'] == backup
    target(ok=False)
    # Wait for the new guest's failure streak to reach the same threshold.
    # The previous restart must continue to enforce the cooldown.
    retry = Path('/run/proxy-mode/last-guest-retry.json')
    started = json.loads(retry.read_text())['at']
    def still_blocked():
        health = Path('/run/proxy-mode/health.json')
        result = json.loads(health.read_text()) if health.exists() else {}
        return (result.get('monotonic_seconds', 0) > started and result.get('failure_streak', 0) >= 5
                and result.get('failure_stage') in ('leaf-unavailable', 'validator-dns'))
    wait(still_blocked, 155)
    assert json.loads(retry.read_text())['at'] == started and status()['mode'] == 'blocked'
    target(ok=False)
    wrong.unlink()
    run('systemd-run', '--unit=chain-node-4-recovered', 'ip', 'netns', 'exec', 'outside',
        sys.executable, __file__, 'node', 4)
    wait(lambda: status()['ready'])
    assert status()['routing_epoch'] == epoch and target() == EXITS[2][0]
    print('In-place recovery without a city baseline passed', flush=True)
    run('systemctl', 'stop', 'mihomo.service')
    wait(lambda: status()['mode'] == 'blocked')
    target(ok=False)
    off()
    print('chain TCP, role isolation, DNS, direct and denied routes, identity, failure and rollback passed')


if __name__ == '__main__':
    {'check': check, 'chain': check_chain, 'guest-report': guest_report, 'node': lambda: node(int(sys.argv[2])), 'origin': origin,
     'probe': lambda: probe(*sys.argv[2:]), 'browser': browser, 'flows': flows}[sys.argv[1]]()
