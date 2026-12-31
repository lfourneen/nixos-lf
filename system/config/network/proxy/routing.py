"""Root-selected immutable routing policies and a verified outer-transport boundary."""
from contextlib import ExitStack, contextmanager, nullcontext
import fcntl
import hashlib
import importlib.util
import ipaddress
import json
import os
from pathlib import Path
import re
import stat
import subprocess
import sys
import tempfile

MODES = ('rules', 'proxy-only')
FIELDS = ('routing_requested', 'routing_applied', 'routing_epoch', 'routing_policy_digest', 'routing_phase',
          'egress_requested', 'egress_epoch')
GUARD_TABLE = 'lf_policy_guard'
FIREWALL_TABLES = {'table': 'lf_routing', 'guard': GUARD_TABLE}
INPUT_PRIORITY = -4
POSTROUTING_PRIORITY = 101
# policy-guard.nix reserves the six higher bits of packet priority.
ROUTING_PROOF = 0x02000000
PROVE_ALLOW = f'meta priority set meta priority | {ROUTING_PROOF:#010x} accept'


def module(path, name):
    spec = importlib.util.spec_from_file_location(name, path)
    result = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(result)
    return result


def read(path):
    return json.loads(Path(path).read_text())


def sha(data):
    return hashlib.sha256(data).hexdigest()


def ip_tunnel(settings):
    return module(settings['ip_tunnel']['module'], 'routing_ip_tunnel')


def atomic(path, value, mode=0o644):
    path = Path(path)
    descriptor, name = tempfile.mkstemp(prefix='.routing-', dir=path.parent)
    try:
        with os.fdopen(descriptor, 'w') as stream:
            os.fchmod(stream.fileno(), mode)
            json.dump(value, stream, sort_keys=True)
            stream.write('\n')
            stream.flush()
            os.fsync(stream.fileno())
        Path(name).replace(path)
    finally:
        Path(name).unlink(missing_ok=True)


def safe_file(path, private=False):
    info = Path(path).lstat()
    if not stat.S_ISREG(info.st_mode) or info.st_uid != 0 or info.st_mode & (0o077 if private else 0o022):
        raise ValueError('unsafe routing authority')
    return Path(path)


class StalePolicy(ValueError):
    """A boot-scoped selection cannot be used with the current artifacts."""


def chain_tool(settings):
    return module(settings['chain']['tool'], 'routing_chain')


def policy_key(record):
    return ('chain-' if record.get('chain') else '') + record['routing_requested']


def chain_plan(settings, sources, current, target, egress=None):
    request = json.loads(os.environ.get('LF_CHAIN_REQUEST', '{}'))
    if not request and not current.get('chain'):
        return None
    return chain_tool(settings).plan(sys.modules[__name__], settings, sources, current, target, request, egress)


def selection(settings):
    state = Path(settings['state'])
    record = read(safe_file(state / 'routing.json'))
    record.setdefault('egress_requested', None)
    record.setdefault('egress_epoch', 0)
    target = record.get('routing_requested')
    active = state / 'routing-active'
    if (record.get('schema') != 1 or target not in MODES
            or record.get('routing_applied') not in (*MODES, None)
            or type(record.get('routing_epoch')) is not int or record['routing_epoch'] < 1
            or record.get('egress_requested') is not None and not re.fullmatch('[a-f0-9]{64}', str(record['egress_requested']))
            or type(record.get('egress_epoch', 0)) is not int or record.get('egress_epoch', 0) < 0
            or record.get('routing_phase') not in ('preparing', 'verifying', 'ready', 'failed', 'inactive')
            or record.get('boot_id') != (state / 'boot-id').read_text().strip()
            or not re.fullmatch('[a-f0-9]{64}', str(record.get('routing_policy_digest')))):
        raise ValueError('routing authority is missing or inconsistent')
    # Only artifacts from this generation can be used for forwarding. The
    # record still carries the epoch for explicit recovery if an old artifact
    # was garbage collected or the symlink update was interrupted.
    target = policy_key(record)
    stale = (record.get('isolation_backend') != 'microvm'
             or not active.is_symlink() or active.readlink() != Path(settings['artifacts'][target])
             or record['routing_policy_digest'] != sha(Path(settings['policies'][target]).read_bytes()))
    return record, stale


def binding(settings):
    record, stale = selection(settings)
    if stale:
        raise StalePolicy('routing policy changed; run mihomo-routing rules to recover')
    return record


def activate(settings, target):
    state = Path(settings['state'])
    temporary = state / '.routing-active'
    temporary.unlink(missing_ok=True)
    temporary.symlink_to(settings['artifacts'][target])
    temporary.replace(state / 'routing-active')


def initialize(settings, mode=None):
    if not settings.get('enabled'):
        return
    state = Path(settings['state'])
    state.mkdir(mode=0o755, exist_ok=True)
    if not (state / 'boot-id').exists():
        (state / 'boot-id').write_text(Path('/proc/sys/kernel/random/boot_id').read_text())
    epoch, egress_epoch = 1, 0
    if (state / 'routing.json').exists() or (state / 'routing-active').is_symlink():
        record, stale = selection(settings)
        # In A there is no live B authority to carry across the switch. Rebind
        # the inactive selection to the new generation's safe default.
        if mode != 'direct':
            return
        if not stale and not record.get('chain'):
            if record['routing_phase'] != 'inactive':
                atomic(state / 'routing.json', dict(record, routing_applied=None, routing_phase='inactive',
                                                     routing_epoch=record['routing_epoch'] + 1))
            return
        epoch = record['routing_epoch'] + 1
        egress_epoch = record['egress_epoch'] + 1
    activate(settings, 'rules')
    atomic(state / 'routing.json', dict(schema=1, boot_id=(state / 'boot-id').read_text().strip(),
        routing_requested='rules', routing_applied=None, routing_epoch=epoch,
        isolation_backend='microvm',
        routing_policy_digest=sha(Path(settings['policies']['rules']).read_bytes()),
        routing_phase='inactive' if mode == 'direct' else 'verifying',
        egress_requested=None, egress_epoch=egress_epoch))


