"""Build two least-privilege Mihomo configurations from accepted local inputs."""
import grp
import hashlib
import ipaddress
import json
import os
from pathlib import Path
import re
import shutil
import sys

import yaml


ENTRY = '10.255.252.2'
PORTS = (19001, 19002)
READY_PORT = 19003
FORBIDDEN = {'dialer-proxy', 'interface-name', 'routing-mark', 'plugin', 'ports', 'hop-interval'}
TCP = {'ss', 'vmess', 'vless', 'trojan', 'http', 'socks5', 'anytls'}
ROLES = ('entry', 'exit', 'identity', 'identity_entry')
BACKUP_FIELDS = {role + '_backup' for role in ROLES}


def sha(data):
    return hashlib.sha256(data).hexdigest()


def encode(value):
    return json.dumps(value, sort_keys=True).encode()


def eligible(worker, node):
    return (node.get('type') in TCP and not FORBIDDEN.intersection(node)
            and node.get('network') not in ('kcp', 'h3') and not worker.ech_lookup(node)
            and worker.protected_transport(node))


def location(record):
    """DB-IP City Lite. Compare the actual subdivision as well as the city name."""
    if not record:
        return None
    country = record.get('country', {}).get('iso_code')
    if country == 'HK':
        return dict(country='HK', region='', city='Hong Kong')
    city = record.get('city', {}).get('names', {}).get('en', '').strip()
    regions = record.get('subdivisions') or [{}]
    region = regions[0].get('names', {}).get('en', '').strip()
    if (not isinstance(country, str) or not re.fullmatch('[A-Z]{2}', country) or country in ('XX', 'ZZ')
            or not city or city.casefold() in ('unknown', 'n/a', '-')
            or (not region and country in ('US', 'JP'))):
        return None
    return dict(country=country, region=region, city=city)


def locations(settings, addresses):
    """Only look up numeric addresses in the immutable local database."""
    path = settings['chain'].get('city_db')
    if not path:
        return {}
    import maxminddb
    try:
        with maxminddb.open_database(path) as db:
            return {ip: location(db.get(str(ipaddress.ip_address(ip)))) for ip in set(addresses)}
    except (OSError, ValueError, maxminddb.InvalidDatabaseError):
        return {}


def anchor(selection, role):
    return selection.get('anchors', {}).get(role, selection[role])


def baseline_records(settings, selection):
    """Retain each manual anchor's location and confirmed address families."""
    try:
        saved = json.loads((Path(settings['state']) / 'chain-cities.json').read_bytes())
    except FileNotFoundError:
        return {}
    return {role: item for role, item in saved.items()
            if role in ROLES and selection.get(role) and item['node'] == anchor(selection, role)}


def baselines(settings, selection):
    return {role: item['location'] for role, item in baseline_records(settings, selection).items()}


def catalog(routing, settings, source_settings, record):
    broker = routing.module(settings['source_tool'], 'chain_source')
    root = Path(source_settings['root'])
    selected = broker.selected(root)
    if broker.pending_revocation(root).get('source_id') == selected.name:
        raise ValueError('source revocation is in progress')
    worker, base, _, accepted, manifest = broker.local_source(source_settings, selected, 'proxy-only')
    nodes = {worker.node_identity(n): n for n in base['proxies'] if eligible(worker, n)}
    sources = {}
    registry = root / 'sources'
    pending = broker.pending_revocation(root).get('source_id')
    # Only the selected subscription supplies rules. A node in a different
    # subscription also binds the exact reviewed source revision and snapshot.
    for path in sorted(registry.iterdir()) if registry.is_dir() else ():
        if path.name in (selected.name, pending) or path.is_symlink():
            continue
        try:
            other = broker.source_path(root, path.name)
            _, data, _, approved, info = broker.local_source(source_settings, other, 'proxy-only')
            origin = dict(source_id=path.name, revision=info['revision'], accepted=approved.name)
            options = {sha(encode([origin, worker.node_identity(n)])): n
                       for n in data['proxies'] if eligible(worker, n)}
        except (OSError, KeyError, TypeError, ValueError):
            # Unaccepted, outdated and damaged registrations are ineligible.
            continue
        for identifier in options:
            sources[identifier] = origin
        nodes.update(options)
    version = sha(encode([record['boot_id'], record['routing_epoch'], record['routing_policy_digest'],
                          selected.name, manifest['revision'], accepted.name]))
    places = locations(settings, (node['server'] for node in nodes.values()))
    public = dict(binding=version, source=selected.name, nodes=[
        dict(id=identity, name=node['name'], protocol=node['type'],
             location=places.get(node['server']),
             source=sources.get(identity, {}).get('source_id', selected.name), udp=False)
        for identity, node in nodes.items()])
    if record.get('chain'):
        public['observed'] = baselines(settings, record['chain'])
    return public, nodes, worker, base, accepted, manifest, broker, sources


