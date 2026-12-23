"""Fixed core topology, host policy rendering and read-only netns observations.

Only the host setup and mode coordinator modify host network objects. The
helper, core and observer enter the namespace through systemd before exec.
"""
from contextlib import ExitStack
import fcntl
import grp
import importlib.util
import ipaddress
import json
import os
from pathlib import Path
from queue import Queue
import re
import select
import shlex
import socket
import stat
import struct
import subprocess
import sys
import tempfile
from threading import Thread
import time


OBSERVATION_TIMEOUT = 2
MAX_OBSERVATION_SIZE = 1048576
PEER_CREDENTIALS = struct.Struct('iII')
ROUTE_PROTOCOL = '241'
TOPOLOGY_OWNER = Path('/run/mihomo-network-owner')
ROUTES_OWNER = Path('/run/mihomo-network-routes.json')
ROUTES_LOCK = Path('/run/mihomo-network-routes.lock')
PROXY_INTENT = Path('/run/proxy-mode/intent')
RESUME_REQUEST = Path('/run/proxy-mode/uplink-resume.json')
UPLINK_STATE = Path('/run/mihomo-core-uplink-watch/applied.json')
MAX_UPLINK_PEERS = 16
DEFAULT_DESTINATIONS = {4: '9.9.9.9', 6: '2620:fe::fe'}


class ObservationUnavailable(ValueError):
    """The kernel observation could not be completed."""


class ObservationMismatch(ValueError):
    """A trusted observer or a required kernel object failed authentication."""


def run(settings, program, *args, check=True, timeout=5, **kwargs):
    return subprocess.run([settings[program], *map(str, args)], text=True,
                          capture_output=True, check=check, timeout=timeout, **kwargs)


def module(name, settings):
    spec = importlib.util.spec_from_file_location(name, settings[name + 'Module'])
    result = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(result)
    return result


def remaining(deadline):
    value = deadline - time.monotonic()
    if value <= 0:
        raise TimeoutError('namespace observation deadline exhausted')
    return value


def peer_uid(stream):
    _, uid, _ = PEER_CREDENTIALS.unpack(
        stream.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, PEER_CREDENTIALS.size))
    return uid


def request(path, operation, deadline=None):
    """Ask the root-owned, capless observer for one fixed read-only operation."""
    deadline = time.monotonic() + OBSERVATION_TIMEOUT if deadline is None else deadline
    try:
        info = os.stat(path, follow_symlinks=False)
        parent = os.stat(Path(path).parent, follow_symlinks=False)
        if (info.st_uid != 0 or not stat.S_ISSOCK(info.st_mode) or parent.st_uid != 0
                or not stat.S_ISDIR(parent.st_mode) or parent.st_mode & 0o022):
            raise ObservationMismatch('unsafe namespace observer socket')
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as stream:
            stream.settimeout(remaining(deadline))
            stream.connect(path)
            if peer_uid(stream) != 0:
                raise ObservationMismatch('namespace observer is not root')
            stream.settimeout(remaining(deadline))
            stream.sendall(operation.encode() + b'\n')
            data = bytearray()
            while True:
                stream.settimeout(remaining(deadline))
                chunk = stream.recv(65536)
                if not chunk:
                    break
                data.extend(chunk)
                if len(data) > MAX_OBSERVATION_SIZE:
                    raise ObservationUnavailable('oversized namespace observation')
        result = json.loads(data)
    except (OSError, UnicodeError, json.JSONDecodeError, RecursionError, struct.error) as error:
        raise ObservationUnavailable(f'namespace observation unavailable: {error}') from error
    if not isinstance(result, dict):
        raise ObservationUnavailable('invalid namespace observation')
    if result.get('ok') is True:
        return result
    detail = str(result.get('detail', 'unknown'))[:512]
    if result.get('status') == 'mismatch':
        raise ObservationMismatch(detail)
    raise ObservationUnavailable('namespace observation unavailable: ' + detail)


def observe_connection(stream, uids, operations, mismatch):
    deadline = time.monotonic() + OBSERVATION_TIMEOUT
    try:
        uid = peer_uid(stream)
        if uid not in uids:
            raise ObservationMismatch('caller is not authorized for this observer socket')
        operation = bytearray()
        while len(operation) < 32 and not operation.endswith(b'\n'):
            stream.settimeout(remaining(deadline))
            chunk = stream.recv(32 - len(operation))
            if not chunk:
                return
            operation.extend(chunk)
        operation = bytes(operation)
        handler = operations.get(operation)
        if handler is None or (operation == b'uplink-peers\n' and uid != 0):
            raise ObservationMismatch('operation is not authorized for this observer socket')
        payload = json.dumps({'ok': True, **handler(deadline)}).encode()
        if len(payload) > MAX_OBSERVATION_SIZE:
            raise ObservationUnavailable('oversized namespace observation')
    except (ObservationMismatch, mismatch) as error:
        payload = json.dumps({'ok': False, 'status': 'mismatch', 'detail': str(error)[:512]}).encode()
    except (OSError, ValueError, TypeError, KeyError, subprocess.SubprocessError, struct.error) as error:
        payload = json.dumps({'ok': False, 'detail': str(error)[:512]}).encode()
    try:
        stream.settimeout(remaining(deadline))
        stream.sendall(payload)
    except OSError:
        pass


def observe_worker(server, uids, operations, mismatch, failures):
    try:
        while True:
            stream, _ = server.accept()
            with stream:
                observe_connection(stream, uids, operations, mismatch)
    except Exception as error:
        failures.put(error)


