"""Check desktop paths and optionally repair a manual MATCH group within a live B lease."""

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


def desktop_sample(settings, settings_path):
    worker = subprocess.run([settings['setpriv'], '--reuid', str(settings['uid']), '--regid', str(settings['gid']),
                             '--clear-groups', '--inh-caps=-all', '--ambient-caps=-all', '--no-new-privs',
                             settings['python'], __file__, settings_path, '--sample'],
                            capture_output=True, timeout=6, check=True)
    return json.loads(worker.stdout)


def failed_application(checks):
    return (isinstance(checks, dict) and checks.get('system-dns') == 'passed'
            and checks.get('rules-https') == 'failed')


def load_recovery(path):
    spec = importlib.util.spec_from_file_location('desktop_recovery', path)
    health = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(health)
    return health


def repair(settings, binding, previous, sample, authorized, root, *, healthy=False, activity=None):
    """A second failure must refer to the same selector revision, even on a same-name PUT."""
    health = load_recovery(settings['recovery_tool'])
    probe = health.Probe(dict(socket=settings['group_socket'], runtime=str(root / 'proxy-mode'),
                              budget_seconds=12, survey_dns=True, dns_leaf_group=True))
    probe.routing = dict(routing_requested='rules', routing_epoch=binding['routing_epoch'],
                         routing_policy_digest=binding['routing_policy_digest'])
    probe.snapshot = binding['snapshot']
    try:
        choice = probe.application_selection()
        if not choice:
            return None, None
        current, members, selector = choice
        if healthy:
            if authorized():
                result = probe.observe_exit(selector, current)
                if activity is not None and result in ('ready', 'ready-ipv4', *health.EXIT_ISSUES):
                    activity['exit_check'] = result
            return None, None
        stamp = hashlib.sha256(selector['token'].encode()).hexdigest()
        if previous.get('failed_selection') != stamp or not failed_application(previous.get('checks')):
            return stamp, None
        probe.remote_cursor = previous.get('remote_cursor', 0)
        candidate = probe.remote_alternative(current, members, settings['strict_url'], selector)
        if activity is not None:
            for key in ('exit_check', 'alternatives_ok', 'remote_leaf_ok', 'remote_cursor'):
                if key in probe.diagnostics:
                    activity[key] = probe.diagnostics[key]
        if not candidate or not authorized():
            return stamp, None

        def prove():
            result = sample()
            if (isinstance(result, dict) and result.get('rules-https') == 'passed'
                    and result.get('system-dns') == 'passed' and authorized()):
                return result
            return None

        return None, probe.try_leaf(selector, candidate, prove)
    except health.ProbeFailure:
        return None, None


def chain_alert(state, root, view, binding, previous):
    # A successful round may already have replaced last_proxy_health by the
    # next timer tick. Only correlate an alert from this same live chain.
    failure = state.read(root / 'proxy-mode/health-failure.json')
    stage, at = failure.get('failure_stage'), failure.get('at')
    if (stage in ('tun-request-timeout', 'tun-request-response', 'tun-request-transport', 'leaf-unavailable')
            and failure.get('ok') is False and state.fresh(at, time.time(), 30)
            and state.finite_number(previous.get('at')) and at > previous['at']
            and failure.get('chain') == view['chain'] and failure.get('digest') == binding['snapshot']
            and all(failure.get(key) == binding[key] for key in ('boot_id', 'routing_epoch', 'routing_policy_digest'))
            and failure.get('entry_stamp') and failure['entry_stamp'] == view['last_proxy_health'].get('entry_stamp')):
        return stage
    return None