def rule_projection(worker, document):
    """Resolve the complete action of each referenced group, including nested groups."""
    actions = {node['name']: 'lf-remote' for node in document['proxies']}
    groups = {group['name']: group['proxies'] for group in document['proxy-groups']}
    if len(actions) != len(document['proxies']) or len(groups) != len(document['proxy-groups']) or actions.keys() & groups.keys():
        raise ValueError('ambiguous chain rules')
    for name in ('DIRECT', 'REJECT', 'REJECT-DROP'):
        if name in actions or name in groups:
            raise ValueError('ambiguous chain rules')
        actions[name] = name

    def resolve(target, seen):
        if target in actions:
            return actions[target]
        if target in seen or not groups.get(target) or len(seen) > 64:
            raise ValueError('ambiguous chain rules')
        options = {resolve(child, seen | {target}) for child in groups[target]}
        if len(options) != 1:
            raise ValueError('ambiguous chain rules')
        actions[target] = options.pop()
        return actions[target]

    result = []
    for rule in document['rules']:
        parts = rule.split(',')
        kind = parts[0].strip().upper()
        index = 1 if kind in ('MATCH', 'FINAL') else -1 if kind in (
            'NOT', 'OR', 'AND', 'SUB-RULE', 'DOMAIN-REGEX', 'PROCESS-NAME-REGEX', 'PROCESS-PATH-REGEX') else 2
        parts[index] = resolve(worker.rule_target(rule), set())
        result.append(','.join(parts))
    return result


def leaf(node, name):
    # Only the primary pinned IP is dialed. Keep SNI/Host and authentication
    # exactly as pinned. The host denies *all* other addresses of each leaf.
    return {k: v for k, v in node.items() if k not in ('lf-node-alternates', 'lf-source-server')} | {'name': name}


def endpoint(node):
    address = ipaddress.ip_address(node['server'])
    return (f'[{address}]' if address.version == 6 else str(address)) + ':' + str(node['port'])


def render(worker, base, policy, options, entry, exits, identity_entry=None):
    # Project the same effective Rules policy as single-hop routing. The
    # subscription renderer owns catch-all pruning, including nested groups.
    output = worker.load(worker.render(base, {}, policy, **options))
    rules = (['IN-NAME,lf-strict,lf-remote', 'MATCH,lf-remote'] if policy['lf-private-targets']['proxy-only']
             else rule_projection(worker, output))
    output['rules'] = ['IN-NAME,lf-identity,lf-identity-remote', *rules]
    output['proxies'] = [leaf(node, name) for node, name in zip(exits, ('lf-exit', 'lf-identity-exit'))]
    output['proxy-groups'] = [
        dict(name='lf-remote', type='select', proxies=['lf-exit']),
        dict(name='lf-identity-remote', type='select', proxies=[output['proxies'][-1]['name']])]
    output.pop('hosts', None)
    inbound = {'mode': 'rule', 'log-level': 'silent', 'ipv6': True,
               'proxies': [leaf(entry, 'lf-entry')], 'rules': ['MATCH,lf-entry'],
               'tunnels': [{'network': ['tcp'], 'address': f'{ENTRY}:{port}',
                            'target': endpoint(node), 'proxy': 'lf-entry'}
                           for port, node in zip(PORTS, exits)]}
    if identity_entry:
        # Each listener is bound to exactly one upstream, never a selector.
        inbound['proxies'].append(leaf(identity_entry, 'lf-identity-entry'))
        inbound['tunnels'][1]['proxy'] = 'lf-identity-entry'
        inbound['rules'] = ['MATCH,REJECT']
    return encode(inbound), yaml.safe_dump(output, sort_keys=True, allow_unicode=True).encode()