def uplink_peers(uid, deadline):
    peers = {4: set(), 6: set()}
    for family in (4, 6):
        suffix = '' if family == 4 else '6'
        for protocol in ('tcp', 'udp'):
            with Path(f'/proc/net/{protocol}{suffix}').open() as table:
                next(table, '')
                for line in table:
                    remaining(deadline)
                    fields = line.split()
                    if len(fields) < 10 or fields[7] != str(uid) or fields[3] != '01':
                        continue
                    endpoint, port = fields[2].split(':')
                    if port == '0000':
                        continue
                    packed = b''.join(int(endpoint[i:i + 8], 16).to_bytes(4, sys.byteorder)
                                      for i in range(0, len(endpoint), 8))
                    address = ipaddress.ip_address(packed)
                    address = getattr(address, 'ipv4_mapped', None) or address
                    if not (address.is_loopback or address.is_link_local or address.is_unspecified):
                        addresses = peers[address.version]
                        if len(addresses) < MAX_UPLINK_PEERS:
                            addresses.add(str(address))
                    if len(peers[family]) >= MAX_UPLINK_PEERS:
                        break
            if len(peers[family]) >= MAX_UPLINK_PEERS:
                break
    return {str(family): sorted(addresses) for family, addresses in peers.items()}


def kernel_operations(settings, listeners, tun):

    def listener_snapshot(deadline):
        sockets = listeners.snapshot(settings['ss'], {'tcp', 'udp'}, deadline=deadline)
        return {'sockets': [dict(item, namespace=True) for item in sockets]}

    def tun_snapshot(deadline):
        tun.check({'ip': settings['ip'], 'device': settings['interface'], 'table': settings['table'],
                   'ipv6': settings['ipv6'], 'uids': [0, settings['desktopUid']]}, deadline=deadline)
        return {}

    def strict_snapshot(deadline):
        endpoints = {f'0100007F:{port:04X}' for port in (
            settings['ports']['mihomoStrict'], settings['ports'].get('mihomoIdentity', 7899))}
        selected, size = [], 0
        with Path('/proc/net/tcp').open() as table:
            header = table.readline()
            if not header:
                raise ObservationUnavailable('missing kernel TCP observation')
            for line in table:
                remaining(deadline)
                fields = line.split()
                if len(fields) < 10:
                    raise ObservationUnavailable('incomplete kernel TCP observation')
                if fields[1] in endpoints and fields[3] == '01':
                    size += len(line)
                    if size > MAX_OBSERVATION_SIZE:
                        raise ObservationUnavailable('oversized kernel TCP observation')
                    selected.append(line)
        return {'table': header + ''.join(selected)}

    def peers(deadline):
        return {'peers': uplink_peers(settings['coreUid'], deadline)}

    return listener_snapshot, tun_snapshot, strict_snapshot, peers


def observe(settings):
    listeners, tun = module('listeners', settings), module('tun', settings)
    if settings.get('microvmEnabled'):
        remote = module('microvmNetwork', settings)
        def relay(operation):
            def invoke(deadline):
                try:
                    return remote.observe(settings, operation, deadline)
                except remote.Mismatch as error:
                    raise ObservationMismatch(str(error)) from error
            return invoke
        listener_snapshot, tun_snapshot, strict_snapshot, peers = map(
            relay, ('listeners', 'tun', 'strict-tcp4', 'uplink-peers'))
    else:
        listener_snapshot, tun_snapshot, strict_snapshot, peers = kernel_operations(settings, listeners, tun)

    trusted_uids = {0, settings['relayUid']}
    relay_gid = grp.getgrnam('gost').gr_gid
    listener_operations = {b'listeners\n': listener_snapshot}
    # Each endpoint has its own accept queue and workers. The strict relay can
    # receive bursts of browser connections without consuming supervision slots.
    endpoints = [
        (settings['observer'], 0o666, 4, 2, {0, settings['desktopUid']}, listener_operations),
        (settings['supervisorObserver'], 0o660, 8, 3, trusted_uids,
         {**listener_operations, b'tun\n': tun_snapshot,
          b'uplink-peers\n': peers}),
        (settings['strictObserver'], 0o660, 16, 2, trusted_uids, {b'strict-tcp4\n': strict_snapshot}),
    ]
    failures = Queue()
    with ExitStack() as stack:
        for path, mode, backlog, workers, uids, operations in endpoints:
            Path(path).unlink(missing_ok=True)
            server = stack.enter_context(socket.socket(socket.AF_UNIX, socket.SOCK_STREAM))
            server.bind(path)
            if mode == 0o660:
                os.chown(path, -1, relay_gid)
            os.chmod(path, mode)
            server.listen(backlog)
            for _ in range(workers):
                Thread(target=observe_worker, args=(server, uids, operations, tun.TunMismatch, failures),
                       daemon=True).start()
        raise failures.get()


def validate(settings):
    for name in ('interface', 'peer', 'namespace'):
        if not re.fullmatch(r'[a-zA-Z0-9_.-]{1,15}', settings[name]):
            raise ValueError('invalid fixed core object')
    for key in ('private4', 'private6', 'localTargets', 'routeExclude', 'nat64'):
        for value in settings[key]:
            ipaddress.ip_network(value, strict=True)
    for port in settings['ports'].values():
        if type(port) is not int or not 1 <= port <= 65535:
            raise ValueError('invalid fixed port')
    for family, prefix in ((4, 30), (6, 64)):
        network = ipaddress.ip_network(settings[f'subnet{family}'], strict=True)
        host, core = (ipaddress.ip_address(settings[f'{side}{family}']) for side in ('host', 'core'))
        private = ('10.0.0.0/8', '172.16.0.0/12', '192.168.0.0/16') if family == 4 else ('fc00::/7',)
        if (network.version != family or network.prefixlen != prefix or host == core
                or host not in network or core not in network
                or not any(network.version == ipaddress.ip_network(cidr).version
                           and network.subnet_of(ipaddress.ip_network(cidr)) for cidr in private)
                or host in (network.network_address, network.broadcast_address)
                or core in (network.network_address, network.broadcast_address)):
            raise ValueError('coreLink requires distinct usable private veth endpoints in its /30 and /64')
    macs = [settings[key].lower() for key in ('hostMac', 'coreMac')]
    if (len(set(macs)) != 2 or any(not re.fullmatch(r'(?:[0-9a-f]{2}:){5}[0-9a-f]{2}', mac)
            or int(mac[:2], 16) & 3 != 2 for mac in macs)):
        raise ValueError('coreLink MAC addresses must be distinct locally administered unicast addresses')