def inherited_source_lock(root):
    value = os.environ.get('LF_ROUTING_SOURCE_FD')
    if not value:
        return False
    descriptor = int(value)
    if not os.path.samestat(os.fstat(descriptor), (Path(root) / 'source.lock').stat()):
        raise ValueError('wrong source lock descriptor')
    fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
    return True


@contextmanager
def transition_locks(settings, *, blocking=True):
    """The operator lock is held by proxy-control; acquire source, auth, policy."""
    source = read(settings['source_settings'])
    with ExitStack() as stack:
        state = Path(settings['state'])
        paths = [state / 'authorization.lock', state / 'lock']
        if not inherited_source_lock(source['root']):
            paths.insert(0, Path(source['root']) / 'source.lock')
        for path in paths:
            stream = stack.enter_context(path.open('a'))
            fcntl.flock(stream, fcntl.LOCK_EX if blocking else fcntl.LOCK_EX | fcntl.LOCK_NB)
        yield source


class EgressSelectionChanged(ValueError):
    pass


def egress_catalog(settings, source_settings):
    record = binding(settings)
    broker = module(settings['source_tool'], 'routing_source')
    root = Path(source_settings['root'])
    source = broker.selected(root)
    if broker.pending_revocation(root).get('source_id') == source.name:
        raise ValueError('source revocation is in progress')
    worker, base, _, approved, manifest = broker.local_source(source_settings, source, 'proxy-only')
    selection_binding = sha(json.dumps([
        record['boot_id'], record['routing_epoch'], record['routing_policy_digest'],
        source.name, manifest['revision'], approved.name,
    ]).encode())
    tunnel = settings.get('ip_tunnel')
    nodes = worker.egress_nodes(base, tunnel['policy'] if tunnel else None, require_protected=True)
    return worker, nodes, selection_binding


def check_egress(settings, egress_id, expected=None):
    with transition_locks(settings) as source_settings:
        try:
            worker, nodes, current = egress_catalog(settings, source_settings)
        except (OSError, ValueError, KeyError, TypeError) as error:
            if expected is not None:
                raise EgressSelectionChanged from error
            raise
        if (expected is not None and expected != current
                or worker.select_pinned_egress(nodes, egress_id) is None):
            raise EgressSelectionChanged


def stop_ip_tunnel(settings):
    cleanup = settings['ip_tunnel_cleanup']
    if Path(cleanup['ownership']).exists():
        module(cleanup['module'], 'routing_ip_tunnel').stop(cleanup)


def begin(settings, target, egress_id=None, prepared=None):
    if target not in MODES:
        raise ValueError('invalid routing target')
    if egress_id is not None and (target != 'proxy-only' or not re.fullmatch('[a-f0-9]{64}', egress_id)):
        raise ValueError('invalid egress selection')
    with transition_locks(settings) as source_settings:
        current, stale = selection(settings)
        if stale and target != 'rules':
            raise StalePolicy('routing policy changed; run mihomo-routing rules to recover')
        if stale:
            source_settings = dict(source_settings, policy=settings['policies']['rules'])
        plan = chain_plan(settings, source_settings, current, target, egress_id)
        chained = plan and plan['chain']
        key = 'chain-' + target if chained else target
        stage = module(settings['stage_tool'], 'routing_stage')
        if prepared is not None:
            if stale or target != current['routing_requested'] or egress_id is not None:
                raise ValueError('prepared source routing changed')
            if target == 'proxy-only':
                broker = module(settings['source_tool'], 'routing_source')
                source = broker.selected(Path(source_settings['root']))
                broker.local_source(source_settings, source, target)
            stage.prepared_source(read(settings['stage_settings']), prepared)
        state = Path(settings['state'])
        (state / 'routing-failure.json').unlink(missing_ok=True)
        if (state / 'intent').read_text().strip() != 'proxy':
            raise ValueError('proxy intent required')
        stage.clear_refresh(state, settings['runtime'], keep_health_pin=True, discard_commit=True)
        record = dict(current, isolation_backend='microvm', routing_requested=target, routing_epoch=current['routing_epoch'] + 1,
            egress_requested=None if stale else egress_id or current['egress_requested'],
            egress_epoch=current['egress_epoch'] + int(stale or target == 'proxy-only'),
            routing_policy_digest=sha(Path(settings['policies'][key]).read_bytes()), routing_phase='preparing')
        if plan:
            if record.pop('pending_comparison', False) and not os.environ.get('LF_CHAIN_REQUEST'):
                raise ValueError('new chain selection required')
            if os.environ.get('LF_CHAIN_CHECK_FD'):
                record['pending_comparison'] = True
            if chained:
                if not current.get('chain'):
                    record['single_egress'] = current.get('egress_requested')
                record.update(chain=chained, identity_preference=chained['identity'],
                              identity_entry_preference=chained.get('identity_entry'))
            else:
                record.pop('chain', None)
                record.pop('chain_snapshot', None)
                record.pop('single_egress', None)
            record.update(egress_requested=plan['fixed'], egress_epoch=current['egress_epoch'] + 1)
        # The core has stopped and C is installed before the immutable policy changes.
        activate(settings, key)
        atomic(state / 'routing.json', record)
        # A Rules source switch can roll back to its accepted snapshot after
        # rechecking that snapshot's registration, policy and audit.
        if plan or stale or target != 'rules' or current['routing_requested'] != 'rules':
            (state / 'profile-refresh-settled.json').unlink(missing_ok=True)
        for name in ('authorize-window', 'authorized-config', 'config-digest', 'effective-config-sha256',
                     'effective-config.json', 'health.json', 'source-refresh-stable.json'):
            (state / name).unlink(missing_ok=True)
        enforce(settings, 'blocked')
        if target == 'rules' or not settings.get('ip_tunnel'):
            stop_ip_tunnel(settings)
        if plan:
            chain = chain_tool(settings)
            chain.cleanup(settings, keep_cities=bool(chained and current.get('chain')))
            if chained:
                chain.prepare(sys.modules[__name__], settings, source_settings, stage, plan, record)
        if prepared is None and not chained:
            broker = module(settings['source_tool'], 'routing_source')
            source = broker.selected(Path(source_settings['root']))
            selected = broker.render_local(source_settings, source, target, current['routing_requested'])
            if target == 'proxy-only':
                if not isinstance(selected, str) or not re.fullmatch('[a-f0-9]{64}', selected):
                    raise ValueError('selected egress unavailable')
                record['egress_requested'] = selected
        if target == 'proxy-only' and settings.get('ip_tunnel'):
            ip_tunnel(settings).start(settings['ip_tunnel'])
        if record.get('pending_comparison'):
            (state / 'authorize-window').unlink(missing_ok=True)
        elif prepared is not None:
            if target == 'rules' and os.environ.get('LF_AUTOMATIC_RECOVERY'):
                prepared = 'automatic:' + prepared
            stage.atomic_text(state / 'authorize-window', prepared, mode=0o600)
        else:
            (state / 'authorize-window').touch(mode=0o600)
            if not chained:
                (state / 'source-refresh-pending').touch(mode=0o600)
        atomic(state / 'routing.json', dict(record, routing_phase='verifying'))
        if chained:
            enforce(settings, 'blocked')


