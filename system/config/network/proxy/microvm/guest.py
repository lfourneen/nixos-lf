"""PID 1 in a private kernel. All configuration comes from a read-only block device."""
import json
import os
from pathlib import Path
import shutil
import socket
import subprocess
import sys
import tarfile
import threading
import time

sys.path.insert(0, '/usr')
import core_network
import listeners
import loopback
import tun
import network as net
import transport


BOOT = Path('/run/boot')
CORE = Path('/run/mihomo-core')
SOCKET = CORE / 'core/mihomo.sock'


def run(*args, **kwargs):
    return subprocess.run(list(map(str, args)), check=True, timeout=5, **kwargs)


def directory(path, uid):
    path.mkdir(parents=True, exist_ok=True)
    path.chmod(0o700)
    os.chown(path, uid, uid)
    return path


def spawn(unit, uid, args, caps='-all'):
    group = Path('/sys/fs/cgroup/system.slice', unit + '.service')
    group.mkdir(parents=True)
    # Start all privileged transitions before creating any worker threads.
    def enter():
        (group / 'cgroup.procs').write_text(str(os.getpid()))
        os.umask(0o077)
    return subprocess.Popen(['setpriv', '--reuid', str(uid), '--regid', str(uid), '--clear-groups',
                             '--bounding-set=' + caps, '--inh-caps=' + caps, '--ambient-caps=' + caps,
                             '--no-new-privs', *args], preexec_fn=enter,
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def prepare():
    os.umask(0o022)
    with tarfile.open('/dev/vdb', 'r|') as archive:
        for item in archive:
            if not item.isfile() or '/' in item.name or item.name in ('.', '..'):
                raise ValueError('invalid boot data')
            with (BOOT / item.name).open('xb') as target:
                shutil.copyfileobj(archive.extractfile(item), target)
    meta = json.loads((BOOT / 'boot.json').read_bytes())
    (BOOT / 'boot.json').chmod(0o600)
    for name in ('mihomo.yaml', 'policy.json', 'source-manifest.json'):
        path = BOOT / name
        if path.exists():
            os.chown(path, 0, meta['uid'])
            path.chmod(0o640)
    (BOOT / 'ca.crt').rename('/etc/ssl/certs/ca-certificates.crt')
    os.environ.update(SSL_CERT_FILE='/etc/ssl/certs/ca-certificates.crt', SKIP_SYSTEM_IPV6_CHECK='1',
                      HOME='/run', LC_ALL='C')
    role = meta['role']
    run('ip', 'netns', 'add', role)
    for name in socket.if_nameindex():
        if name[1] != 'lo':
            run('ip', 'link', 'set', name[1], 'netns', role)
    os.execvp('ip', ['ip', 'netns', 'exec', role, sys.executable, '-I', *sys.argv, 'inside'])


def link(mac, name, mtu=1500):
    old, = [item['ifname'] for item in json.loads(subprocess.check_output(['ip', '-j', 'link']))
            if item.get('address') == mac]
    run('ip', 'link', 'set', old, 'name', name)
    run('ip', 'link', 'set', name, 'mtu', mtu, 'up')


def entry(meta):
    link('02:4c:46:65:00:05', 'wan')
    run('ip', 'addr', 'add', '10.0.2.15/24', 'dev', 'wan')
    run('ip', 'route', 'add', 'default', 'via', '10.0.2.2')
    run('ip', '-6', 'addr', 'add', 'fec0::15/64', 'dev', 'wan', 'nodad')
    run('ip', '-6', 'route', 'replace', 'default', 'via', 'fec0::2')
    cache = directory(Path('/var/lib/entry'), meta['uid'])
    process = spawn('mihomo-entry', meta['uid'], [sys.argv[1], '-d', cache, '-f', BOOT / 'mihomo.yaml'])
    def ready(client):
        expected = {f'0F02000A:{port:04X}' for port in meta['ports']}
        actual = {row[1] for line in Path('/proc/net/tcp').read_text().splitlines()[1:]
                  if (row := line.split())[3] == '0A' and int(row[7]) == meta['uid']}
        if actual == expected:
            client.sendall(b'1')
    transport.listen('10.0.2.15', 19003, ready, 2)
    return [process]


def configure(s, chain):
    link(s['coreMac'], s['peer'], s['mtu'])
    link('02:4c:46:65:00:06', net.CONTROL, s['mtu'])
    run('ip', 'addr', 'add', net.GUEST + '/30', 'dev', net.CONTROL)
    run('ip', 'rule', 'add', 'pref', '90', 'to', net.HOST, 'lookup', 'main')
    run('ip', 'link', 'set', s['peer'], 'arp', 'off')
    for family, prefix in [('4', '/30')] + ([('6', '/64')] if s['ipv6'] else []):
        gw = s['host' + family]
        run('ip', '-' + family, 'addr', 'add', s['core' + family] + prefix, 'dev', s['peer'],
            *(['nodad'] if family == '6' else []))
        run('ip', '-' + family, 'neigh', 'replace', gw, 'lladdr', s['hostMac'], 'nud', 'permanent',
            'dev', s['peer'])
        run('ip', '-' + family, 'route', 'add', 'default', 'via', gw)
    run('sysctl', '-qw', 'net.ipv4.ip_forward=1', 'net.ipv6.conf.all.forwarding=1',
        'net.ipv4.ip_unprivileged_port_start=0', 'net.ipv4.conf.all.rp_filter=0',
        'net.ipv4.conf.default.rp_filter=0', f'net.ipv4.conf.{s["peer"]}.route_localnet=1')
    if s['guests']:
        run('ip', 'rule', 'add', 'pref', '100', 'fwmark', '0x233', 'lookup', '100')
        run('ip', 'route', 'add', 'local', 'default', 'dev', 'lo', 'table', '100')
    if chain:
        link('02:4c:46:65:00:01', 'lf-entry')
        run('ip', 'link', 'set', 'lf-entry', 'arp', 'off')
        run('ip', 'addr', 'add', '10.255.252.1/30', 'dev', 'lf-entry')
        run('ip', 'neigh', 'replace', '10.255.252.2', 'lladdr', '02:4c:46:65:00:02',
            'nud', 'permanent', 'dev', 'lf-entry')
        run('ip', 'rule', 'add', 'pref', '98', 'to', '10.255.252.2/32', 'lookup', 'main')
    run('nft', '-f', BOOT / 'namespace.nft')
    # Keep the guest end closed too. The entry can only answer a connection
    # opened by this exit. Host control and guest callbacks use separate ports.
    services = [net.OBSERVE, net.UPDATE, net.ADMIN, net.DESKTOP, net.RESOLVE]
    if chain:
        services.append(net.IDENTITY)
    callbacks = [net.LOCAL_TCP, net.LOCAL_UDP]
    if s.get('splitUid') is not None:
        callbacks.append(net.SPLIT)
    run('nft', '-f', '-', text=True, input=f'''table inet management {{
chain inbound {{ type filter hook prerouting priority -310; policy accept;
 iifname != "{net.CONTROL}" ip daddr {net.GUEST} drop
 iifname "{net.CONTROL}" ip saddr != {net.HOST} drop
 iifname "{net.CONTROL}" ip daddr != {net.GUEST} drop
 iifname "lf-entry" ip saddr != 10.255.252.2 drop
}}
chain input {{ type filter hook input priority -10; policy accept;
 iifname "lf-entry" ip daddr 10.255.252.1 tcp sport {{ 19001, 19002 }} ct direction reply ct state established accept
 iifname "lf-entry" drop
 iifname "{net.CONTROL}" ip saddr {net.HOST} ct direction reply ct state established accept
 iifname "{net.CONTROL}" ip saddr {net.HOST} tcp dport {{ {', '.join(map(str, services))} }} accept
 iifname "{net.CONTROL}" drop
}}
chain forward {{ type filter hook forward priority -10; policy accept;
 iifname {{ "{net.CONTROL}", "lf-entry" }} drop
 oifname {{ "{net.CONTROL}", "lf-entry" }} drop
}}
chain out {{ type filter hook output priority -10; policy accept;
 oifname "{net.CONTROL}" ip daddr {net.HOST} ct direction reply ct state established accept
 oifname "{net.CONTROL}" ip daddr {net.HOST} tcp dport {{ {', '.join(map(str, callbacks))} }} accept
 oifname "{net.CONTROL}" drop
 oifname "lf-entry" meta skuid {s['coreUid']} ip daddr 10.255.252.2 tcp dport {{ 19001, 19002 }} accept
 oifname "lf-entry" drop
}}
}}
''')


def update(client):
    message = json.loads(client.makefile('rb').readline(1048576))
    data = transport.guest_files(message, time.clock_gettime(time.CLOCK_BOOTTIME))
    roots = {Path('/run', name) for name in ('proxy-mode', 'netsec', 'netsec-tailnet', 'dns-policy')}
    for directory in roots:
        directory.mkdir(exist_ok=True)
        for path in directory.iterdir():
            if str(path.relative_to('/run')) not in data:
                path.unlink()
    for name, value in data.items():
        path = Path('/run', name)
        if path.parent not in roots or path.name == '..':
            raise ValueError('invalid state path')
        if path.is_file() and path.read_text() == value:
            continue
        temp = path.with_suffix('.tmp')
        temp.write_text(value)
        temp.replace(path)
    if SOCKET.is_socket():
        client.sendall(b'1')


def bridge(client):
    with socket.socket(socket.AF_UNIX) as remote:
        remote.connect(str(SOCKET))
        transport.transfer(client, remote)


def exit_guest(meta):
    s, uid = meta['network'], meta['uid']
    configure(s, meta['chain'])
    # This guest has devtmpfs without udev. Only the exit process opens TUN.
    os.chown('/dev/net/tun', uid, uid)
    os.chmod('/dev/net/tun', 0o600)
    s.update(ip=shutil.which('ip'), ss=shutil.which('ss'), guest=True)
    directory(SOCKET.parent, uid)
    cache = Path('/var/lib/mihomo-core')
    if not meta['chain']:
        cache.mkdir()
        run('mount', '-t', 'ext4', '-o', 'nodev,nosuid,noexec', '/dev/vdc', cache)
    directory(cache, uid)
    effective = CORE / 'effective'
    effective.mkdir()
    for name in ('mihomo.yaml', 'source-manifest.json', 'GeoIP.dat', 'GeoSite.dat', 'ASN.mmdb', 'Country.mmdb'):
        if (BOOT / name).exists():
            (BOOT / name).rename(effective / name)
    (effective / 'cache.db').symlink_to('/var/lib/mihomo-core/cache.db')
    # Controlled profiles inline their providers. Do not follow paths in
    # the writable cache as guest root.
    (effective / 'proxies').symlink_to(directory(Path('/run/providers'), uid))
    if (BOOT / 'blocklist').exists():
        Path('/etc/netsec').mkdir()
        (BOOT / 'blocklist').rename('/etc/netsec/dns-blocklist.txt')
    children = []
    for conf in BOOT.glob('*.conf'):
        unit = 'mihomo-dns-' + conf.stem
        state = directory(Path('/var/lib', unit), s['validatorUid'])
        shutil.copyfile(sys.argv[3], state / 'root.key')
        os.chown(state / 'root.key', s['validatorUid'], s['validatorUid'])
        children.append(spawn(unit, s['validatorUid'], [sys.argv[2], '-d', '-c', conf]))
    os.environ.update(LF_CONTROLLER_SNAPSHOT=meta['snapshot'], LF_CONTROLLER_DNS_TARGETS=meta['targets'],
                      LF_MANAGED_PROXY_POLICY=str(BOOT / 'policy.json'))
    children.append(spawn('mihomo', uid, [sys.argv[1], '-d', effective, '-f', effective / 'mihomo.yaml',
                                          '-ext-ctl-unix', SOCKET], '-all,+net_admin,+net_raw'))
    # A non-root guest relay preserves the controller's SO_PEERCRED distinction.
    children.append(spawn('desktop', uid, [sys.executable, '-I', __file__, 'desktop']))
    if s.get('splitUid') is not None:
        path = directory(Path('/run/dns-private-split'), s['splitUid'])
        path.chmod(0o755)
        children.append(spawn('split', s['splitUid'], [sys.executable, '-I', __file__, 'split']))
    operations = dict(zip(('listeners', 'tun', 'strict-tcp4', 'uplink-peers'),
                          core_network.kernel_operations(s, listeners, tun)))
    def observe(client):
        key = client.makefile('rb').readline(32).strip().decode()
        try:
            result = operations[key](time.monotonic() + 1.7)
            if key == 'tun':
                run('nft', 'list', 'table', 'inet', 'mihomo', stdout=subprocess.DEVNULL)
            client.sendall(json.dumps(dict(ok=True, **result)).encode())
        except (ValueError, OSError, subprocess.SubprocessError):
            client.sendall(b'{"ok":false}')
    transport.listen(net.GUEST, net.OBSERVE, observe, 12)
    transport.listen(net.GUEST, net.ADMIN, bridge)
    # Keep the validator's loopback-only access checks and reply firewall.
    def loop(port):
        def relay(client):
            with socket.create_connection(('127.0.0.1', port), timeout=3) as remote:
                transport.transfer(client, remote)
        return relay
    transport.listen(net.GUEST, net.RESOLVE, loop(s['ports']['unbound']))
    if meta['chain']:
        transport.listen(net.GUEST, net.IDENTITY, loop(s['ports']['mihomoIdentity']))
    transport.listen(net.GUEST, net.UPDATE, update, 1)
    threading.Thread(target=loopback.serve_namespace, args=(s,), daemon=True).start()
    return children


def main():
    if sys.argv[-1] == 'split':
        def split(client):
            with socket.create_connection((net.HOST, net.SPLIT), timeout=4) as remote:
                transport.transfer(client, remote)
        path = '/run/dns-private-split/resolver.sock'
        with socket.socket(socket.AF_UNIX) as server:
            server.bind(path)
            os.chmod(path, 0o666)
            server.listen(24)
            transport.serve(server, split, 24)
    if sys.argv[-1] == 'desktop':
        transport.listen(net.GUEST, net.DESKTOP, bridge)
        threading.Event().wait()
    if sys.argv[-1] != 'inside':
        prepare()
    meta = json.loads((BOOT / 'boot.json').read_bytes())
    if not Path('/sys/fs/cgroup/cgroup.procs').exists():
        run('mount', '-t', 'cgroup2', 'none', '/sys/fs/cgroup')
    run('ip', 'link', 'set', 'lo', 'up')
    children = entry(meta) if meta['role'] == 'entry' else exit_guest(meta)
    while all(child.poll() is None for child in children):
        time.sleep(.2)
    raise RuntimeError('required guest service exited')


if __name__ == '__main__':
    main()