def preferences(routing, public, nodes, current, selection, request):
    """Automatic promotions retain the original manual node and ordered reserves."""
    items = {item['id']: item for item in public['nodes']}
    automatic = bool(os.environ.get('LF_CHAIN_CHECK_FD'))
    anchors, backups, claimed = {}, {}, set()
    for role in ROLES:
        active = selection.get(role)
        field = role + '_backup'
        if not active:
            if request.get(field):
                raise ValueError('invalid chain backup')
            continue
        preserve = automatic or active == current.get(role)
        anchor = current.get('anchors', {}).get(role, current.get(role)) if preserve else active
        if anchor not in items:
            raise ValueError('chain node unavailable')
        if anchor != active:
            anchors[role] = anchor
        fallback = current.get('backups', {}).get(role, []) if preserve else []
        reserves = request.get(field, fallback)
        if len(set(reserves)) != len(reserves) or anchor in reserves:
            raise ValueError('invalid chain backup')
        if reserves:
            backups[role] = reserves
        original = items[anchor]
        for identifier in dict.fromkeys([anchor, active, *reserves]):
            node = items.get(identifier)
            if not node or (identifier != anchor and (
                    not original['location'] or not node['location'] or node['source'] != original['source']
                    or node['location']['country'] != original['location']['country'])):
                raise ValueError('invalid chain backup')
            endpoints = routing.chain_peers(nodes[identifier])
            if not endpoints or claimed.intersection(endpoints):
                raise ValueError('overlapping chain endpoints')
            claimed.update(endpoints)
    return {key: value for key, value in [('anchors', anchors), ('backups', backups)] if value}


def plan(routing, settings, sources, record, target, request, egress=None):
    """Validate against the accepted bytes under the source lock, before entering C."""
    current = record.get('chain') or {}
    if (not isinstance(request, dict) or set(request) - {'action', *ROLES, 'binding'} - BACKUP_FIELDS
            or request.get('action', 'keep') not in ('on', 'off', 'keep')
            or any(not isinstance(v, str) for k, v in request.items() if k not in BACKUP_FIELDS)
            or any(not isinstance(request[k], list) or not all(isinstance(v, str) for v in request[k])
                   for k in request.keys() & BACKUP_FIELDS)):
        raise ValueError('invalid chain request')
    action = request.get('action', 'keep')
    if action != 'on' and ('entry' in request or 'exit' in request):
        raise ValueError('invalid chain request')
    if action in ('keep', 'off') and request and not current:
        raise ValueError('chain node unavailable')
    if action == 'off' or action == 'keep' and not current:
        if request.keys() & ({'identity', 'identity_entry'} | BACKUP_FIELDS):
            raise ValueError('identity requires a chain')
        fixed = egress or (record.get('single_egress') if current else record.get('egress_requested'))
        worker, options, version = routing.egress_catalog(settings, sources)
        if request.get('binding', version) != version:
            raise ValueError('chain catalog changed')
        if current and target == 'proxy-only':
            if not fixed or worker.select_pinned_egress(options, fixed) is None:
                raise ValueError('select a single exit before disabling the chain')
        return dict(chain=None, fixed=fixed)
    if settings.get('ip_tunnel') or egress or os.environ.get('LF_SOURCE_GENERATION'):
        raise ValueError('incompatible chain transport')
    public, nodes, worker, base, directory, manifest, broker, origins = catalog(routing, settings, sources, record)
    if request.get('binding', public['binding']) != public['binding']:
        raise ValueError('chain catalog changed')
    pair = request if action == 'on' else current
    identity = request.get('identity', current.get('identity') or record.get('identity_preference'))
    identity_entry = request.get('identity_entry', current.get('identity_entry') or record.get('identity_entry_preference'))
    if identity == 'follow':
        if request.get('identity_entry') not in (None, 'follow'):
            raise ValueError('identity requires a chain')
        identity = identity_entry = None
    if identity_entry == 'follow':
        identity_entry = None
    selected = dict(entry=pair.get('entry'), exit=pair.get('exit'))
    if identity is not None:
        selected['identity'] = identity
    if identity_entry is not None:
        if not identity:
            raise ValueError('identity requires a chain')
        selected['identity_entry'] = identity_entry
    if any(item not in nodes for item in selected.values()):
        raise ValueError('chain node unavailable')
    choices = preferences(routing, public, nodes, current, selected, request)
    leaves = {key: nodes[item] for key, item in selected.items()}
    seen, outer = set(), []
    for role, node in leaves.items():
        addresses = [item for item in routing.node_endpoints([node]) if item[2] == 'tcp']
        if not addresses or seen.intersection(addresses):
            raise ValueError('overlapping chain endpoints')
        seen.update(addresses)
        if role in ('entry', 'identity_entry'):
            outer.extend(x for x in addresses if x[1] == str(ipaddress.ip_address(node['server'])))
    policy = routing.read(settings['policies']['chain-' + target])
    options = broker.renderer_settings(sources)
    exits = [leaves[key] for key in ('exit', 'identity') if key in leaves]
    first, second = render(worker, base, policy, options, leaves['entry'], exits, leaves.get('identity_entry'))
    boundary = dict(outer=outer, denied=sorted(seen))
    chain = dict(selected, identity=identity, source=public['source'],
                 accepted=directory.name, entry_digest=sha(first), exit_digest=sha(second),
                 boundary=sha(encode(boundary)), **choices)
    others = {role: origins[identifier] for role, identifier in selected.items()
              if identifier in origins}
    if others:
        chain['origins'] = others
    return dict(chain=chain, first=first, second=second, boundary=boundary, fixed=selected['exit'],
                directory=directory, manifest=manifest, renderer=sha(encode(options)))