def recover(settings):
    state = Path(settings['state'])
    with (state / 'authorization.lock').open('a') as authorization, (state / 'lock').open('a') as policy:
        fcntl.flock(authorization, fcntl.LOCK_EX)
        fcntl.flock(policy, fcntl.LOCK_EX)
        record, stale = selection(settings)
        target = policy_key(record)
        if stale:
            if (record.get('isolation_backend') != 'microvm'
                    or record['routing_policy_digest'] != sha(Path(settings['policies'][target]).read_bytes())):
                raise StalePolicy('routing policy changed; run mihomo-routing rules to recover')
            activate(settings, target)
        if record['routing_phase'] == 'preparing':
            for name in ('authorize-window', 'authorized-config', 'config-digest', 'effective-config-sha256',
                         'effective-config.json', 'health.json'):
                (state / name).unlink(missing_ok=True)
        if record['routing_phase'] in ('preparing', 'failed'):
            atomic(state / 'routing.json', dict(record, routing_phase='verifying'))


def applied(settings):
    """Called under the policy lock after a complete, epoch-bound health round."""
    state = Path(settings['state'])
    record, proof = binding(settings), read(state / 'health.json')
    authorization = module(settings['authorization_tool'], 'routing_authorization')
    if (record.get('pending_comparison') or record['routing_phase'] not in ('verifying', 'ready')
            or record.get('chain') and not authorization.chain_proof(record, proof)
            or not authorization.full_routing_proof(proof, record['routing_requested'], settings.get('ip_tunnel'))
            or proof.get('boot_id') != record['boot_id']
            or proof.get('isolation_backend') != record['isolation_backend']
            or any(proof.get(key) != record[key] for key in ('routing_epoch', 'routing_policy_digest'))
            or record['routing_requested'] == 'proxy-only' and any(proof.get(key) != record.get(key)
                for key in ('egress_requested', 'egress_epoch'))
            or proof.get('digest') != (state / 'config-digest').read_text().strip()):
        raise ValueError('routing requires a complete current health proof')
    if record['routing_applied'] == record['routing_requested'] and record['routing_phase'] == 'ready':
        return
    atomic(state / 'routing.json', dict(record, routing_applied=record['routing_requested'], routing_phase='ready'))


def endpoints(settings, record):
    """Only the currently authorized, policy-bound snapshot supplies node tuples."""
    state = Path(settings['state'])
    if not (state / 'authorized-config').exists():
        return []
    stage = module(settings['stage_tool'], 'routing_snapshot')
    directory = Path(settings['runtime']) / 'effective'
    stage.verify(directory, state / 'config-digest', state / 'authorized-config', fast=True)
    manifest = read(directory / 'source-manifest.json')
    if manifest.get('policy') != record['routing_policy_digest']:
        return []
    import yaml
    document = yaml.safe_load((directory / 'mihomo.yaml').read_text())
    return node_endpoints(document.get('proxies') or [])


