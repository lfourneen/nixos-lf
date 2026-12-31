"""Measure one remote path without changing the selected forwarding configuration."""

from contextlib import ExitStack, contextmanager
import fcntl
import hashlib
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


def preview_lease(settings, chain, linked, blocked, endpoints, cleanup):
    """Reference count exact tuples across workers. Never flush another job's set."""
    if not endpoints:
        return
    state = Path(settings['state'])
    tunnel = settings.get('ip_tunnel')
    interfaces = [tunnel['policy']['device']] if tunnel else settings['uplinks']
    records = {}
    for family, address, protocol, port in endpoints:
        if family == 6 and not settings['ipv6']:
            continue
        if linked:
            records[('preview' + str(family), f'{address} . {port}')] = None
        else:
            prefix = 'recovery_probe' if blocked else 'exit_probe'
            for dev in interfaces:
                records[(prefix + str(family), f'{json.dumps(dev)} . {address} . {protocol} . {port}')] = None

    def update(keys, add):
        for guest in ([True, False] if add else [False, True]) if linked else [False]:
            table = 'entry' if guest else 'lf_routing' if linked else 'lf_filter'
            command = [settings['nft'], '-f', '-']
            if guest:
                command = [settings['chain']['ip'], 'netns', 'exec', chain.NS, *command]
            script = ''
            for name, value in keys:
                item = f'element inet {table} {name} {{ {value} }}\n'
                script += 'destroy ' + item
                if add:
                    script += 'add ' + item
            if script:
                subprocess.run(command, input=script, text=True, capture_output=True, check=True, timeout=2)

    def release():
        # A failed or cancelled job retains no ownership after closing its
        # descriptor. Kernel timeouts bound even an interrupted cleanup.
        with (state / 'preview.lock').open('a') as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            retired = []
            for key, handle in records.items():
                try:
                    fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
                except BlockingIOError:
                    handle.close()
                    continue
                retired.append(key)
                Path(handle.name).unlink(missing_ok=True)
            update(retired, False)

    with (state / 'preview.lock').open('a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        for key in records:
            digest = hashlib.sha256(repr(key).encode()).hexdigest()
            handle = cleanup.enter_context((state / ('preview-' + digest + '.lock')).open('a'))
            fcntl.flock(handle, fcntl.LOCK_SH)
            records[key] = handle
        cleanup.callback(release)
        update(records, True)


def chain_measurement(settings, request, peer, routing):
    """One confirmed selection or a bounded group sharing a single catalog."""
    if not isinstance(request, dict):
        return {'error': 'invalid-request'}
    fixed = 'id' in request
    key = 'id' if fixed else 'exit' if 'exit' in request else 'entry'
    fields = {'id' if fixed else 'entry', 'binding', 'generation', 'direction', 'sample'}
    extra = request.get('more', [])
    if (not fields <= request.keys() <= fields | {'more'} | (set() if fixed else {'exit'})
            or not isinstance(extra, list) or len(extra) > 11
            or any(not isinstance(v, str) or not DIGEST.fullmatch(v)
                   for v in [*(request[k] for k in request.keys() - {'direction', 'sample', 'more'}), *extra])
            or len(set([request[key], *extra])) != len(extra) + 1
            or request['direction'] not in ('delay', 'web-delay', 'download', 'upload')
            or fixed and request['direction'] == 'web-delay'
            or request['sample'] != 'batch' and not (fixed and request['sample'] == 'single')
            or 'more' in request and (not extra or request['direction'] != 'delay')):
        return {'error': 'invalid-request'}
    state = Path(settings['state'])
    auth = routing.module(settings['authorization_tool'], 'preview_authorization')
    chain = routing.chain_tool(settings)
    poll = select.poll()
    poll.register(peer, select.POLLIN | select.POLLHUP | select.POLLERR)

    def active():
        return not poll.poll(0) and auth.speed_binding(state.parent) == request['generation']

    if (settings.get('ip_tunnel') and not fixed) or not active():
        return {'error': 'controller-denied'}
    ids = [request[key], *extra]
    started = time.monotonic()
    paths, results = {}, {}
    with (state / 'exit-probe.lock').open('a') as job, ExitStack() as cleanup:
        try:
            fcntl.flock(job, fcntl.LOCK_SH | fcntl.LOCK_NB)
        except BlockingIOError:
            return {'error': 'controller-busy'}
        with routing.transition_locks(settings) as source:
            record = routing.binding(settings)
            linked = bool(record.get('chain'))
            blocked = (state / 'status').read_text().strip() == 'blocked'
            if not active() or blocked and request['direction'] == 'web-delay':
                return {'error': 'controller-denied'}
            if fixed:
                if linked or record['routing_requested'] != 'proxy-only':
                    return {'error': 'controller-denied'}
                worker, nodes, binding = routing.egress_catalog(settings, source)
                if request['binding'] != binding:
                    return {'error': 'egress-selection-changed'}
                approved = {worker.node_identity(node): node for node in nodes}
                if not all(i in approved for i in ids):
                    return {'error': 'egress-selection-changed'}
                paths = {i: (approved[i], None) for i in ids}
                endpoints = routing.node_endpoints([approved[i] for i in ids])
            else:
                catalog = chain.catalog(routing, settings, source, record)
                if catalog[0]['binding'] != request['binding']:
                    return {'error': 'chain-catalog-changed'}
                endpoints = set()
                for i in ids:
                    item = request | {key: i}
                    try:
                        entry, last = preview_nodes(routing, record, catalog, item)
                    except ValueError as error:
                        if str(error) not in ('chain-node-unavailable', 'overlapping-chain-endpoints'):
                            raise
                        results[i] = {'error': str(error)}
                        continue
                    paths[i] = (entry, last)
                    if not linked or item['entry'] not in (record['chain']['entry'], record['chain'].get('identity_entry')):
                        endpoints.add((ipaddress.ip_address(entry['server']).version,
                                       entry['server'], 'tcp', entry['port']))
            if not active():
                return {'error': 'controller-denied'}
            preview_lease(settings, chain, linked, blocked, endpoints, cleanup)

        if paths:
            pairs = list(paths.values())
            result = measure_path(settings, routing, chain, linked, *pairs[0], request['direction'], active,
                                  others=pairs[1:], blocked=blocked, fixed=fixed, sample=request['sample'])
            if not active() or isinstance(result, dict) and result.get('error') == 'controller-denied':
                return {'error': 'controller-denied'}
            path = {'id': 'fixed', 'entry': 'entry', 'exit': 'pair'}[key]
            print(f'node test path={path} mode={"C" if blocked else "B"} direction={request["direction"]} '
                  f'count={len(paths)} elapsed_ms={round((time.monotonic() - started) * 1000)}', file=sys.stderr)
            if request['direction'] not in ('delay', 'web-delay'):
                return result
            values = [result] if len(paths) == 1 else result
            if not isinstance(values, list) or len(values) != len(paths):
                values = [{}] * len(paths)
            for i, value in zip(paths, values):
                results[i] = delay_report(value, key == 'exit', fixed=fixed,
                                          web=request['direction'] == 'web-delay', batch=len(paths) > 1)
        return {'results': [results[i] for i in ids]} if extra else results[ids[0]]


def delay_report(result, paired, *, fixed=False, web=False, batch=False):
    # Never forward raw adapter errors, peer addresses or URLs.
    attempts = result.get('attempts')
    attempts = attempts if type(attempts) is int and attempts in (1, 2) else 0
    delay = result.get('delay')
    if type(delay) is not int or not 0 < delay <= 60000 or not attempts:
        delay = None
    reason = 'ok' if delay else result.get('reason', result.get('status'))
    if reason not in ('timeout', 'transport', 'tls-certificate', 'policy', 'dns', 'dial', 'http-status',
                      'node-auth', 'session-unavailable') and not delay:
        reason = 'failed'
    path = 'fixed' if fixed else 'pair' if paired else 'entry'
    report = dict(delay=delay, attempts=attempts, reason=reason)
    if attempts == 2 and result.get('primary') in ('timeout', 'transport', 'tls-certificate'):
        report['primary'] = result['primary']
    target = 'web' if web else 'backup-dns' if attempts == 2 else 'primary-dns'
    limit = 8000 if web else 2500 if batch else 4500
    print(f'chain delay path={path} attempts={attempts} result={reason} target={target} limit_ms={limit} '
          f'primary={report.get("primary", "n/a")}', file=sys.stderr)
    return report


def measure_path(settings, routing, chain, linked, entry, exit_node, direction, active, *,
                 others=(), blocked=False, fixed=False, sample='batch'):
    probe, cfg = settings['exit_probe'], settings['chain']
    policy = routing.read(settings['policies']['proxy-only' if fixed else 'chain-proxy-only'])['lf-private-targets']
    pairs = [(entry, exit_node), *others]
    base = dict(text=True, cwd='/', extra_groups=[],
                env={'SSL_CERT_FILE': '/etc/ssl/certs/ca-certificates.crt', 'SKIP_SYSTEM_IPV6_CHECK': '1'})
    host = dict(base, user=probe['uid'], group=probe['gid'])
    command = [probe['core'], 'lf-probe-exits']
    credentials = [f'--setgid={probe["gid"]}', f'--setuid={probe["uid"]}']
    def inside(namespace):
        return [cfg['nsenter'], '--net=/run/netns/' + namespace, *credentials, *command]

    payload = dict(hop=True, policy=policy, direction=direction, sample=sample)
    if fixed and not blocked and direction != 'delay':
        policy['local-dnssec'] = f'127.0.0.1:{settings["real_dns_port"]}'
        return fixed_speed(command, host, dict(payload, hop=False, nodes=[entry]), active)
    if direction == 'delay' or blocked:
        payload['resolvers'] = list(dict.fromkeys(cfg['resolvers']))[:2]
    else:
        # The host gateway is strict-mode only. Both policies have the
        # managed validator in the core namespace, independent of the draft.
        resolver = inside(settings['topology']['namespace'])
        operation = 'resolve-web' if direction == 'web-delay' else 'resolve-speed'
        answer = fixed_speed(resolver, base, dict(payload, direction=operation), active)
        if not isinstance(answer, str):
            if direction == 'web-delay':
                return {'reason': 'dns'}
            return {'status': 'failed', 'reason': 'connect'}
        payload['speed_peer'] = str(ipaddress.ip_address(answer))
    outer = inside(chain.NS) if linked else command
    options = base if linked else host
    first = dict(payload, nodes=[node if fixed else chain.leaf(node, 'lf-entry') for node, _ in pairs])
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
        width = len(payload.get('resolvers', ())) + int(direction != 'delay')
        for _ in range(width * len(pairs)):
            left, right = socket.socketpair()
            outside.append(stack.enter_context(left))
            inside_fds.append(stack.enter_context(right).fileno())
        first['streams'] = [item.fileno() for item in outside]
        if others:
            first['targets'] = [chain.endpoint(last) for _, last in pairs]
        else:
            first['target'] = chain.endpoint(exit_node)
        with speed_child(outer, options, first, output=subprocess.DEVNULL) as (relay, data):
            for item in outside:
                item.close()
            relay.stdin.write(data)
            relay.stdin.close()
            second = dict(payload, nodes=[chain.leaf(last, 'lf-chain-observer') for _, last in pairs], streams=inside_fds)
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
        if disconnect.poll(0) or authorization.speed_binding(directory.parent) != generation:
            return False
        view = routing.view(settings)
        return (view.get('routing_applied') or view.get('routing_requested')) == target and not view.get('chain')

    if not current():
        return {'error': 'controller-denied'}
    if target == 'proxy-only':
        return measure(settings, request['binding'], request['id'], routing, speed=(transfer, current))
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