def cleanup(settings, *, keep_cities=False):
    runtime = Path(settings['runtime'])
    link = runtime / 'effective'
    if link.is_symlink() and link.readlink() == runtime / 'chain':
        link.unlink()
    for directory in (runtime / 'chain', Path(settings['chain']['runtime'])):
        if directory.exists():
            shutil.rmtree(directory)
    for name in ('chain-boundary.json', 'chain-watch.json', 'chain-checks.json'):
        (Path(settings['state']) / name).unlink(missing_ok=True)
    if not keep_cities:
        (Path(settings['state']) / 'chain-cities.json').unlink(missing_ok=True)
        (Path(settings['state']) / 'chain-fault.json').unlink(missing_ok=True)


def prepare(routing, settings, source_settings, stage, plan, record):
    runtime = Path(settings['runtime'])
    gid = grp.getgrnam('mihomo-core').gr_gid
    snapshots = runtime / 'snapshots'
    if snapshots.exists():
        snapshots.chmod(0o700)
    entry, output = Path(settings['chain']['runtime']), runtime / 'chain'
    stage.private_dir(entry, settings['chain']['uid'])
    stage.private_dir(output, gid)
    stage.write_private(entry / 'mihomo.yaml', plan['first'], settings['chain']['uid'])
    stage.write_private(output / 'mihomo.yaml', plan['second'], gid)
    old = plan['manifest']
    manifest = dict(schema=2, source_id=old['source_id'], revision=old['revision'], assets={},
                    local_routing=True, routing=record['routing_requested'], policy=record['routing_policy_digest'],
                    chain=record['chain'], yaml=sha(plan['second']), egress_id=record['egress_requested'],
                    renderer_settings=plan['renderer'])
    for name in source_settings['assets']:
        if name not in stage.ASSETS:
            raise ValueError('unexpected chain asset')
        data = stage.read_input(plan['directory'], name, 0)
        if old.get('assets', {}).get(name) != sha(data):
            raise ValueError('unapproved chain asset')
        stage.write_private(output / name, data, gid)
        manifest['assets'][name] = sha(data)
    stage.write_private(output / 'source-manifest.json', encode(manifest), gid)
    record['chain_snapshot'] = stage.snapshot_digest(output)
    routing.atomic(Path(settings['state']) / 'chain-boundary.json', plan['boundary'], 0o600)


def boundary(settings, record):
    raw = json.loads((Path(settings['state']) / 'chain-boundary.json').read_bytes())
    if sha(encode(raw)) != record['chain']['boundary']:
        raise ValueError('chain boundary differs')
    return raw


