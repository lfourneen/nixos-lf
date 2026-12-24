"""Measure one remote path without changing the selected forwarding configuration."""

from contextlib import ExitStack, contextmanager
import fcntl
import http.client
import ipaddress
import json
import os
from pathlib import Path
import re
import select
import socket
import subprocess
import sys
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


def preview_nodes(routing, record, catalog, request):
    public, nodes = catalog[:2]
    if public['binding'] != request['binding']:
        raise ValueError('chain-catalog-changed')
    entry, exit_node = nodes.get(request['entry']), nodes.get(request.get('exit'))
    if not entry or ('exit' in request and not exit_node):
        raise ValueError('chain-node-unavailable')
    # An exit (including its aliases and reserves) must never see the
    # physical address just because it was picked as a test entry.
    selected = record.get('chain') or {}
    protected = [exit_node] if exit_node else []
    for role in ('exit', 'identity'):
        if selected.get(role):
            protected.append(nodes[selected[role]])
            if role in selected.get('anchors', {}):
                protected.append(nodes[selected['anchors'][role]])
            protected.extend(nodes[key] for key in selected.get('backups', {}).get(role, []))
    peers = routing.chain_peers(entry)
    if not peers or any(peers.intersection(routing.chain_peers(node)) for node in protected):
        raise ValueError('overlapping-chain-endpoints')
    return entry, exit_node