def check_overlap(s, routes_by_family=None, addresses=None):
    """Never take an existing LAN/VPN prefix for our internal point-to-point link."""
    networks = [ipaddress.ip_network(s['subnet4'])]
    if s['ipv6']:
        networks.append(ipaddress.ip_network(s['subnet6']))
    if addresses is None:
        addresses = json.loads(run(s, 'ip', '-j', 'address', 'show').stdout)
    for item in addresses:
        if item['ifname'] == s['interface']:
            continue
        for address in item.get('addr_info', []):
            value = ipaddress.ip_network(f'{address["local"]}/{address["prefixlen"]}', strict=False)
            if any(value.version == net.version and value.overlaps(net) for net in networks):
                raise ValueError('coreLink overlaps an existing interface address; configure a different internal subnet')
    for net in networks:
        routes = (routes_by_family[net.version] if routes_by_family is not None else
                  json.loads(run(s, 'ip', '-j', f'-{net.version}', 'route', 'show', 'table', 'all').stdout))
        for item in routes:
            destination = item.get('dst', 'default')
            if (destination == 'default' or item.get('dev') == s['interface']
                    or str(item.get('table', 'main')) == str(s['table'])
                    or str(item.get('type')) in ('throw', '9')):
                continue
            value = ipaddress.ip_network(destination, strict=False)
            if value.version == net.version and value.overlaps(net):
                raise ValueError('coreLink overlaps an existing route; configure a different internal subnet')