def node_endpoints(nodes):
    result = set()
    for node in nodes:
        port = node['port']
        alternates = node.get('lf-node-alternates', [])
        if not isinstance(alternates, list) or len(alternates) > 2 or type(port) is not int or not 1 <= port <= 65535:
            raise ValueError('invalid pinned outer transport')
        if node['type'] == 'anytls':
            # Even application UDP is carried over the AnyTLS TCP connection.
            protocols = ('tcp',)
        elif node['type'] in ('tuic', 'hysteria2'):
            protocols = ('udp',)
        else:
            protocols = ('tcp', 'udp')
        for index, value in enumerate([node['server'], *alternates]):
            address = ipaddress.ip_address(value)
            if not address.is_global or address.is_multicast or getattr(address, 'scope_id', None):
                raise ValueError('invalid pinned outer transport')
            if index == 0:
                result.update((address.version, str(address), protocol, port) for protocol in protocols)
            elif 'tcp' in protocols:
                result.add((address.version, str(address), 'tcp', port))
    return sorted(result)


def chain_peers(node):
    """Separate roles even when two subscriptions pinned a shared name at different times."""
    peers = set(node_endpoints([node]))
    name = node.get('lf-source-server')
    if name:
        peers.add(('name', name.rstrip('.').casefold(), 'tcp', node['port']))
    return peers


def tunnel_rules(settings, nodes, uplinks):
    tunnel = ip_tunnel(settings)
    policy = settings['ip_tunnel']['policy']
    values = tunnel.addresses(policy)
    address = values['endpointAddress']
    field = 'ip' if address.version == 4 else 'ip6'
    wg = json.dumps(policy['device'])
    port, listen_port, outer_mark = policy['endpointPort'], policy['listenPort'], policy['outerMark']
    outer = f'{field} daddr {address} udp sport {listen_port} udp dport {port} meta mark {outer_mark}'
    incoming = (f' iifname {uplinks} ct direction reply ct state established,related '
                f'ct original {field} daddr {address} ct protocol udp '
                f'ct original proto-src {listen_port} ct original proto-dst {port} {PROVE_ALLOW}\n')
    outgoing = f' oifname {uplinks} {outer} {PROVE_ALLOW}\n'
    exclusions = {
        4: settings['icmp_excluded']['ipv4'] + ['192.0.0.0/24', '198.18.0.0/15', settings['fake'], '224.0.0.0/3'],
        6: settings['icmp_excluded']['ipv6'] + ['::/96', '::ffff:0:0/96', 'ff00::/8',
            '64:ff9b::/96', '64:ff9b:1::/48', '2001::/32', '2002::/16'] + settings['nat64'],
    }
    for family, field, echo in [(4, 'ip', 'icmp'), (6, 'ip6', 'icmpv6')]:
        client = values[f'clientIpv{family}']
        incoming += (f' iifname {wg} ct direction reply ct state established,related '
                     f'ct reply {field} daddr {client} {PROVE_ALLOW}\n')
        excluded = ', '.join(dict.fromkeys(exclusions[family]))
        outgoing += (f' oifname {wg} meta iif 0 {field} saddr {client} {field} daddr != {{ {excluded} }} '
                     f'{echo} type echo-request {PROVE_ALLOW}\n')
    relay = values['relayAddress']
    eligible = {(relay.version, str(relay), protocol, policy['relayPort']) for protocol in ('tcp', 'udp')}
    return incoming, outgoing, sorted(set(nodes) & eligible), f' oifname {wg}', f' iifname {wg}'


def guard_firewall():
    # The main guard table survives loss of lf_routing and is replaced by a
    # full policy reload, including a rollback to an older configuration.
    result = f'table inet {GUARD_TABLE} {{\n'
    clear = f'meta priority set meta priority & {0xffffffff ^ ROUTING_PROOF:#010x}'
    for hook, priority, interface in (('input', INPUT_PRIORITY, 'iifname'),
                                      ('postrouting', POSTROUTING_PRIORITY, 'oifname')):
        result += f'''chain lf_routing_clear_{hook} {{
 type filter hook {hook} priority {priority - 1}; policy accept;
 {clear}
}}
chain lf_routing_require_{hook} {{
 type filter hook {hook} priority {priority + 1}; policy accept;
 {interface} != "lo" meta priority & {ROUTING_PROOF:#010x} == 0 counter drop
 {clear}
}}
'''
    return result + '}\n'


