"""Host side of the exit guest. No bridge, host route or L3 forwarding on data TAPs."""
import ipaddress
import json
from pathlib import Path
import pwd
import socket
import subprocess
import time


HOST = '169.254.253.1'
GUEST = '169.254.253.2'
CONTROL = 'lf-control'
DATA = 'lf-data'
CHAIN = 'lf-chain'
OBSERVE, UPDATE, ADMIN, DESKTOP, LOCAL_TCP, LOCAL_UDP, RESOLVE, IDENTITY, SPLIT = range(19210, 19219)


class Mismatch(ValueError):
    pass


def net(s, *args, **options):
    return subprocess.run([s['ip'], 'netns', 'exec', s['namespace'], *map(str, args)],
                          text=True, capture_output=True, check=True, timeout=3, **options)


def tap(s, name):
    net(s, s['ip'], 'tuntap', 'add', 'dev', name, 'mode', 'tap', 'user', s['coreUid'])
    net(s, s['sysctl'], '-qw', f'net.ipv6.conf.{name}.disable_ipv6=1')
    net(s, s['ip'], 'link', 'set', name, 'mtu', s['mtu'], 'up')


def splice(s, peer, name):
    """Only the VM owns the peer IP. The host still filters the opposite veth."""
    tap(s, name)
    net(s, s['sysctl'], '-qw', f'net.ipv6.conf.{peer}.disable_ipv6=1')
    net(s, s['ip'], 'link', 'set', peer, 'mtu', s['mtu'], 'arp', 'off', 'up')
    for src, dst in ((peer, name), (name, peer)):
        net(s, s['tc'], 'qdisc', 'add', 'dev', src, 'clsact')
        net(s, s['tc'], 'filter', 'add', 'dev', src, 'ingress', 'matchall',
            'action', 'mirred', 'egress', 'redirect', 'dev', dst)


def setup(s):
    splice(s, s['peer'], DATA)
    tap(s, CONTROL)
    net(s, s['ip'], 'addr', 'add', HOST + '/30', 'dev', CONTROL)
    net(s, s['sysctl'], '-qw', 'net.ipv4.ip_forward=0', 'net.ipv6.conf.all.forwarding=0')
    inbound = f'{LOCAL_TCP}, {LOCAL_UDP}' + (f', {SPLIT}' if s.get('splitUid') is not None else '')
    # The host has no route to this link outside the core namespace.
    net(s, s['nft'], '-f', '-', input=f'''table ip lf_control {{
chain output {{ type filter hook output priority filter; policy drop;
 oifname lo accept
 oifname "{CONTROL}" ip daddr {GUEST} ct direction reply ct state established accept
 oifname "{CONTROL}" ip daddr {GUEST} meta skuid 0 tcp dport {OBSERVE} accept
 oifname "{CONTROL}" ip daddr {GUEST} meta skuid {s['coreUid']} tcp dport {{ {UPDATE}, {ADMIN}, {DESKTOP}, {RESOLVE}, {IDENTITY} }} accept
}}
chain input {{ type filter hook input priority filter; policy drop;
 iifname lo accept
 iifname "{CONTROL}" ip saddr {GUEST} ct direction reply ct state established accept
 iifname "{CONTROL}" ip saddr {GUEST} ip daddr {HOST} tcp dport {{ {inbound} }} accept
}}
chain forward {{ type filter hook forward priority filter; policy drop; }}
}}''')


def verify_link(s, peer, name, deadline):
    def query(*args):
        return json.loads(subprocess.run(args, capture_output=True, check=True,
                                         timeout=max(.001, deadline - time.monotonic())).stdout)
    link, = query(s['ip'], '-j', '-d', 'link', 'show', 'dev', name)
    info = link['linkinfo']
    owner = str(info['info_data']['user'])
    uid = int(owner) if owner.isdecimal() else pwd.getpwnam(owner).pw_uid
    if ('LOWER_UP' not in link['flags'] or info['info_kind'] != 'tun'
            or info['info_data']['type'] != 'tap' or uid != s['coreUid']):
        raise Mismatch('unattached or foreign data TAP')
    for src, dst in ((peer, name), (name, peer)):
        rules = query(s['tc'], '-j', 'filter', 'show', 'dev', src, 'ingress')
        actions = [action for rule in rules for action in rule.get('options', {}).get('actions', [])]
        if (any(rule.get('kind') != 'matchall' for rule in rules)
                or len(actions) != 1 or actions[0].get('kind') != 'mirred'
                or actions[0].get('direction') != 'egress' or actions[0].get('to_dev') != dst
                or actions[0].get('mirred_action') != 'redirect'):
            raise Mismatch('data TAP redirect differs')


def observe(s, operation, deadline):
    def remaining():
        return max(.001, deadline - time.monotonic())
    if operation == 'tun':
        verify_link(s, s['peer'], DATA, deadline)
        if Path('/run/netns/lf-mihomo-entry').exists():
            verify_link(s, 'lf-entry', CHAIN, deadline)
    with socket.create_connection((GUEST, OBSERVE), timeout=remaining()) as stream:
        stream.sendall(operation.encode() + b'\n')
        raw = bytearray()
        while True:
            stream.settimeout(remaining())
            data = stream.recv(65536)
            if not data:
                break
            raw.extend(data)
            if len(raw) > 1048576:
                raise ValueError('oversized guest observation')
    try:
        record = json.loads(raw)
    except (ValueError, RecursionError) as error:
        raise Mismatch('invalid guest observation') from error
    if not isinstance(record, dict) or record.get('ok') is not True:
        raise Mismatch('guest kernel check failed')
    return validated(operation, record)


def validated(operation, record):
    # In particular, arbitrary guest strings must never enter the host's
    # iproute2 batch input. Keep the same per-family bound as uplink_peers.
    if operation == 'uplink-peers':
        peers = {}
        for family in ('4', '6'):
            values = record['peers'][family]
            if not isinstance(values, list) or len(values) > 16:
                raise Mismatch('invalid guest peer list')
            peers[family] = []
            for value in values:
                if not isinstance(value, str) or len(value) > 45 or '%' in value:
                    raise Mismatch('invalid guest address')
                address = ipaddress.ip_address(value)
                if address.version != int(family):
                    raise Mismatch('wrong guest peer family')
                peers[family].append(str(address))
        return {'peers': peers}
    if operation == 'strict-tcp4':
        table = record['table']
        if not isinstance(table, str):
            raise Mismatch('invalid TCP observation')
        return {'table': table}
    if operation == 'listeners':
        rows = record['sockets']
        if isinstance(rows, list) and len(rows) > 1024:
            raise Mismatch('too many listener observations')
        if not isinstance(rows, list) or not all(
                isinstance(row, dict) and row.get('namespace') is True
                and row.get('protocol') in ('tcp', 'udp') and type(row.get('port')) is int
                and type(row.get('uid')) is int and isinstance(row.get('address'), str)
                and type(row.get('extended')) is bool
                and (isinstance(row.get('cgroup'), str) or row.get('cgroup') is None)
                for row in rows):
            raise Mismatch('invalid listener observation')
        return {'sockets': rows}
    if operation != 'tun':
        raise Mismatch('unknown observation')
    return {}