def render(settings, destination):
    validate(settings)
    s, p = settings, settings['ports']
    core_link_bit = s['coreLinkConnmarkBit']
    device = json.dumps(s['interface'])
    c4, c6, h4, h6 = (s[key] for key in ('core4', 'core6', 'host4', 'host6'))
    reserved = ', '.join(map(str, [53, p['mihomoMixed'], p['mihomoStrict'], p.get('mihomoIdentity', 7899), p['mihomoDns'],
        p['mihomoTproxy'], p['gostHttp'], p['gostRedirect'], p['dnsmasq'], p['unbound'],
        p['socketGuestDns'], p.get('identityValidator', 1064), p.get('identityTransport', 1065), p['coreDnsTransport'], p['coreDnsBootstrapTransport'], p['coreLoopback'],
        *(p[name] for name in ('coreRealDns', 'unboundInfrastructure', 'coreInfrastructureDns') if name in p)]))
    inlets = ', '.join(map(str, [p['mihomoMixed'], p['mihomoStrict'], p.get('mihomoIdentity', 7899), p['mihomoDns']]))
    unsafe4 = ['0.0.0.0/8', '127.0.0.0/8', '169.254.169.254/32', '169.254.170.2/32',
               '100.100.100.200/32', '192.0.0.0/24', '198.18.0.0/15', '224.0.0.0/4', '240.0.0.0/4', s['fake']]
    unsafe6 = ['::/96', '::ffff:0:0/96', '::1/128', 'fd00:ec2::254/128', 'fec0::/10', 'ff00::/8', '64:ff9b:1::/48',
               '2001::/32', '2002::/16', *s['nat64']]
    def values(items):
        return '{ ' + ', '.join(dict.fromkeys(items)) + ' }'
    def local(family):
        return [value for value in s['localTargets'] if ipaddress.ip_network(value).version == family]
    def permitted_loop(family):
        address = ipaddress.ip_address('127.0.0.1' if family == 4 else '::1')
        return any(address in ipaddress.ip_network(value) for value in local(family))
    def grant(reply=False):
        field = (lambda f: f'ct original {f} daddr') if reply else (lambda f: f'{f} daddr')
        transport = 'ct protocol { tcp, udp }' if reply else 'meta l4proto { tcp, udp }'
        result = []
        for family, unsafe, private in [(4, unsafe4, s['private4']), (6, unsafe6, s['private6'])]:
            f = 'ip' if family == 4 else 'ip6'
            result.append(f'{field(f)} {values(unsafe)} counter drop')
            if local(family):
                result.append(f'{field(f)} {values(local(family))} {transport} return')
            result.append(f'{field(f)} != {values(private + unsafe)} {transport} return')
        result.append('counter drop')
        return '\n'.join(result)
    magic = ''
    if s['magicDns']:
        m = s['magicDns']
        magic = f'oifname {json.dumps(m["interface"])} ip daddr {m["address"]} meta l4proto {{ tcp, udp }} th dport 53 return'
    # Opportunistic DNS is sent back to the filtered host gateway; it never
    # becomes a new core-wide plaintext uplink exception.
    strict_dns = f'{magic}\nmeta l4proto {{ tcp, udp }} th dport 53 counter drop'
    result = {
        'filter.nft': f'''
chain lf_core_scrub {{
 type filter hook prerouting priority -310; policy accept;
 iifname {device} meta mark set 0
 iifname "lf-entry-wan" meta mark set 0
}}
chain lf_core_path {{
 type filter hook postrouting priority -5; policy accept;
 oifname {device} ct direction original meta l4proto {{ tcp, udp }} ct mark set ct mark | {core_link_bit:#010x}
}}
chain lf_core_egress {{
 {strict_dns}
 {grant()}
}}
chain lf_core_return {{
 {grant(True)}
}}
chain lf_core_forward_guard {{
 type filter hook forward priority -5; policy accept;
 iifname {device} ct direction reply ct state established,related ct mark & {core_link_bit:#010x} != 0 accept
 iifname {device} ct direction reply counter drop
 iifname {device} ip saddr {c4} jump lf_core_egress
 iifname {device} ip saddr {c4} accept
 iifname {device} ip6 saddr {c6} jump lf_core_egress
 iifname {device} ip6 saddr {c6} accept
 iifname {device} counter drop
 oifname {device} ct direction reply ct original ip saddr {c4} jump lf_core_return
 oifname {device} ct direction reply ct original ip6 saddr {c6} jump lf_core_return
}}
chain lf_core_input {{
 # Host input is reserved for replies on flows that the host sent through this veth.
 ct direction reply ct state established,related ct mark & {core_link_bit:#010x} != 0 accept
 counter drop
}}
chain lf_core_alias_guard {{
 type filter hook output priority -199; policy accept;
 ct direction reply ct state established,related accept
 meta skuid != 0 ip daddr {{ {h4}, {c4} }} counter drop
 meta skuid != 0 ip6 daddr {{ {h6}, {c6} }} counter drop
}}
chain lf_core_route_guard {{
 type filter hook postrouting priority -6; policy accept;
 ip daddr {c4} oifname != {device} counter drop
 ip6 daddr {c6} oifname != {device} counter drop
}}
''',
        'nat4.nft': f'''
chain lf_core_inlet {{
 type nat hook output priority -110; policy accept;
 ip daddr 127.0.0.1 meta l4proto {{ tcp, udp }} th dport {{ {inlets} }} dnat to {c4}
}}
chain lf_core_snat {{
 type nat hook postrouting priority 99; policy accept;
 oifname {device} ip daddr {c4} ip saddr 127.0.0.0/8 snat to {h4}
 iifname {device} ip saddr {c4} oifname != {device} masquerade
 iifname "lf-entry-wan" ip saddr 10.255.252.6 masquerade
}}
''',
        'nat6.nft': f'''
chain lf_core_inlet {{
 type nat hook output priority -110; policy accept;
 ip6 daddr ::1 meta l4proto {{ tcp, udp }} th dport {{ {inlets} }} dnat to {c6}
}}
chain lf_core_snat {{
 type nat hook postrouting priority 99; policy accept;
 oifname {device} ip6 daddr {c6} ip6 saddr ::1 snat to {h6}
 iifname {device} ip6 saddr {c6} oifname != {device} masquerade
 iifname "lf-entry-wan" ip6 saddr fd46:6c66:656e:1::2 masquerade
}}
''',
    }
    guest_tproxy = '\n'.join(
        f'iifname {json.dumps(s["peer"])} ip saddr {values([c for c in guest["sources"] if ":" not in c])} '
        f'ip daddr != {values(s["private4"] + ["127.0.0.0/8"])} meta l4proto {{ tcp, udp }} '
        f'tproxy to :{p["mihomoTproxy"]} meta mark set 0x233 accept'
        for guest in s['guests'] if any(':' not in value for value in guest['sources']))
    dns4_selector = f'ip daddr != {s["magicDns"]["address"]} ' if s['magicDns'] else ''
    dns_out4 = (f'{dns4_selector}tcp dport 53 dnat to 127.0.0.1:{p["coreLoopback"]}\n'
                f'{dns4_selector}udp dport 53 dnat to 127.0.0.1')
    dns_out6 = (f'tcp dport 53 dnat to [::1]:{p["coreLoopback"]}\n'
                f'udp dport 53 dnat to ::1')
    validator_rules, validator_local = [], {4: '', 6: ''}
    if s.get('localDnssec'):
        uid = s['validatorUid']
        rule = (f'meta skuid {uid} ip daddr 127.0.0.1 tcp dport '
                f'{{ {p["coreDnsTransport"]}, {p["coreDnsBootstrapTransport"]}, {p.get("identityTransport", 1065)} }}')
        validator_rules.append(rule + ' accept')
        validator_local[4] = rule + ' return'
        validator_rules += [f'meta skuid {uid} oifname lo ct direction reply '
                            f'meta l4proto {{ tcp, udp }} th sport {{ {p["unbound"]}, {p["socketGuestDns"]}, {p.get("identityValidator", 1064)} }} accept',
                            f'meta skuid {uid} counter drop']
    validator_policy = ('table inet lf_core_dns { chain output { '
        'type filter hook output priority -199; policy accept;\n' + '\n'.join(validator_rules) + '\n}\n}\n') if validator_rules else ''
    result['namespace.nft'] = f'''
destroy table inet lf_core_dns
{validator_policy}
destroy table ip lf_core_inlets
table ip lf_core_inlets {{
 chain ingress {{ type nat hook prerouting priority -120; policy accept;
  ip daddr {c4} meta l4proto {{ tcp, udp }} th dport {{ {inlets} }} dnat to 127.0.0.1
 }}
 chain loopback {{ type nat hook output priority -120; policy accept;
  {validator_local[4]}
  {dns_out4 if not s['strictDns'] else ''}
  {'ip daddr 127.0.0.1 tcp dport != { ' + reserved + ' } redirect to :' + str(p['coreLoopback']) if permitted_loop(4) else ''}
 }}
 chain source {{ type nat hook postrouting priority 100; policy accept;
  oifname {json.dumps(s['peer'])} ip daddr {h4} ip saddr 127.0.0.0/8 snat to {c4}
 }}
 chain guest {{ type filter hook prerouting priority -160; policy accept;
  {guest_tproxy}
 }}
}}
destroy table ip6 lf_core_inlets
table ip6 lf_core_inlets {{
 chain ingress {{ type nat hook prerouting priority -120; policy accept;
  ip6 daddr {c6} meta l4proto {{ tcp, udp }} th dport {{ {inlets} }} dnat to ::1
 }}
 chain loopback {{ type nat hook output priority -120; policy accept;
  {validator_local[6]}
  {dns_out6 if not s['strictDns'] else ''}
  {'ip6 daddr ::1 tcp dport != { ' + reserved + ' } redirect to :' + str(p['coreLoopback']) if permitted_loop(6) else ''}
 }}
 chain source {{ type nat hook postrouting priority 100; policy accept;
  oifname {json.dumps(s['peer'])} ip6 daddr {h6} ip6 saddr ::1 snat to {c6}
 }}
}}
destroy table inet lf_core_local_udp
table inet lf_core_local_udp {{
 chain receive {{ type filter hook prerouting priority -151; policy accept;
  iifname lo meta mark {s['loopbackReplyMark']} accept
  {'iifname lo ip daddr 127.0.0.1 udp dport 53 tproxy ip to 127.0.0.1:' + str(p['coreLoopback']) + ' accept' if not s['strictDns'] else ''}
  {'iifname lo ip daddr 127.0.0.1 udp dport != { ' + reserved + ' } tproxy ip to 127.0.0.1:' + str(p['coreLoopback']) + ' accept' if permitted_loop(4) else ''}
  {'iifname lo ip6 daddr ::1 udp dport 53 tproxy ip6 to [::1]:' + str(p['coreLoopback']) + ' accept' if not s['strictDns'] and s['ipv6'] else ''}
  {'iifname lo ip6 daddr ::1 udp dport != { ' + reserved + ' } tproxy ip6 to [::1]:' + str(p['coreLoopback']) + ' accept' if permitted_loop(6) and s['ipv6'] else ''}
 }}
}}
'''
    output = Path(destination)
    output.mkdir()
    for name, text in result.items():
        (output / name).write_text(text)