def firewall(settings, mode):
    result = 'destroy table inet lf_routing\ntable inet lf_routing {\n'
    if mode == 'direct':
        return result + '}\n'
    try:
        record = binding(settings)
    except (OSError, ValueError, KeyError, TypeError):
        if mode != 'blocked':
            raise
        record = None
    chained = record and record.get('chain')
    extra = []
    if chained:
        # In C the old and new entry cannot acquire uplink access from a
        # missing or partially written boundary.
        chain = chain_tool(settings)
        limits = dict(outer=[], denied=[])
        # Off sets this marker before arming C and removes it under the
        # policy lock on entry to A. Revoke even trial traffic immediately
        # and keep the same blocked policy while chain files disappear.
        stopping = mode == 'blocked' and (Path(settings['state']) / 'chain-stopping').exists()
        if not stopping and record['routing_phase'] in ('verifying', 'ready'):
            try:
                limits = chain.boundary(settings, record)
            except (OSError, ValueError, KeyError, TypeError):
                if mode != 'blocked':
                    raise
        guard, extra = chain.host_filter(settings, limits, record['routing_requested'] == 'proxy-only',
                                         blocked=mode == 'blocked')
        result += guard
    if record is not None and record['routing_requested'] != 'proxy-only':
        return result + '}\n'
    nodes = []
    if not chained and record is not None and record['routing_phase'] != 'preparing':
        try:
            nodes = endpoints(settings, record)
        except (OSError, ValueError, KeyError, TypeError):
            if mode != 'blocked':
                raise
    t, dev = settings['topology'], json.dumps(settings['interface'])
    source_recovery = settings['source_recovery_connmark']
    exit_probe = settings.get('exit_probe_connmark')
    probe_match = f'meta mark {exit_probe} ct mark {exit_probe}' if exit_probe and not chained else ''
    core_link_reply = (f'ct direction reply ct state established,related '
                       f'ct mark & {settings["core_link_connmark_bit"]:#010x} != 0 {PROVE_ALLOW}')
    uplinks = '{ ' + ', '.join(map(json.dumps, settings['uplinks'])) + ' }'
    guests = '{ ' + ', '.join(map(json.dumps, settings['guest_interfaces'])) + ' }'
    tunnel_in, tunnel_out, to_tunnel, from_tunnel = '', '', '', ''
    if record is not None and not chained and settings.get('ip_tunnel'):
        tunnel_in, tunnel_out, nodes, to_tunnel, from_tunnel = tunnel_rules(settings, nodes, uplinks)
    for family in (4, 6):
        elements = [f'{address} . {protocol} . {port}' for version, address, protocol, port in nodes if version == family]
        result += f'set nodes{family} {{ type ipv{family}_addr . inet_proto . inet_service;'
        if elements:
            result += ' elements = { ' + ', '.join(elements) + ' };'
        result += ' }\n'
    result += f'''chain lf_routing_input {{ type filter hook input priority {INPUT_PRIORITY}; policy drop;
 iifname "lo" {PROVE_ALLOW}
 iifname {uplinks} meta mark {source_recovery} ct mark {source_recovery} {PROVE_ALLOW}
{f' {probe_match} {PROVE_ALLOW}' if probe_match else ''}
 iifname {dev} {core_link_reply}
 iifname {dev} ip6 hoplimit 255 icmpv6 type {{ nd-neighbor-solicit, nd-neighbor-advert }} {PROVE_ALLOW}
 iifname {uplinks} udp sport 67 udp dport 68 {PROVE_ALLOW}
 iifname {uplinks} udp sport 547 udp dport 546 {PROVE_ALLOW}
 iifname {uplinks} ip6 hoplimit 255 icmpv6 type {{ nd-router-advert, nd-neighbor-solicit, nd-neighbor-advert }} {PROVE_ALLOW}
{tunnel_in}
'''
    if settings['guest_interfaces']:
        result += f' iifname {guests} meta l4proto {{ tcp, udp }} th dport {{ 53, 67 }} {PROVE_ALLOW}\n'
    result += ' counter drop\n}\n'
    result += f'''chain lf_routing_output {{ type filter hook postrouting priority {POSTROUTING_PRIORITY}; policy drop;
 oifname "lo" {PROVE_ALLOW}
 meta iif 0 oifname {uplinks} meta mark {source_recovery} ct mark {source_recovery} {PROVE_ALLOW}
{f' meta iif 0 {probe_match} {PROVE_ALLOW}' if probe_match else ''}
 meta iif 0 oifname {dev} meta l4proto {{ tcp, udp }} {PROVE_ALLOW}
{tunnel_out}
'''
    for line in extra:
        result += f' {line} {PROVE_ALLOW}\n'
    for guest in settings['guests']:
        sources = [value for value in guest['sources'] if ':' not in value]
        if sources:
            result += (f' iifname {json.dumps(guest["interface"])} oifname {dev} '
                'ip saddr { ' + ', '.join(sources) + f' }} meta mark 0x233 meta l4proto {{ tcp, udp }} {PROVE_ALLOW}\n')
            result += f' iifname {dev} oifname {json.dumps(guest["interface"])} {core_link_reply}\n'
    for family in (4, 6):
        field = 'ip' if family == 4 else 'ip6'
        core = t[f'core{family}']
        result += (f' iifname {dev}{to_tunnel} ct original {field} saddr {core} ct direction original '
            f'meta l4proto {{ tcp, udp }} {field} daddr . meta l4proto . th dport @nodes{family} {PROVE_ALLOW}\n')
        result += (f' oifname {dev}{from_tunnel} ct direction reply ct state established,related '
            f'ct original {field} saddr {core} ct original {field} daddr . ct protocol . ct original proto-dst @nodes{family} {PROVE_ALLOW}\n')
    result += f''' oifname {uplinks} meta skuid {{ 0, {settings['dhcp_uid']} }} udp sport 68 udp dport 67 {PROVE_ALLOW}
 oifname {uplinks} meta skuid {{ 0, {settings['dhcp_uid']} }} udp sport 546 udp dport 547 {PROVE_ALLOW}
 oifname {uplinks} ip6 hoplimit 255 icmpv6 type {{ nd-router-solicit, nd-neighbor-solicit, nd-neighbor-advert }} {PROVE_ALLOW}
 oifname {dev} ip6 hoplimit 255 icmpv6 type {{ nd-neighbor-solicit, nd-neighbor-advert }} {PROVE_ALLOW}
'''
    if settings['guest_interfaces']:
        result += f' meta iif 0 oifname {guests} meta l4proto {{ tcp, udp }} th sport {{ 53, 67 }} {PROVE_ALLOW}\n'
    return result + ' counter drop\n}\n}\n' + guard_firewall()