def chain_measurement(settings, request, peer, routing):
    """One explicit path per paired session request. Never change the running selection."""
    fields = {'entry', 'binding', 'generation', 'direction', 'sample'}
    if (not isinstance(request, dict) or not fields <= request.keys() <= fields | {'exit'}
            or any(not isinstance(request[k], str) or not DIGEST.fullmatch(request[k])
                   for k in request.keys() - {'direction', 'sample'})
            or request['sample'] != 'batch' or request['direction'] not in ('delay', 'download', 'upload')):
        return {'error': 'invalid-request'}
    state = Path(settings['state'])
    auth = routing.module(settings['authorization_tool'], 'preview_authorization')
    chain = routing.chain_tool(settings)
    poll = select.poll()
    poll.register(peer, select.POLLIN | select.POLLHUP | select.POLLERR)

    def active():
        return not poll.poll(0) and auth.speed_binding(state.parent) == request['generation']

    if settings.get('ip_tunnel') or not active():
        return {'error': 'controller-denied'}
    with (state / 'exit-probe.lock').open('a') as job, ExitStack() as cleanup:
        try:
            fcntl.flock(job, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return {'error': 'controller-busy'}
        with routing.transition_locks(settings) as source:
            record = routing.binding(settings)
            if not active():
                return {'error': 'controller-denied'}
            catalog = chain.catalog(routing, settings, source, record)
            try:
                entry, exit_node = preview_nodes(routing, record, catalog, request)
            except ValueError as error:
                if str(error) in ('chain-catalog-changed', 'chain-node-unavailable', 'overlapping-chain-endpoints'):
                    return {'error': str(error)}
                raise
            linked = bool(record.get('chain'))
            if linked and request['entry'] != record['chain']['entry']:
                watch = routing.module(settings['chain']['watch'], 'preview_lease')
                cleanup.enter_context(watch.trial(routing, settings, chain, entry, preview=True))
            elif not linked:
                first = chain.leaf(entry, 'lf-entry')
                apply(settings, load_leases(settings, [(ipaddress.ip_address(first['server']).version,
                                                      first['server'], 'tcp', first['port'])]))
                cleanup.callback(apply, settings, FLUSH)
        # Do not hold any transition lock while waiting on the network.
        result = measure_path(settings, routing, chain, linked, entry, exit_node, request['direction'], active)
        if not active():
            return {'error': 'controller-denied'}
        if request['direction'] == 'delay' and 'error' not in result:
            return delay_report(result, bool(exit_node))
        return result


def delay_report(result, paired):
    # Never forward raw adapter errors, peer addresses or URLs.
    attempts = result.get('attempts')
    attempts = attempts if type(attempts) is int and attempts in (1, 2) else 0
    delay = result.get('delay')
    if type(delay) is not int or not 0 < delay <= 60000 or not attempts:
        delay = None
    reason = 'ok' if delay else result.get('reason', result.get('status'))
    if reason not in ('timeout', 'transport', 'tls-certificate', 'policy') and not delay:
        reason = 'failed'
    path = 'pair' if paired else 'entry'
    print(f'chain delay path={path} attempts={attempts} result={reason}', file=sys.stderr)
    return dict(delay=delay, attempts=attempts, reason=reason)


def measure_path(settings, routing, chain, linked, entry, exit_node, direction, active):
    probe, cfg = settings['exit_probe'], settings['chain']
    policy = routing.read(settings['policies']['chain-proxy-only'])['lf-private-targets']
    base = dict(text=True, cwd='/', extra_groups=[],
                env={'SSL_CERT_FILE': '/etc/ssl/certs/ca-certificates.crt', 'SKIP_SYSTEM_IPV6_CHECK': '1'})
    host = dict(base, user=probe['uid'], group=probe['gid'])
    command = [probe['core'], 'lf-probe-exits']
    credentials = [f'--setgid={probe["gid"]}', f'--setuid={probe["uid"]}']
    def inside(namespace):
        return [cfg['nsenter'], '--net=/run/netns/' + namespace, *credentials, *command]

    payload = dict(hop=True, policy=policy, direction=direction)
    if direction == 'delay':
        payload['resolvers'] = list(dict.fromkeys(cfg['resolvers']))[:2]
    else:
        # The host gateway is strict-mode only. Both policies have the
        # managed validator in the core namespace, independent of the draft.
        resolver = inside(settings['topology']['namespace'])
        answer = fixed_speed(resolver, base, dict(payload, direction='resolve-speed'), active)
        if not isinstance(answer, str):
            return {'status': 'failed', 'reason': 'connect'}
        payload['speed_peer'] = str(ipaddress.ip_address(answer))
    outer = inside(chain.NS) if linked else command
    options = base if linked else host
    first = dict(payload, nodes=[chain.leaf(entry, 'lf-entry')])
    if not exit_node:
        return fixed_speed(outer, options, first, active)
    if not active():
        return {'error': 'controller-denied'}
    # Even before activation, the second adapter has no physical interface.
    inner = (inside(settings['topology']['namespace']) if linked else
             [cfg['unshare'], '--net', *credentials, *command])
    # One single-use channel per possible TLS session. Only a consumed
    # channel dials the pinned exit, including on a fallback attempt.
    with ExitStack() as stack:
        outside, inside_fds = [], []
        for _ in range(len(payload['resolvers']) if direction == 'delay' else 1):
            left, right = socket.socketpair()
            outside.append(stack.enter_context(left))
            inside_fds.append(stack.enter_context(right).fileno())
        first.update(target=chain.endpoint(exit_node), streams=[item.fileno() for item in outside])
        with speed_child(outer, options, first, output=subprocess.DEVNULL) as (relay, data):
            for item in outside:
                item.close()
            relay.stdin.write(data)
            relay.stdin.close()
            second = dict(payload, nodes=[chain.leaf(exit_node, 'lf-chain-observer')], streams=inside_fds)
            return fixed_speed(inner, base, second, active)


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

    if not current() or routing.view(settings).get('chain'):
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
        if (routing.view(settings).get('chain') or not authorization.routing_lease_active(directory.parent, target=target)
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
            result = fixed_speed(command, options, payload | transfer, active)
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


@contextmanager
def speed_child(command, options, payload, *, output=subprocess.PIPE):
    # Helpers drop to a separate uid. Close a private pipe on completion,
    # revocation or coordinator exit instead of requiring CAP_KILL.
    read, write = os.pipe()
    with os.fdopen(read, 'rb'), os.fdopen(write, 'wb') as stop:
        data = json.dumps(dict(payload, cancel_fd=read))
        with subprocess.Popen(command, stdin=subprocess.PIPE, stdout=output, stderr=subprocess.DEVNULL,
                              pass_fds=(read, *payload.get('streams', ())), **options) as child:
            try:
                yield child, data
            finally:
                stop.close()


def fixed_speed(command, options, payload, active):
    if not active():
        return {'error': 'controller-denied'}
    deadline = time.monotonic() + 22
    with speed_child(command, options, payload) as (child, data):
        while active():
            try:
                output, _ = child.communicate(data, timeout=.15)
                return json.loads(output) if child.returncode == 0 else {'status': 'failed'}
            except subprocess.TimeoutExpired:
                data = None
                if time.monotonic() >= deadline:
                    return {'status': 'timeout'}
        return {'error': 'controller-denied'}