def teardown(s):
    """Retire only the topology owned by this service, including on rollback."""
    validate(s)
    namespace, device = s['namespace'], s['interface']
    ns_path = Path(s['namespacePath'])
    owner = TOPOLOGY_OWNER
    present = Path('/sys/class/net', device).exists()
    if not owner.exists():
        if ns_path.exists() or present:
            raise ValueError('core network objects exist without the managed ownership marker; stop the previous helper first')
        return
    if present:
        link = json.loads(run(s, 'ip', '-j', '-d', 'link', 'show', 'dev', device).stdout)
        if (len(link) != 1 or link[0].get('linkinfo', {}).get('info_kind') != 'veth'
                or link[0].get('address', '').lower() != s['hostMac'].lower()):
            raise ValueError('refusing to remove a foreign or legacy core interface')
    routes(s, False)
    # Delete the verified veth while the namespace still pins its peer.
    # Releasing the last netns reference first races kernel peer teardown.
    if present:
        run(s, 'ip', 'link', 'delete', device)
    if ns_path.exists():
        run(s, 'ip', 'netns', 'delete', namespace)
    owner.unlink()


def setup(s, policy):
    validate(s)
    check_overlap(s)
    teardown(s)
    namespace, device = s['namespace'], s['interface']
    owner = TOPOLOGY_OWNER
    owner.write_text('fixed core topology v2\n')
    run(s, 'ip', 'netns', 'add', namespace)
    run(s, 'ip', 'link', 'add', device, 'address', s['hostMac'], 'type', 'veth',
        'peer', 'name', s['peer'], 'address', s['coreMac'])
    run(s, 'ip', 'link', 'set', s['peer'], 'netns', namespace)
    for n, dev, four, six in [(None, device, s['host4'], s['host6']),
                             (namespace, s['peer'], s['core4'], s['core6'])]:
        prefix = ['-n', n] if n else []
        run(s, 'ip', *prefix, 'addr', 'add', four + '/30', 'dev', dev)
        if s['ipv6']:
            run(s, 'ip', *prefix, '-6', 'addr', 'add', six + '/64', 'dev', dev, 'nodad')
        run(s, 'ip', *prefix, 'link', 'set', dev, 'mtu', s['mtu'], 'up')
    host_mac = json.loads(run(s, 'ip', '-j', 'link', 'show', device).stdout)[0]['address']
    core_mac = json.loads(run(s, 'ip', '-n', namespace, '-j', 'link', 'show', s['peer']).stdout)[0]['address']
    for n, dev, four, six, mac in [(None, device, s['core4'], s['core6'], core_mac),
                                  (namespace, s['peer'], s['host4'], s['host6'], host_mac)]:
        prefix = ['-n', n] if n else []
        # Toggling NOARP flushes the neighbour table. Pin entries afterwards.
        run(s, 'ip', *prefix, 'link', 'set', dev, 'arp', 'off')
        for family, address in [(4, four)] + ([(6, six)] if s['ipv6'] else []):
            run(s, 'ip', *prefix, f'-{family}', 'neigh', 'replace', address, 'lladdr', mac,
                'nud', 'permanent', 'dev', dev)
    # Only the fixed veth accepts loopback DNAT; no physical interface changes.
    run(s, 'sysctl', '-w', f'net.ipv4.conf.{device}.route_localnet=1',
        f'net.ipv4.conf.{device}.rp_filter=0', f'net.ipv6.conf.{device}.accept_ra=0')
    run(s, 'ip', 'netns', 'exec', namespace, s['sysctl'], '-w',
        f'net.ipv4.conf.{s["peer"]}.route_localnet=1', 'net.ipv4.ip_forward=1',
        'net.ipv4.ip_unprivileged_port_start=0',
        'net.ipv4.conf.all.rp_filter=0', 'net.ipv4.conf.default.rp_filter=0',
        # The guest TPROXY mark routes destinations to lo only. A reverse
        # lookup with the same mark misclassifies the guest source as local.
        'net.ipv4.conf.all.src_valid_mark=0', 'net.ipv4.conf.default.src_valid_mark=0',
        f'net.ipv4.conf.{s["peer"]}.src_valid_mark=0',
        'net.ipv6.conf.all.forwarding=1')
    run(s, 'ip', '-n', namespace, 'link', 'set', 'lo', 'up')
    for family, gateway in [(4, s['host4'])] + ([(6, s['host6'])] if s['ipv6'] else []):
        run(s, 'ip', '-n', namespace, f'-{family}', 'route', 'add', 'default', 'via', gateway)
    if s.get('microvmEnabled'):
        module('microvmNetwork', s).setup(s)
        routes(s, False)
        return
    run(s, 'ip', 'netns', 'exec', namespace, s['nft'], '-f', policy)
    if s['guests']:
        run(s, 'ip', '-n', namespace, 'rule', 'add', 'pref', '100', 'fwmark', '0x233', 'lookup', '100')
        run(s, 'ip', '-n', namespace, 'route', 'add', 'local', 'default', 'dev', 'lo', 'table', '100')
    routes(s, False)