def table_views(settings, document, names=tuple(FIREWALL_TABLES.values()), *, require_guard=False):
    normalizer = module(settings['rules_tool'], 'routing_rules')
    tables = {name: dict(objects={}, rules={}) for name in names}
    elements = {}
    guard_present = False
    for entry in normalizer.unwrap(document).get('nftables', []):
        if len(entry) != 1:
            raise ValueError('invalid routing firewall observation')
        kind, item = next(iter(entry.items()))
        if kind not in ('table', 'chain', 'set', 'rule', 'element') or not isinstance(item, dict):
            continue
        table = item.get('table') if kind != 'table' else item.get('name')
        if item.get('family') != 'inet' or table not in tables:
            continue
        if kind == 'table' and table == GUARD_TABLE:
            guard_present = True
        if table == GUARD_TABLE and not normalizer.routing_guard_entry(kind, item):
            continue
        value = normalizer.normalize(item)
        view = tables[table]
        if kind == 'rule':
            view['rules'].setdefault(item['chain'], []).append(value)
        elif kind == 'element':
            entries = value['elem']
            if isinstance(entries, dict) and set(entries) == {'set'}:
                entries = entries['set']
            if not isinstance(entries, list):
                raise ValueError('invalid routing set event')
            elements.setdefault(item['name'], []).extend(entries)
        else:
            view['objects'][kind + ':' + item.get('name', '')] = value
    # nft echo can publish set elements separately and uses numeric protocols;
    # a live listing embeds the elements in the set and prints protocol names.
    objects = tables.get('lf_routing', {}).get('objects', {})
    for prefix, maximum, limit in (('trial', 7000, 1), ('preview', 24000, 48)):
        for family in (4, 6):
            trial = objects.get('set:' + prefix + str(family))
            if trial is None:
                continue
            # A live nft listing includes the number of active leases. The
            # immutable declaration (including size and timeout) must still match.
            count = trial.pop('count', 0)
            entries = trial.pop('elem', [])
            slots = min(limit, trial.get('size', 1))
            if type(count) is not int or not 0 <= count <= slots or len(entries) > slots:
                raise ValueError('too many entry probe leases')
            for entry in entries:
                data = entry.get('elem', {})
                values = data.get('val', {}).get('concat', [])
                timeout = data.get('timeout', trial.get('timeout', 0))
                if (len(values) != 2 or not 0 < timeout <= maximum or not 0 <= data.get('expires', 0) <= timeout
                        or ipaddress.ip_address(values[0]).version != family
                        or type(values[1]) is not int or not 1 <= values[1] <= 65535):
                    raise ValueError('invalid entry probe lease')
    for name in ('nodes4', 'nodes6'):
        value = objects.get('set:' + name)
        if value is not None:
            entries = value.get('elem', []) + elements.pop(name, [])
            for entry in entries:
                parts = entry.get('concat') if isinstance(entry, dict) else None
                if not isinstance(parts, list) or len(parts) != 3:
                    raise ValueError('invalid routing node tuple')
                parts[1] = normalizer.canonical_proto(parts[1])
            value['elem'] = sorted(entries, key=lambda item: json.dumps(item, sort_keys=True))
    if elements:
        raise ValueError('undeclared routing elements')
    if 'lf_routing' in tables and 'table:lf_routing' not in objects:
        raise ValueError('routing firewall is absent')
    if require_guard and not guard_present:
        raise ValueError('routing guard table is absent')
    return tables


def table_view(settings, document, table='lf_routing'):
    return table_views(settings, document, (table,))[table]


def nft(settings, *args, reference=False, **kwargs):
    command = settings['reference_nft'] if reference else settings['nft']
    return subprocess.run([command, *args], capture_output=True, text=True,
                          timeout=5, check=True, **kwargs)


def nft_snapshot(settings):
    return json.loads(nft(settings, '-j', 'list', 'ruleset').stdout)


def check(settings, mode, observation=None):
    check_script(settings, firewall(settings, mode), observation)


def check_script(settings, script, observation=None):
    expected = read(safe_file(Path(settings['state']) / 'routing-firewall.json', private=True))
    if expected.get('sha256') != sha(script.encode()):
        raise ValueError('routing firewall belongs to another policy or snapshot')
    check_tables(settings, expected, observation)


def check_tables(settings, expected, observation=None):
    views = table_views(settings, nft_snapshot(settings) if observation is None else observation, require_guard=True)
    for key, table in FIREWALL_TABLES.items():
        if views[table] != expected[key]:
            raise ValueError('routing firewall differs from the declared transport boundary')


def commit(settings, mode, prefix='', observation=None):
    commit_script(settings, firewall(settings, mode), prefix, observation)


def commit_script(settings, script, prefix, observation):
    # Compile the reference against an empty userspace kernel. Echoing a live
    # mode change can crash nft when the batch flushes populated lease sets.
    reference = nft(settings, '-e', '-j', '-f', '-', reference=True, input=script, env={'LC_ALL': 'C'})
    expected = table_views(settings, json.loads(reference.stdout))
    tables = {key: expected[table] for key, table in FIREWALL_TABLES.items()}
    # Reset only existing routing guard chains before the main fragment, which
    # may itself recreate the entire guard table on a reload.
    observation = nft_snapshot(settings) if observation is None else observation
    previous = table_views(settings, observation, (GUARD_TABLE,), require_guard=not prefix)[GUARD_TABLE]['objects']
    reset = ''.join(f'flush chain inet {GUARD_TABLE} {chain["name"]}\n'
                    f'destroy chain inet {GUARD_TABLE} {chain["name"]}\n' for chain in previous.values())
    transaction = reset + (f'{prefix}\n' if prefix else '') + script
    nft(settings, '-f', '-', input=transaction)
    check_tables(settings, tables)
    atomic(Path(settings['state']) / 'routing-firewall.json', dict(sha256=sha(script.encode()), **tables), 0o600)


