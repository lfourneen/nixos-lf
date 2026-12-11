"""Observe the ordinary desktop and strict-browser paths without granting B."""

from concurrent.futures import ThreadPoolExecutor
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import socket
import ssl
import subprocess
import sys
import tempfile
import time
from urllib.parse import urlsplit


def read_through(stream, marker, deadline, limit):
    response = bytearray()
    while marker not in response and len(response) < limit:
        stream.settimeout(time_left(deadline))
        chunk = stream.recv(min(1024, limit - len(response)))
        if not chunk:
            break
        response.extend(chunk)
    if marker not in response:
        raise ValueError('incomplete HTTP response')
    return response


def time_left(deadline):
    remaining = deadline - time.monotonic()
    if remaining <= 0:
        raise TimeoutError
    return remaining


def strict_https(socket_path, url):
    """Open HTTP CONNECT over the Unix relay, then verify TLS to the target."""
    target = urlsplit(url)
    host, port = target.hostname, target.port or 443
    authority = f'[{host}]:{port}' if ':' in host else f'{host}:{port}'
    stage = 'strict-connect'
    result = dict.fromkeys(('strict-connect', 'strict-https'), 'not-probed')
    deadline = time.monotonic() + 4
    try:
        with socket.socket(socket.AF_UNIX) as local:
            local.settimeout(time_left(deadline))
            local.connect(socket_path)
            local.settimeout(time_left(deadline))
            local.sendall(f'CONNECT {authority} HTTP/1.1\r\nHost: {authority}\r\n\r\n'.encode('ascii'))
            reply = read_through(local, b'\r\n\r\n', deadline, 16384).split(b'\r\n', 1)[0].split()
            if len(reply) < 2 or not reply[0].startswith(b'HTTP/') or reply[1] != b'200':
                raise ValueError('CONNECT refused')
            result[stage] = 'passed'
            stage = 'strict-https'
            context = ssl.create_default_context()
            local.settimeout(time_left(deadline))
            with context.wrap_socket(local, server_hostname=host) as tls:
                path = target.path or '/'
                if target.query:
                    path += '?' + target.query
                tls.settimeout(time_left(deadline))
                tls.sendall(f'GET {path} HTTP/1.1\r\nHost: {authority}\r\nConnection: close\r\n\r\n'.encode('ascii'))
                reply = read_through(tls, b'\r\n', deadline, 1024).split(b'\r\n', 1)[0].split()
                result[stage] = 'passed' if len(reply) >= 2 and reply[0].startswith(b'HTTP/') \
                    and reply[1] in (b'200', b'204') else 'failed'
    except (OSError, ValueError):
        result[stage] = 'failed'
    return result


def measure(argv, timeout, *, codes=()):
    try:
        result = subprocess.run(argv, capture_output=True, text=True, timeout=timeout, check=False)
        return 'passed' if result.returncode == 0 and (not codes or result.stdout.strip() in codes) else 'failed'
    except (OSError, subprocess.TimeoutExpired):
        return 'failed'


def sample(settings):
    with ThreadPoolExecutor(max_workers=3) as workers:
        dns = workers.submit(measure, [settings['getent'], 'ahosts', settings['host']], 4)
        http = workers.submit(measure, [settings['curl'], '--noproxy', '*', '--proto', '=https',
                              '--max-time', '4', '-sS', '-o', '/dev/null', '-w', '%{http_code}',
                              settings['url']], 5, codes=('200', '204'))
        strict = strict_https(settings['strict_socket'], settings['strict_url']) if settings['strict_socket'] else {}
        return {'system-dns': dns.result(), 'rules-https': http.result(), **strict}


def selections(settings):
    raw = subprocess.run([settings['curl'], '--noproxy', '*', '--unix-socket', settings['group_socket'],
                         '--max-time', '2', '--max-filesize', '1048576', '-fsS', 'http://localhost/group'],
                         capture_output=True, timeout=3, check=True).stdout
    rows = json.loads(raw)['proxies']
    values = sorted((item['name'], item['now']) for item in rows if isinstance(item, dict)
                    and isinstance(item.get('name'), str) and isinstance(item.get('now'), str))
    return hashlib.sha256(json.dumps(values).encode()).hexdigest()