NS = 'lf-mihomo-entry'
WAN = 'lf-entry-wan'
LINK = 'lf-entry'
HOST = {4: '10.255.252.5', 6: 'fd46:6c66:656e:1::1'}
WAN_IP = {4: '10.255.252.6', 6: 'fd46:6c66:656e:1::2'}
LOCAL = '10.255.252.1'


def probe_sets(name, seconds, size=1):
    return ''.join(f'set {name}{family} {{ type ipv{family}_addr . inet_service; flags timeout; timeout {seconds}s; size {size}; }}\n'
                   for family in (4, 6))


TRIAL_SETS = probe_sets('trial', 7)
PREVIEW_SETS = probe_sets('preview', 24, 48)


def host_filter(settings, limits, strict, *, blocked=False):
    """Scrub untrusted marks, admit the exact physical socket, and deny core bypass."""
    core = json.dumps(settings['interface'])
    uplinks = '{ ' + ', '.join(map(json.dumps, settings['uplinks'])) + ' }'
    mark = settings['chain']['mark']
    before, checks, after = [], [], []
    for version, ip, _, port in limits['outer']:
        family, source = ('ip' if version == 4 else 'ip6'), WAN_IP[version]
        match = f'{family} saddr {source} {family} daddr {ip} tcp dport {port}'
        reply = (f'ct direction reply ct state established ct original {family} saddr {source} '
                 f'ct original {family} daddr {ip} ct protocol tcp ct original proto-dst {port}')
        before.extend([f'iifname "{WAN}" {match} meta mark set {mark} accept',
                       f'iifname {uplinks} {reply} meta mark set {mark} accept'])
        checks.extend([f'iifname "{WAN}" oifname {uplinks} {match} accept',
                       f'oifname "{WAN}" iifname {uplinks} {reply} accept'])
        after.extend([f'iifname "{WAN}" oifname {uplinks} ct original {family} saddr {source} '
                      f'{family} daddr {ip} tcp dport {port}', f'oifname "{WAN}" iifname {uplinks} {reply}'])
    # Autonomous trials never share their one slot with paired measurements.
    # Replacing the table revokes all previews across either transition.
    sets = ''
    if limits['outer']:
        sets = PREVIEW_SETS + (TRIAL_SETS if blocked else '')
        for lease in (('preview', 'trial') if blocked else ('preview',)):
            for version, family in ((4, 'ip'), (6, 'ip6')):
                source = WAN_IP[version]
                forward = (f'{family} saddr {source} {family} daddr . tcp dport @{lease}{version}')
                reverse = (f'ct direction reply ct state established ct original {family} saddr {source} '
                           f'ct protocol tcp ct original {family} daddr . ct original proto-dst @{lease}{version}')
                before.extend([f'iifname "{WAN}" {forward} meta mark set {mark} accept',
                               f'iifname {uplinks} {reverse} meta mark set {mark} accept'])
                checks.extend([f'iifname "{WAN}" oifname {uplinks} {forward} accept',
                               f'oifname "{WAN}" iifname {uplinks} {reverse} accept'])
                after.extend([f'iifname "{WAN}" oifname {uplinks} ct original {family} saddr {source} '
                              f'{family} daddr . tcp dport @{lease}{version}', f'oifname "{WAN}" iifname {uplinks} {reverse}'])
    before.append(f'iifname "{WAN}" counter drop')
    checks.extend([f'iifname "{WAN}" counter drop', f'oifname "{WAN}" counter drop'])
    if not limits['outer']:
        # C may have a missing or partially written boundary. In rules mode
        # the normal direct grants must not outlive the endpoint denylist.
        checks.extend([f'iifname {core} ct direction original counter drop',
                       f'oifname {core} ct direction reply counter drop'])
    for version, ip, _, port in limits['denied']:
        family = 'ip' if version == 4 else 'ip6'
        checks.append(f'iifname {core} {family} daddr {ip} meta l4proto {{ tcp, udp }} th dport {port} counter drop')
        checks.append(f'oifname {core} {family} saddr {ip} meta l4proto {{ tcp, udp }} th sport {port} counter drop')
    result = ('chain chain_mark { type filter hook prerouting priority -145; policy accept;\n '
              + '\n '.join(before) + '\n}\n'
              + 'chain chain_forward { type filter hook forward priority -6; policy accept;\n '
              + '\n '.join(checks) + '\n}\n')
    return sets + result, after if strict else []