def enforce(settings, mode, observation=None):
    script = firewall(settings, mode)
    if observation is None:
        observation = nft_snapshot(settings)
    try:
        check_script(settings, script, observation)
        return False
    except (OSError, ValueError, KeyError, subprocess.SubprocessError):
        pass
    commit_script(settings, script, '', observation)
    return True


def view(settings):
    try:
        record = binding(settings)
    except (OSError, ValueError, KeyError, TypeError):
        return dict(routing_schema=1, routing_requested='unknown', routing_applied='unknown',
                    routing_epoch=None, routing_policy_digest=None, routing_phase='unknown')
    return {key: record[key] for key in (*FIELDS, 'isolation_backend', 'chain', 'identity_preference', 'identity_entry_preference', 'single_egress')
            if key in record} | {'routing_schema': 1}


def measurement_reply(fd, result):
    # The broker closes its socket on cancellation. Flush inside the handler
    # so a disconnect cannot become a failed unit during interpreter shutdown.
    try:
        with os.fdopen(fd, 'w', closefd=False) as output:
            print(json.dumps(result), file=output)
    except (BrokenPipeError, ConnectionResetError):
        pass


def main():
    settings = read(sys.argv[1])
    command = sys.argv[2]
    if not settings.get('enabled'):
        raise ValueError('runtime routing is disabled')
    if command in ('view', 'requested', 'probe-ready'):
        if command == 'view':
            print(json.dumps(view(settings)))
            return
        record = binding(settings)
        if command == 'requested':
            print(record['routing_requested'])
        elif command == 'probe-ready':
            if record['routing_phase'] not in ('verifying', 'ready'):
                raise ValueError('routing transaction is incomplete')
        return
    if command == 'entry-ready':
        chain_tool(settings).entry_ready(settings, binding(settings))
        return
    if os.geteuid() != 0:
        raise ValueError('routing changes require root')
    if command == 'initialize' and (len(sys.argv) == 3 or len(sys.argv) == 4 and sys.argv[3] in ('direct', 'blocked')):
        initialize(settings, sys.argv[3] if len(sys.argv) == 4 else None)
    elif command in ('chain-watch', 'confirm-chain'):
        watch = module(settings['chain']['watch'], 'chain_watch')
        if command == 'chain-watch':
            watch.run(settings, sys.modules[__name__], sys.argv[3])
        else:
            watch.confirm(settings, sys.modules[__name__], binding(settings))
    elif command in ('chain-catalog', 'check-chain'):
        with transition_locks(settings) as source:
            record, stale = selection(settings)
            if stale and command == 'check-chain' and sys.argv[3] != 'rules':
                raise StalePolicy('routing policy changed; run mihomo-routing rules to recover')
            if stale:
                source = dict(source, policy=settings['policies']['rules'])
            if command == 'chain-catalog':
                public = chain_tool(settings).catalog(sys.modules[__name__], settings, source, record)[0]
                public.update(mode=record['routing_requested'], chain=record.get('chain'),
                              identity_preference=record.get('identity_preference'),
                              identity_entry_preference=record.get('identity_entry_preference'),
                              single_egress=record.get('single_egress', record.get('egress_requested')))
                print(json.dumps(public))
            else:
                chain_plan(settings, source, record, sys.argv[3], sys.argv[4] if len(sys.argv) == 5 else None)
                if os.environ.get('LF_CHAIN_CHECK_FD'):
                    watch = module(settings['chain']['watch'], 'chain_watch')
                    watch.validate_request(settings, sys.modules[__name__], record)
    elif command == 'entry-up':
        chain_tool(settings).network(settings, binding(settings), True, module)
    elif command == 'entry-down':
        chain_tool(settings).network(settings, {}, False, module)
    elif command == 'chain-cleanup':
        chain_tool(settings).cleanup(settings)
    elif command == 'begin' and len(sys.argv) in (4, 5):
        begin(settings, sys.argv[3], sys.argv[4] if len(sys.argv) == 5 else None,
              os.environ.get('LF_SOURCE_GENERATION'))
    elif command in ('egresses', 'desktop-egresses') and len(sys.argv) == 3:
        with transition_locks(settings) as source_settings:
            worker, nodes, selection_binding = egress_catalog(settings, source_settings)
            choices = [dict(id=worker.node_identity(node), name=node['name'], protocol=node['type'],
                udp=node.get('udp', node['type'] in ('hysteria2', 'tuic')) is True)
                for node in nodes]
            print(json.dumps(dict(nodes=choices, binding=selection_binding) if command == 'desktop-egresses'
                             else choices, ensure_ascii=True))
    elif command == 'check-egress' and len(sys.argv) in (4, 5):
        check_egress(settings, sys.argv[3], sys.argv[4] if len(sys.argv) == 5 else None)
    elif command == 'probe-chain' and len(sys.argv) == 3:
        probe = module(settings['exit_probe']['tool'], 'routing_exit_probe')
        request = json.loads(sys.stdin.buffer.readline(2048))
        try:
            result = probe.chain_measurement(settings, request, sys.stdin.fileno(), sys.modules[__name__])
        except (OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError) as error:
            # Do not put endpoints, credentials or child output in the journal.
            frame = error.__traceback__
            while frame.tb_next and frame.tb_next.tb_frame.f_globals.get('__name__') == probe.__name__:
                frame = frame.tb_next
            print(f'chain measurement error={type(error).__name__} stage={frame.tb_frame.f_code.co_name} '
                  f'line={frame.tb_lineno}', file=sys.stderr)
            result = {'status': 'failed'}
        measurement_reply(sys.stdout.fileno(), result)
    elif command == 'probe-speed' and len(sys.argv) == 4:
        probe = module(settings['exit_probe']['tool'], 'routing_exit_probe')
        print(json.dumps(probe.speed(settings, json.load(sys.stdin), int(sys.argv[3]), sys.modules[__name__])))
    elif command == 'probe-egress' and len(sys.argv) in (4, 5):
        probe = module(settings['exit_probe']['tool'], 'routing_exit_probe')
        print(json.dumps(probe.measure(settings, sys.argv[3], sys.argv[4] if len(sys.argv) == 5 else None,
                                       sys.modules[__name__]), ensure_ascii=True))
    elif command == 'stop-ip-tunnel' and len(sys.argv) == 3:
        stop_ip_tunnel(settings)
    elif command == 'recover' and len(sys.argv) == 3:
        recover(settings)
    elif command == 'applied':
        applied(settings)
    elif command == 'commit' and len(sys.argv) in (5, 6) and sys.argv[3] in ('direct', 'proxy', 'blocked'):
        observation = read(safe_file(sys.argv[5], private=True)) if len(sys.argv) == 6 and sys.argv[5] else None
        commit(settings, sys.argv[3], Path(sys.argv[4]).read_text(), observation)
    elif command in ('enforce', 'check') and len(sys.argv) in (4, 5) and sys.argv[3] in ('direct', 'proxy', 'blocked'):
        observation = read(safe_file(sys.argv[4], private=True)) if len(sys.argv) == 5 and sys.argv[4] else None
        if command == 'check':
            check(settings, sys.argv[3], observation)
        elif enforce(settings, sys.argv[3], observation):
            print('repaired')
    elif command == 'same-ready' and len(sys.argv) in (4, 5):
        try:
            record = binding(settings)
        except StalePolicy:
            raise SystemExit(1) from None
        state = module(settings['state_tool'], 'routing_readiness')
        ready = state.readiness(root=Path(settings['state']).parent, target='proxy', path='core')
        if (record['routing_requested'] != sys.argv[3] or ready.get('ready') is not True
                or len(sys.argv) == 5 and record.get('egress_requested') != sys.argv[4]):
            raise SystemExit(1)
        stage = module(settings['stage_tool'], 'routing_stage')
        stage_settings = read(settings['stage_settings'])
        lock = nullcontext() if inherited_source_lock(stage_settings['source_root']) else stage.source_lock(stage_settings)
        with lock:
            plan = chain_plan(settings, read(settings['source_settings']), record, sys.argv[3],
                              sys.argv[4] if len(sys.argv) == 5 else None)
            if plan and record.get('chain') != plan['chain']:
                raise SystemExit(1)
            effective = Path(settings['runtime']) / 'effective'
            authority = Path(settings['state']) / 'authorized-config'
            stage.verify(effective, authority.with_name('config-digest'), authority)
            if not stage.restart_eligible(stage_settings, effective.resolve(), selected=True):
                raise SystemExit(1)
        check(settings, 'proxy')
    else:
        raise ValueError('invalid fixed routing operation')