def rule_specs(policy):
    # Keep the core's own transport from falling through into the TUN table
    # if the main table no longer has a route to an upstream.
    selectors = [('iif', policy['interface'], 'lookup', 'main'),
                 ('iif', policy['interface'], 'unreachable'),
                 ('fwmark', policy['coreMark'], 'lookup', 'main'),
                 ('fwmark', policy['tailscaleMark'], 'lookup', 'main')]
    selectors.extend(('uidrange', f'{uid}-{uid}', 'lookup', 'main') for uid in policy['bypassUids'])
    selectors.append(('lookup', policy['table']))
    return [(policy['rule'] + index, selector) for index, selector in enumerate(selectors)]


def route_specs(policy, family):
    table = str(policy['table'])
    owns = {'table': table, 'protocol': ROUTE_PROTOCOL}
    default = dict(owns, dst='default', gateway=str(ipaddress.ip_address(policy[f'core{family}'])),
                   dev=policy['interface'], flags=['onlink'])
    yield default, ('default', 'via', default['gateway'], 'dev', default['dev'], 'onlink')
    for prefix in dict.fromkeys(policy['routeExclude']):
        network = ipaddress.ip_network(prefix)
        if network.version == family:
            yield dict(owns, dst=str(network), type='throw'), ('throw', str(network))


def route_identity(record, family):
    route = dict(record)
    route['table'] = str(route.get('table', 'main'))
    if 'protocol' in route:
        route['protocol'] = str(route['protocol'])
    if route['dst'] != 'default':
        route['dst'] = str(ipaddress.ip_network(route['dst'], strict=False))
    if route.get('flags') == []:
        route.pop('flags')
    if str(route.get('type')) in ('unicast', '1'):
        route.pop('type')
    if str(route.get('type')) in ('throw', '9'):
        route['type'] = 'throw'
        if route.get('dev') == 'lo':
            route.pop('dev')
    if route.get('metric') == (1024 if family == 6 else 0):
        route.pop('metric')
    if route.get('pref') == 'medium':
        route.pop('pref')
    return route


def atomic_json(path, value):
    with tempfile.NamedTemporaryFile(mode='w', dir=path.parent, prefix='.' + path.name,
                                     delete=False) as stream:
        temporary = Path(stream.name)
        try:
            json.dump(value, stream)
            stream.flush()
            os.replace(temporary, path)
        finally:
            temporary.unlink(missing_ok=True)


def route_plan(family, current, previous, rule_rows, route_rows, rpdb):
    specs = rule_specs(current) if current and (family == 4 or current['ipv6']) else []
    expected = [(rpdb.expected(priority, (*args, 'protocol', ROUTE_PROTOCOL)), args)
                for priority, args in specs]
    retired = [(rpdb.expected(priority, (*args, 'protocol', ROUTE_PROTOCOL)), args)
               for policy in previous if family == 4 or policy['ipv6'] for priority, args in rule_specs(policy)]

    commands = []
    active_priorities = {rule['priority'] for rule, _ in expected}
    for row in rule_rows:
        if row['priority'] in active_priorities and not any(row == rule for rule, _ in expected + retired):
            raise ValueError(f"IPv{family} foreign policy rule at priority {row['priority']}: {row}")
    for rule, args in retired:
        if any(rule == wanted for wanted, _ in expected):
            continue
        count = rpdb.rule_deletions(family, rule, rule_rows)
        for _ in range(count):
            action = ('type', 'unicast') if 'table' in rule else ()
            commands.append(('rule', 'del', 'pref', rule['priority'], *args, *action, 'protocol', ROUTE_PROTOCOL))
            rule_rows.remove(rule)

    targets = list(route_specs(current, family)) if specs else []
    old_routes = [(route, args) for policy in previous if family == 4 or policy['ipv6']
                  for route, args in route_specs(policy, family)]
    route_rows = [route_identity(row, family) for row in route_rows]
    if specs:
        for row in route_rows:
            if row['table'] != str(current['table']):
                continue
            if not any(row == route for route, _ in targets + old_routes):
                raise ValueError(f"IPv{family} foreign route in table {current['table']}: {row}")
    for route, args in old_routes:
        if route in route_rows and not any(route == wanted for wanted, _ in targets):
            keys = ('table', 'protocol', 'dst', 'type', 'gateway', 'dev')
            if any(other != route and all(other.get(key) == route.get(key) for key in keys) for other in route_rows):
                raise ValueError(f"IPv{family} ambiguous route in table {route['table']}: {route['dst']}")
            commands.append(('route', 'del', *args, 'table', route['table'], 'proto', ROUTE_PROTOCOL))
            route_rows.remove(route)
    for route, args in targets:
        if route not in route_rows:
            commands.append(('route', 'replace', *args, 'table', route['table'], 'proto', ROUTE_PROTOCOL))
    # Install the bypass and unreachable rules before the catch-all.
    for rule, args in expected:
        if rule not in rule_rows:
            commands.append(('rule', 'add', 'pref', rule['priority'], *args, 'protocol', ROUTE_PROTOCOL))
    return commands


