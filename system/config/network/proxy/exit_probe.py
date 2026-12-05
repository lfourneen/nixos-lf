"""Run latency tests without changing the selected forwarding configuration."""

import fcntl
import json
import os
from pathlib import Path
import re
import subprocess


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


def measure(settings, binding, identity, routing):
    if not DIGEST.fullmatch(binding) or (identity is not None and not DIGEST.fullmatch(identity)):
        return {'error': 'invalid-request'}
    directory = Path(settings['state'])
    with (directory / 'exit-probe.lock').open('a') as job:
        try:
            fcntl.flock(job, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return {'error': 'controller-busy'}
        return run_job(settings, directory, binding, identity, routing)


def run_job(settings, directory, binding, identity, routing):
    cfg = settings['exit_probe']
    authorization = routing.module(settings['authorization_tool'], 'routing_probe_authorization')
    target = 'proxy-only'
    with routing.transition_locks(settings) as source:
        if not authorization.routing_lease_active(directory.parent, target=target):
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
        result = subprocess.run([cfg['core'], 'lf-probe-exits'],
            input=json.dumps({'nodes': nodes, 'policy': policy}), text=True,
            capture_output=True, check=True, timeout=38, user=cfg['uid'], group=cfg['gid'],
            extra_groups=[], cwd='/', env={key: os.environ[key] for key in ('SSL_CERT_FILE', 'SSL_CERT_DIR') if key in os.environ})
        delays = json.loads(result.stdout)
    finally:
        with routing.transition_locks(settings):
            apply(settings, FLUSH)
    with routing.transition_locks(settings) as source:
        if not authorization.routing_lease_active(directory.parent, target=target):
            return {'error': 'controller-denied'}
        _, _, current = routing.egress_catalog(settings, source)
        if current != binding:
            return {'error': 'egress-selection-changed'}
    return {'binding': binding, 'delays': {node_id: delays.get(name) for name, node_id in identities.items()}}