def has_uplink(ip):
    # Proxy and guest policy tables can retain defaults after the uplink drops.
    for family in ('-4', '-6'):
        try:
            result = subprocess.run([ip, '-j', family, 'route', 'show', 'table', 'main', 'type', 'unicast', 'default'],
                                    capture_output=True, timeout=1, check=True)
            routes = json.loads(result.stdout)
        except (OSError, ValueError, subprocess.SubprocessError):
            continue
        if isinstance(routes, list) and any(isinstance(route, dict) and 'linkdown' not in route.get('flags', ())
                                            for route in routes):
            return True
    return False


def run(settings, settings_path, state, root=Path('/run')):
    def authority():
        view = state.readiness(root=root, target='proxy', path='core', maximum=settings['max_age'],
                               verification_maximum=settings['verification_max_age'])
        return state.application_probe_binding(root) if view['ready'] else None

    report = root / 'proxy-application-health/status.json'
    binding = authority()
    if binding is None or not has_uplink(settings['ip']):
        return
    try:
        selected = selections(settings)
        previous = state.read(report)
        attempts = 1
        if previous.get('binding') == binding and previous.get('selections') == selected:
            attempts = previous.get('attempts', 1) + 1
            if ('failed' not in previous.get('checks', {}).values() or attempts > 3
                    or state.fresh(previous.get('monotonic_seconds'), time.clock_gettime(time.CLOCK_BOOTTIME), 45)):
                return
        worker = subprocess.run([settings['setpriv'], '--reuid', str(settings['uid']), '--regid', str(settings['gid']),
                                 '--clear-groups', '--inh-caps=-all', '--ambient-caps=-all', '--no-new-privs',
                                 settings['python'], __file__, settings_path, '--sample'],
                                capture_output=True, timeout=6, check=True)
        checks = json.loads(worker.stdout)
        if authority() != binding or selections(settings) != selected:
            return
    except (OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError):
        return
    if not isinstance(checks, dict) or not checks or any(
            step not in state.APPLICATION_PROBE_STAGES or value not in ('passed', 'failed', 'not-probed')
            for step, value in checks.items()):
        return
    with tempfile.NamedTemporaryFile(mode='w', dir=report.parent, prefix='.status-', delete=False) as stream:
        path = Path(stream.name)
        json.dump(dict(binding=binding, selections=selected, checks=checks, attempts=attempts, at=time.time(),
                       monotonic_seconds=time.clock_gettime(time.CLOCK_BOOTTIME)), stream)
    try:
        path.chmod(0o644)
        path.replace(report)
    finally:
        path.unlink(missing_ok=True)
    print('desktop proxy health: ' + ', '.join(f'{step}={value}' for step, value in sorted(checks.items())))


def main():
    path = sys.argv[1]
    settings = json.loads(Path(path).read_text())
    if sys.argv[2:] == ['--sample']:
        print(json.dumps(sample(settings)))
        return
    spec = importlib.util.spec_from_file_location('network_state', settings['state_tool'])
    state = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(state)
    if sys.argv[2:] == ['--manual']:
        if os.geteuid() != settings['uid']:
            print('Run application checks as the desktop user.', file=sys.stderr)
            return 1
        ready = state.readiness(target='proxy', path='core', maximum=settings['max_age'],
                                verification_maximum=settings['verification_max_age'])
        binding = state.application_probe_binding()
        if not ready['ready'] or binding is None:
            print('Application checks require ready Mode B.', file=sys.stderr)
            return 1
        checks = sample(settings)
        if state.application_probe_binding() != binding:
            print('Proxy policy changed during the application checks.', file=sys.stderr)
            return 1
        print(json.dumps(checks))
        return int('failed' in checks.values())
    run(settings, path, state)


if __name__ == '__main__':
    raise SystemExit(main())