def fake_route_plan(s, enabled, previous, observations):
    """Keep the fake-IP host route on the managed veth only while proxy routing is on."""
    fake = s.get('fake')
    if not fake:
        return []
    interface, gateway = s['interface'], s['core4']
    destination = str(ipaddress.ip_network(fake, strict=False))

    def owned(row):
        # Previous generations used the implicit boot protocol, which ip
        # usually omits. Only adopt that original unicast route at metric 0.
        return (row.get('dev') == interface and row.get('gateway') == gateway
                and 'type' not in row and 'metric' not in row
                and row.get('protocol', '3') in ('3', 'boot', ROUTE_PROTOCOL))

    old_destinations = {destination}
    for policy in previous:
        value = policy.get('fake')
        if value and policy.get('interface') == interface and policy.get('core4') == gateway:
            old_destinations.add(str(ipaddress.ip_network(value, strict=False)))
    rows = [route_identity(row, 4) for row in observations
            if str(row.get('table', 'main')) in ('main', '254')]
    commands = []
    for dst in sorted(old_destinations):
        matches = [row for row in rows if row['dst'] == dst]
        if enabled and dst == destination:
            foreign = [row for row in matches if not owned(row)]
            if foreign:
                raise ValueError(f"IPv4 foreign route for fake-IP pool: {foreign[0]}")
            if not matches:
                commands.append(('route', 'add', dst, 'via', gateway, 'dev', interface, 'proto', ROUTE_PROTOCOL))
        else:
            for row in matches:
                if owned(row):
                    commands.append(('route', 'del', dst, 'via', gateway, 'dev', interface,
                                     'proto', row.get('protocol', '3')))
                    break
    return commands