def run(settings, settings_path, state, root=Path('/run')):
    def readiness():
        return state.readiness(root=root, target='proxy', path='core', maximum=settings['max_age'],
                               verification_maximum=settings['verification_max_age'])

    def authority(view=None, *, recover=False):
        if view is None:
            view = readiness()
        if recover and (view.get('chain') or view.get('routing_requested') != 'rules' or view.get('routing_applied') != 'rules'
                        or view.get('routing_phase') != 'ready' or view.get('alarm')
                        or view.get('last_proxy_health', {}).get('ok') is not True):
            return None
        return state.application_probe_binding(root) if view['ready'] else None

    report = root / 'proxy-application-health/status.json'
    initial = readiness()
    binding = authority(initial)
    if binding is None or not has_uplink(settings['ip']):
        return
    try:
        selected = selections(settings)
        previous = state.read(report)
        automatic = settings.get('recovery_tool') and authority(initial, recover=True) == binding
        now = time.clock_gettime(time.CLOCK_BOOTTIME)
        same = previous.get('binding') == binding and previous.get('selections') == selected
        alert = None
        attempts = 1
        if same:
            attempts = previous.get('attempts', 1) + 1
            failed = 'failed' in previous.get('checks', {}).values()
            if not automatic and (not failed or attempts > 3):
                if not initial.get('chain') or state.fresh(previous.get('monotonic_seconds'), now, 60):
                    return
                alert = chain_alert(state, root, initial, binding, previous)
                if not alert:
                    return
                attempts = 1
            else:
                interval = (15 if failed and attempts <= 3 else 60) if automatic else 45
                if state.fresh(previous.get('monotonic_seconds'), now, interval):
                    return

        def take_sample():
            return desktop_sample(settings, settings_path)

        def authorized():
            return authority(recover=True) == binding

        activity = {}
        if same and state.fresh(previous.get('recovered_at'), time.time(), 600):
            activity['recovered_at'] = previous['recovered_at']
        recent = same and state.fresh(previous.get('monotonic_seconds'), now, 120)
        evidence = previous if recent else {}
        strict_switch = initial.get('last_proxy_health', {}).get('remote_recovered_at')
        for attempt in range(2):
            checks = take_sample()
            if authority() != binding or selections(settings) != selected:
                return
            if not automatic or checks.get('system-dns') != 'passed':
                break
            if checks.get('rules-https') == 'passed':
                repair(settings, binding, evidence, take_sample, authorized, root, healthy=True, activity=activity)
                if not authorized() or selections(settings) != selected:
                    return
                break
            if not failed_application(checks):
                break
            stamp, recovered = repair(settings, binding, evidence, take_sample, authorized, root, activity=activity)
            # After strict recovery the same dead node may still serve MATCH.
            # Confirm within this job, keeping both samples and the selector
            # revision check. Do not increase the healthy polling rate.
            if stamp and not attempt and not recent and state.fresh(strict_switch, time.time(), 90):
                evidence = dict(checks=checks, failed_selection=stamp)
                time.sleep(2)
                if not authorized():
                    return
                continue
            if stamp:
                activity['failed_selection'] = stamp
            if recovered:
                checks, selected = recovered, selections(settings)
                activity['recovered_at'] = time.time()
                print('desktop proxy health: switched the default application selector after HTTPS verification')
            if authority() != binding:
                return
            break
        if automatic and ('failed' not in checks.values() or 'failed' not in previous.get('checks', {}).values()):
            attempts = 1
    except (OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError):
        return
    if not isinstance(checks, dict) or not checks or any(
            step not in state.APPLICATION_PROBE_STAGES or value not in ('passed', 'failed', 'not-probed')
            for step, value in checks.items()):
        return
    with tempfile.NamedTemporaryFile(mode='w', dir=report.parent, prefix='.status-', delete=False) as stream:
        path = Path(stream.name)
        json.dump(dict(activity, binding=binding, selections=selected, checks=checks, attempts=attempts, at=time.time(),
                       monotonic_seconds=time.clock_gettime(time.CLOCK_BOOTTIME)), stream)
    try:
        path.chmod(0o644)
        path.replace(report)
    finally:
        path.unlink(missing_ok=True)
    context = f"epoch={binding['routing_epoch']} after={alert} " if alert else ''
    print('desktop proxy health: ' + context + ', '.join(f'{step}={value}' for step, value in sorted(checks.items())))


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
