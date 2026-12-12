"""Measure one remote path without changing the selected forwarding configuration."""

import fcntl
import http.client
import json
import os
from pathlib import Path
import re
import select
import socket
import subprocess
import time
from urllib.parse import quote, urlencode


DIGEST = re.compile(r'[0-9a-f]{64}')
SETS = {4: 'exit_probe4', 6: 'exit_probe6'}
FLUSH = ''.join(f'flush set inet lf_filter {name}\n' for name in SETS.values())


def load_leases(settings, endpoints):
    tunnel = settings.get('ip_tunnel')
    interfaces = [tunnel['policy']['device']] if tunnel else settings['uplinks']
    leases = {family: set() for family in SETS}
    for family, address, protocol, port in endpoints:
        if family == 6 and not settings['ipv6']:
            continue
        for interface in interfaces:
            leases[family].add(f'{json.dumps(interface)} . {address} . {protocol} . {port}')
    if any(len(values) > 8192 for values in leases.values()):
        raise ValueError('too many fixed-exit transport endpoints')
    return FLUSH + ''.join(f'add element inet lf_filter {SETS[family]} {{ {", ".join(sorted(values))} }}\n'
                           for family, values in leases.items() if values)


def apply(settings, changes):
    subprocess.run([settings['nft'], '-f', '-'], input=changes, text=True, check=True,
                   capture_output=True, timeout=5)


def speed(settings, request, peer, routing):
    directory = Path(settings['state'])
    authorization = routing.module(settings['authorization_tool'], 'speed_authorization')
    generation = request['generation']
    transfer = {key: request[key] for key in ('direction', 'sample')}
    if (not DIGEST.fullmatch(generation) or transfer['direction'] not in ('download', 'upload')
            or transfer['sample'] not in ('batch', 'single')):
        return {'error': 'invalid-request'}
    target = 'rules' if 'name' in request else 'proxy-only'
    disconnect = select.poll()
    disconnect.register(peer, select.POLLIN | select.POLLHUP | select.POLLERR)

    def current():
        return (not disconnect.poll(0) and authorization.speed_binding(directory.parent) == generation
                and routing.view(settings)['routing_applied'] == target)

    if not current():
        return {'error': 'controller-denied'}
    if target == 'proxy-only':
        return measure(settings, request['binding'], request['id'], routing, speed=(transfer, current))
    with (directory / 'exit-probe.lock').open('a') as job:
        try:
            fcntl.flock(job, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return {'error': 'controller-busy'}
        return rules_speed(settings, request['name'], transfer, current)


def rules_speed(settings, name, transfer, current):
    connection = http.client.HTTPConnection('localhost', timeout=2)
    connection.auto_open = False
    try:
        connection.sock = socket.socket(socket.AF_UNIX)
        connection.sock.settimeout(2)
        connection.sock.connect(str(Path(settings['runtime']) / 'core/mihomo.sock'))
        if not current():
            return {'error': 'controller-denied'}
        path = '/proxies/' + quote(name, safe='') + '/speed?' + urlencode(transfer)
        connection.request('GET', path)
        deadline = time.monotonic() + 22
        while not select.select([connection.sock], [], [], .15)[0]:
            if not current():
                return {'error': 'controller-denied'}
            if time.monotonic() >= deadline:
                return {'status': 'timeout'}
        response = connection.getresponse()
        if response.status == 403 or not current():
            return {'error': 'controller-denied'}
        if response.status != 200:
            return {'status': 'failed'}
        return json.loads(response.read(1024))
    finally:
        # Closing the controller request cancels the core's transfer context.
        connection.close()


def measure(settings, binding, identity, routing, *, speed=None):
    if not DIGEST.fullmatch(binding) or (identity is not None and not DIGEST.fullmatch(identity)):
        return {'error': 'invalid-request'}
    directory = Path(settings['state'])
    with (directory / 'exit-probe.lock').open('a') as job:
        try:
            fcntl.flock(job, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return {'error': 'controller-busy'}
        return run_job(settings, directory, binding, identity, routing, speed=speed)


def run_job(settings, directory, binding, identity, routing, *, speed=None):
    cfg = settings['exit_probe']
    authorization = routing.module(settings['authorization_tool'], 'routing_probe_authorization')
    target = 'proxy-only'
    with routing.transition_locks(settings) as source:
        if (not authorization.routing_lease_active(directory.parent, target=target)
                or speed and (identity is None or not speed[1]())):
            return {'error': 'controller-denied'}
        worker, nodes, current = routing.egress_catalog(settings, source)
        if current != binding:
            return {'error': 'egress-selection-changed'}
        if identity is not None:
            selected = worker.select_pinned_egress(nodes, identity)
            if selected is None or worker.node_identity(selected) != identity:
                return {'error': 'egress-selection-changed'}
            nodes = [selected]
        identities = {node['name']: worker.node_identity(node) for node in nodes}
        policy = json.loads(Path(settings['policies'][target]).read_bytes())['lf-private-targets']
        policy['local-dnssec'] = f'127.0.0.1:{settings["real_dns_port"]}'
        leases = load_leases(settings, routing.node_endpoints(nodes))
        apply(settings, leases)

    try:
        command = [cfg['core'], 'lf-probe-exits']
        options = dict(text=True, user=cfg['uid'], group=cfg['gid'], extra_groups=[], cwd='/',
                       env={key: os.environ[key] for key in ('SSL_CERT_FILE', 'SSL_CERT_DIR') if key in os.environ})
        payload = {'nodes': nodes, 'policy': policy}
        if speed:
            transfer, active = speed
            result = fixed_speed(command, options, json.dumps(payload | transfer), active)
        else:
            child = subprocess.run(command, input=json.dumps(payload), capture_output=True,
                                   check=True, timeout=38, **options)
            delays = json.loads(child.stdout)
    finally:
        with routing.transition_locks(settings):
            apply(settings, FLUSH)
    with routing.transition_locks(settings) as source:
        if not authorization.routing_lease_active(directory.parent, target=target):
            return {'error': 'controller-denied'}
        _, _, current = routing.egress_catalog(settings, source)
        if current != binding:
            return {'error': 'egress-selection-changed'}
    if speed:
        return result if active() else {'error': 'controller-denied'}
    return {'binding': binding, 'delays': {node_id: delays.get(name) for name, node_id in identities.items()}}


def fixed_speed(command, options, payload, active):
    if not active():
        return {'error': 'controller-denied'}
    deadline = time.monotonic() + 22
    with subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                          stderr=subprocess.DEVNULL, **options) as child:
        try:
            while active():
                try:
                    output, _ = child.communicate(payload, timeout=.15)
                    return json.loads(output) if child.returncode == 0 else {'status': 'failed'}
                except subprocess.TimeoutExpired:
                    payload = None
                    if time.monotonic() >= deadline:
                        return {'status': 'timeout'}
            return {'error': 'controller-denied'}
        finally:
            if child.poll() is None:
                child.kill()
                child.wait()