def routes(s, enabled):
    with ROUTES_LOCK.open('a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        reconcile_routes(s, enabled)


def ip_observations(output):
    """ip emits one complete JSON array per successful batch command."""
    decoder, output = json.JSONDecoder(), output.strip()
    while output:
        items, end = decoder.raw_decode(output)
        if not isinstance(items, list) or not all(isinstance(item, dict) for item in items):
            raise ValueError('invalid ip batch observation')
        yield items
        output = output[end:].lstrip()


def host_route_snapshot(s, family, *, addresses):
    commands = ['route show table all', 'rule show']
    if addresses:
        commands.append('address show')
    output = run(s, 'ip', '-N', '-j', f'-{family}', '-batch', '-',
                 input='\n'.join(commands) + '\n').stdout
    values = list(ip_observations(output))
    if len(values) != len(commands):
        raise ValueError(f'incomplete IPv{family} host routing observation')
    return values if addresses else [*values, []]


def reconcile_routes(s, enabled):
    if enabled and not s['tun']:
        enabled = False
    if enabled and not Path('/sys/class/net', s['interface']).exists():
        raise ValueError('managed core veth is absent')
    record = {key: s[key] for key in ('rule', 'table', 'interface', 'core4', 'core6', 'ipv6',
                                     'coreMark', 'tailscaleMark', 'bypassUids', 'routeExclude')}
    if s.get('fake'):
        record['fake'] = s['fake']
    try:
        previous = json.loads(ROUTES_OWNER.read_text())
    except FileNotFoundError:
        previous = []
    if not enabled and not previous and not s.get('fake'):
        return

    families = (4, 6) if s['ipv6'] or any(policy['ipv6'] for policy in previous) else (4,)
    observations = {family: host_route_snapshot(s, family, addresses=enabled) for family in families}
    if enabled:
        check_overlap(s, {family: rows[0] for family, rows in observations.items()},
                      (item for _, _, addresses in observations.values() for item in addresses))
    rpdb = module('rpdb', s)
    plans = {}
    tables = {str(policy['table']) for policy in previous}
    if enabled:
        tables.add(str(record['table']))
    for family, (routes, rules, _) in observations.items():
        plans[family] = route_plan(family, record if enabled else None, previous,
                                   [rpdb.normalize(rule) for rule in rules],
                                   [route for route in routes if str(route.get('table', 'main')) in tables],
                                   rpdb)
        if family == 4:
            plans[family].extend(fake_route_plan(s, enabled, previous, routes))

    if enabled and record not in previous:
        # Record ownership before the first write so interruption can be
        # repaired or cleaned up with either generation's configuration.
        atomic_json(ROUTES_OWNER, [*previous, record])
    for family, commands in plans.items():
        for command in commands:
            run(s, 'ip', f'-{family}', *command)
    if enabled:
        if previous and previous != [record]:
            atomic_json(ROUTES_OWNER, [record])
    else:
        ROUTES_OWNER.unlink(missing_ok=True)


def read_json(path, default=None):
    try:
        return json.loads(path.read_text())
    except FileNotFoundError:
        return default


def proxy_requested():
    try:
        return PROXY_INTENT.read_text().strip() == 'proxy'
    except FileNotFoundError:
        return False


def resume():
    if proxy_requested():
        atomic_json(RESUME_REQUEST, time.monotonic_ns())


def route_lookups(s, family, commands):
    result = run(s, 'ip', '-j', f'-{family}', '-force', '-batch', '-', check=False, timeout=2,
                 input='\n'.join(shlex.join(command) for command in commands) + '\n',
                 env=dict(os.environ, LC_ALL='C'))
    errors = [line for line in result.stderr.splitlines() if line and not line.startswith('Command failed -:')]
    no_route = {'RTNETLINK answers: Network is unreachable', 'RTNETLINK answers: No route to host'}
    if result.returncode and (not errors or any(line not in no_route for line in errors)):
        result.check_returncode()
    rows = {}
    for value in ip_observations(result.stdout):
        if len(value) != 1 or 'dst' not in value[0]:
            raise ValueError('incomplete uplink route lookup')
        route, = value
        rows[str(ipaddress.ip_address(route['dst']))] = route
    if len(rows) + len(errors) != len(commands):
        raise ValueError('incomplete uplink route lookup')
    return rows


def effective_paths(s, peers):
    paths = {}
    for family, representative in DEFAULT_DESTINATIONS.items():
        if family == 6 and not s['ipv6']:
            continue
        destinations = sorted({representative, *peers.get(str(family), [])})
        ingress = ['from', s[f'core{family}'], 'iif', s['interface']]
        forwards = route_lookups(s, family, [['route', 'get', address, *ingress] for address in destinations])
        forwarded = {address: row for address, row in forwards.items() if row.get('dev') in s['uplinks']}
        # Forwarded lookups carry the private source. Ask the kernel which
        # local address it would use at each selected physical output.
        sources = route_lookups(s, family, [
            ['route', 'get', address, 'oif', row['dev'], 'mark', str(s['coreMark'])]
            for address, row in forwarded.items()
        ]) if forwarded else {}
        for address in destinations:
            paths[address] = None
            if address in forwarded:
                row = forwarded[address]
                source = sources.get(address, {}).get('prefsrc')
                if source is None:
                    raise ValueError(f"IPv{family} uplink source is unavailable on {row['dev']}")
                paths[address] = {'device': row['dev'], 'gateway': row.get('gateway', row.get('via')),
                                  'source': source}
    return paths


def retain_temporary_sources(s, previous, current):
    changes = [(address, old, new) for address, old in previous.items() if old
               and (new := current.get(address)) and ':' in address
               and old['source'] != new['source'] and old['device'] == new['device']
               and old['gateway'] == new['gateway']]
    if not changes:
        return
    addresses = json.loads(run(s, 'ip', '-j', '-6', 'address', 'show', 'scope', 'global').stdout)
    live = {link['ifname']: {item['local']: item for item in link.get('addr_info', [])
                             if item.get('valid_life_time', 0) and not item.get('tentative')
                             and not item.get('dadfailed')} for link in addresses}
    for address, old, new in changes:
        sources = live.get(old['device'], {})
        if old['source'] in sources and (sources[old['source']].get('temporary')
                                        or sources.get(new['source'], {}).get('temporary')):
            current[address] = old


def core_unit(s):
    output = run(s, 'systemctl', 'show', 'mihomo.service',
                 '--property=ActiveState,InvocationID,Job', timeout=2).stdout
    properties = dict(line.split('=', 1) for line in output.splitlines() if '=' in line)
    busy = properties.get('Job', '0') not in ('', '0')
    return properties.get('InvocationID'), properties.get('ActiveState') == 'active', busy


class UplinkRecovery:
    """Keep pending path changes dirty until a new active core has accepted them."""

    def __init__(self):
        state = read_json(UPLINK_STATE, {})
        self.applied = state.get('applied')
        self.queued = state.get('queued')
        self.retry_at = 0
        self.delay = 1

    def persist(self):
        atomic_json(UPLINK_STATE, {'applied': self.applied, 'queued': self.queued})

    def complete(self, paths, wake):
        value = {'paths': paths, 'wake': wake}
        if value != self.applied or self.queued is not None:
            self.applied = value
            self.queued = None
            self.persist()
        self.delay = 1
        self.retry_at = 0

    def direct(self, wake):
        if self.applied is not None or wake is not None or self.queued is not None:
            self.complete({}, wake)

    def update(self, s, paths, wake, now):
        instance, active, job = core_unit(s)
        if not active or not instance or job:
            return True
        if self.queued is not None and instance != self.queued[0]:
            self.complete(*self.queued[1:])

        previous = self.applied or {'paths': {}, 'wake': None}
        retain_temporary_sources(s, previous['paths'], paths)
        dirty = wake != previous['wake'] or any(previous['paths'][address] != path
                                                for address, path in paths.items()
                                                if address in previous['paths'])
        if not dirty:
            self.complete(paths, wake)
            return False
        if now < self.retry_at or not any(paths.values()) or not proxy_requested():
            return True
        self.retry_at = now + self.delay
        self.delay = min(15, 2 * self.delay)
        self.queued = (instance, paths, wake)
        self.persist()
        run(s, 'systemctl', '--no-block', '--job-mode=fail', 'try-restart', 'mihomo.service', timeout=2)
        return True


def watch(s):
    """Coalesce route events and recover only a changed, usable transport."""
    recovery = UplinkRecovery()
    peers = {}
    next_sample = 0
    pending, debounce_limit = None, None
    seen_wake = None
    with subprocess.Popen([s['ip'], '-o', 'monitor', 'link', 'address', 'route'], stdout=subprocess.PIPE) as process:
        while True:
            now = time.monotonic()
            deadline = next_sample if pending is None else pending
            ready, _, _ = select.select([process.stdout], [], [], max(0, min(1, deadline - now)))
            now = time.monotonic()
            if ready:
                if not os.read(process.stdout.fileno(), 65536):
                    raise ValueError('physical network observer exited')
                if debounce_limit is None:
                    debounce_limit = now + 2
                pending = min(now + .7, debounce_limit)
            wake = read_json(RESUME_REQUEST)
            if wake != seen_wake:
                seen_wake = wake
                next_sample = now
            if now < (next_sample if pending is None else pending):
                continue
            pending, debounce_limit = None, None
            next_sample = now + 8
            try:
                if not proxy_requested():
                    recovery.direct(wake)
                    peers = {}
                    continue
                if not Path('/sys/class/net', s['interface']).exists():
                    next_sample = now + 1
                    continue
                try:
                    peers = request(s['supervisorObserver'], 'uplink-peers', deadline=time.monotonic() + 1)['peers']
                except ObservationUnavailable:
                    pass
                paths = effective_paths(s, peers)
                if recovery.update(s, paths, wake, now):
                    next_sample = now + 1
            except (OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError) as error:
                print(f'mihomo uplink observation: {error}', file=sys.stderr)
                next_sample = now + 3


def main():
    s = json.loads(Path(sys.argv[1]).read_text())
    action = sys.argv[2]
    if action == 'render':
        render(s, sys.argv[3])
    elif action == 'setup':
        setup(s, sys.argv[3])
    elif action == 'teardown':
        teardown(s)
    elif action in ('routes-on', 'routes-off'):
        routes(s, action == 'routes-on')
    elif action == 'observe':
        observe(s)
    elif action == 'watch':
        watch(s)
    elif action == 'resume':
        resume()
    else:
        raise ValueError('unknown fixed core operation')


if __name__ == '__main__':
    main()