if __name__ == '__main__':
    try:
        main()
    except EgressSelectionChanged:
        print('proxy routing: egress-selection-changed', file=sys.stderr)
        raise SystemExit(65)
    except (OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError) as error:
        codes = {
            'proxy-only requires an accepted pinned local source': 'accepted-source-required',
            'ambiguous chain rules': 'ambiguous-chain-rules',
            'select a single exit before disabling the chain': 'single-egress-required',
            'chain catalog changed': 'chain-catalog-changed',
            'overlapping chain endpoints': 'overlapping-chain-endpoints',
            'invalid chain backup': 'invalid-chain-backup',
            'chain node unavailable': 'chain-node-unavailable',
            'chain address conflict': 'entry-route-conflict',
            'chain link already in use': 'entry-link-in-use',
            'foreign entry namespace': 'entry-namespace-replaced',
            'chain link setup failed': 'entry-link-setup-failed',
            'entry projection changed': 'entry-digest-mismatch',
            'chain boundary differs': 'entry-boundary-mismatch',
            'inactive chain': 'chain-inactive',
            'incompatible chain transport': 'incompatible-chain-transport',
            'accepted source was modified': 'accepted-source-modified',
            'source content baseline differs': 'source-content-mismatch',
            'source requires pinned public endpoints': 'pinned-endpoints-required',
            'original Rule data is unavailable': 'original-rules-unavailable',
            'routing authority is missing or inconsistent': 'routing-authority-invalid',
            'routing policy changed; run mihomo-routing rules to recover': 'routing-policy-changed (run mihomo-routing rules)',
            'routing firewall differs from the declared transport boundary': 'routing-firewall-drift',
            'routing requires a complete current health proof': 'complete-health-proof-required',
        }
        code = codes.get(str(error), 'transaction-or-enforcement-unavailable')
        if os.geteuid() == 0 and len(sys.argv) > 2 and sys.argv[2] in ('begin', 'commit', 'enforce', 'check', 'applied'):
            try:
                settings = read(sys.argv[1])
                record = binding(settings)
                atomic(Path(settings['state']) / 'routing-failure.json',
                       {key: record[key] for key in ('boot_id', 'routing_epoch')} | {'code': code})
            except (OSError, ValueError, KeyError, TypeError):
                pass
        print('proxy routing: ' + code, file=sys.stderr)
        raise SystemExit(1)