def network(settings, record, up, module):
    """Only the host service holds CAP_NET_ADMIN. Both links disappear with the namespace."""
    import subprocess
    config = settings['chain']
    core = settings['topology']['namespace']
    def ip(*args, **options):
        return subprocess.run([config['ip'], *args], capture_output=True, text=True, timeout=5, **options)
    def checked(*args, **options):
        try:
            return ip(*args, check=True, **options)
        except subprocess.CalledProcessError as error:
            # The argv contains only local interface and route constants. Never
            # log nft input or stderr, which can contain subscription addresses.
            print('entry setup failed at ip ' + ' '.join(args), file=sys.stderr)
            raise ValueError('chain link setup failed') from error

    owner = Path(settings['state']) / 'entry-network-owner'
    namespace = Path('/run/netns', NS)
    if not up:
        if not owner.exists():
            return
        if namespace.exists():
            if owner.read_text() != str(namespace.stat().st_ino):
                raise ValueError('foreign entry namespace')
            # A service with a private mount tree may still hold a reference to
            # the old namespace. Delete both veth pairs before detaching it.
            for peer in ('lf-peer', 'lf-wan'):
                if ip('-n', NS, 'link', 'show', 'dev', peer).returncode == 0:
                    checked('-n', NS, 'link', 'delete', 'dev', peer)
            checked('netns', 'delete', NS)
        if Path('/run/netns', core).exists():
            if ip('-n', core, 'link', 'show', 'dev', 'lf-chain').returncode == 0:
                checked('-n', core, 'link', 'delete', 'dev', 'lf-chain')
            checked('netns', 'exec', core, settings['nft'], 'destroy', 'table', 'inet', 'lf_entry_link')
        owner.unlink()
        return
    if record.get('routing_phase') not in ('verifying', 'ready') or not record.get('chain'):
        raise ValueError('inactive chain')
    limits = boundary(settings, record)
    verify_entry(settings, record)
    if owner.exists():
        network(settings, record, False, module)
    if (namespace.exists() or ip('-n', core, 'link', 'show', 'dev', LINK).returncode == 0
            or ip('link', 'show', 'dev', WAN).returncode == 0):
        raise ValueError('chain link already in use')
    for version, prefix in ((4, '10.255.252.0/29'), (6, 'fd46:6c66:656e:1::/126')):
        if version == 6 and not settings['ipv6']:
            continue
        reserved = ipaddress.ip_network(prefix)
        for route in json.loads(checked('-j', f'-{version}', 'route', 'show', 'table', 'main').stdout):
            dst = route.get('dst', 'default')
            if dst != 'default' and reserved.overlaps(ipaddress.ip_network(dst, strict=False)):
                raise ValueError('chain address conflict')
    checked('netns', 'add', NS)
    owner.write_text(str(namespace.stat().st_ino))
    checked('-n', NS, 'link', 'set', 'lo', 'up')
    for device, peer, ns, tag in ((LINK, 'lf-peer', core, 1), (WAN, 'lf-wan', None, 3)):
        mac, other = [f'02:4c:46:65:00:{number:02x}' for number in (tag, tag + 1)]
        side = ['-n', ns] if ns else []
        checked(*side, 'link', 'add', device, 'address', mac, 'type', 'veth', 'peer', 'name', peer,
                'address', other, 'netns', NS)
        for prefix, dev, remote_mac, local in [(side, device, other, True), (['-n', NS], peer, mac, False)]:
            if ns and local:
                # Only the exit guest owns LOCAL and routes to ENTRY.
                vm = json.loads(Path(config['network']).read_bytes())
                link = module(vm['microvmNetworkModule'], 'vm_network')
                link.splice(vm, dev, link.CHAIN)
                continue
            checked(*prefix, 'link', 'set', dev, 'arp', 'off', 'up')
            for version in ([4] if ns or not settings['ipv6'] else [4, 6]):
                src, dst = (LOCAL, ENTRY) if ns else (HOST[version], WAN_IP[version])
                if not local:
                    src, dst = dst, src
                args = [*prefix, f'-{version}']
                checked(*args, 'addr', 'add', src + ('/30' if version == 4 else '/126'), 'dev', dev,
                        *(['nodad'] if version == 6 else []))
                checked(*args, 'neigh', 'replace', dst, 'lladdr', remote_mac, 'nud', 'permanent', 'dev', dev)
                if not local and not ns:
                    checked(*args, 'route', 'add', 'default', 'via', dst, 'dev', dev)
    ports = ', '.join(map(str, PORTS if record['chain']['identity'] else PORTS[:1]))
    probe = settings['exit_probe']['uid']
    rules = []
    for version, address, _, port in limits['outer']:
        family = 'ip' if version == 4 else 'ip6'
        rules.append(f'oifname "lf-wan" meta skuid {{ {config["uid"]}, {probe} }} {family} daddr {address} tcp dport {port} accept')
    outbound = '\n '.join(rules)
    script = f'''table inet entry {{
{TRIAL_SETS}{PREVIEW_SETS}
chain input {{ type filter hook input priority 0; policy drop;
 iifname "lo" accept
 iifname "lf-peer" ip saddr {LOCAL} ip daddr {ENTRY} tcp dport {{ {ports} }} accept
 iifname "lf-wan" ct direction reply ct state established accept
}}
chain output {{ type filter hook output priority 0; policy drop;
 meta skuid {config["uid"]} oifname "lo" tcp dport {READY_PORT} accept
 meta skuid {config["uid"]} oifname "lo" tcp sport {READY_PORT} accept
 oifname "lf-peer" ip saddr {ENTRY} ip daddr {LOCAL} ct direction reply ct state established accept
 {outbound}
 oifname "lf-wan" meta skuid {probe} ip daddr . tcp dport @trial4 accept
 oifname "lf-wan" meta skuid {probe} ip6 daddr . tcp dport @trial6 accept
 oifname "lf-wan" meta skuid {probe} ip daddr . tcp dport @preview4 accept
 oifname "lf-wan" meta skuid {probe} ip6 daddr . tcp dport @preview6 accept
}}
chain forward {{ type filter hook forward priority 0; policy drop; }}
}}
'''
    checked('netns', 'exec', NS, settings['nft'], '-f', '-', input=script)
    # No host forwarding rule is opened by this helper.
    checked('netns', 'exec', core, settings['nft'], '-f', '-', input=f'''table inet lf_entry_link {{
chain output {{ type filter hook output priority -5; policy accept;
 oifname "lo" meta skuid {probe} ip daddr 127.0.0.1 tcp dport {settings["validator_port"]} accept
 meta skuid {probe} counter drop
 oifname "{LINK}" counter drop
}}
chain input {{ type filter hook input priority -5; policy accept;
 iifname "{LINK}" counter drop
}}
chain forward {{ type filter hook forward priority -5; policy accept;
 iifname "{LINK}" counter drop
 oifname "{LINK}" counter drop
}}
}}
''')


def verify_entry(settings, record):
    path = Path(settings['chain']['runtime']) / 'mihomo.yaml'
    if sha(path.read_bytes()) != record['chain']['entry_digest']:
        raise ValueError('entry projection changed')


def entry_ready(settings, record):
    """Run as the entry UID in its namespace before reporting service startup."""
    import socket
    import time
    verify_entry(settings, record)
    expected = {f'02FCFF0A:{port:04X}' for port in (PORTS if record['chain']['identity'] else PORTS[:1])}
    expected.add(f'0100007F:{READY_PORT:04X}')
    end = time.monotonic() + 10
    actual = set()
    while time.monotonic() < end:
        actual = {row[1] for line in Path('/proc/net/tcp').read_text().splitlines()[1:]
                  if (row := line.split())[3] == '0A' and int(row[7]) == settings['chain']['uid']}
        if actual == expected:
            try:
                with socket.create_connection(('127.0.0.1', READY_PORT), timeout=.3) as client:
                    if client.recv(1) == b'1':
                        return
            except OSError:
                pass
        time.sleep(.05)
    raise ValueError('entry guest unavailable' if actual == expected else 'entry listeners missing')
