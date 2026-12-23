"""Unprivileged VMM launcher. Only boot files and one sealed projection reach QEMU."""
import fcntl
import io
import json
import os
from pathlib import Path
import socket
import stat
import subprocess
import sys
import tarfile
import tempfile
import threading
import time

sys.path.insert(0, str(Path(__file__).parent))
import network as net
import transport


CA = Path('/etc/ssl/certs/ca-certificates.crt')
CACHE = Path('/var/lib/mihomo-core/microvm.raw')
CACHE_SIZE = 64 * 1024 * 1024
RUNTIME = Path('/run/mihomo-core')
CONTROLLER = RUNTIME / 'core/mihomo.sock'
STATE = Path('/run/proxy-mode')
PUBLIC = ('proxy-mode/intent', 'proxy-mode/boot-id', 'proxy-mode/authorization-epoch',
          'proxy-mode/state.json', 'proxy-mode/source.json', 'proxy-mode/routing.json',
          'proxy-mode/authorization.json', 'netsec/state.json', 'netsec-tailnet/domain',
          'netsec-tailnet/private-suffixes')


def project(settings, role):
    """Never traverse the source directory or include private registration records."""
    fd = os.memfd_create('mihomo-' + role, os.MFD_ALLOW_SEALING)
    with os.fdopen(fd, 'wb', closefd=False) as output, tarfile.open(fileobj=output, mode='w') as archive:
        def add(name, data):
            info = tarfile.TarInfo(name)
            info.size = len(data)
            info.mode = 0o600
            archive.addfile(info, io.BytesIO(data))

        add('ca.crt', CA.read_bytes())
        meta = dict(role=role, uid=os.getuid())
        if role == 'entry':
            incoming = json.loads((STATE / 'chain-entry/mihomo.yaml').read_bytes())
            ports = [int(item['address'].rsplit(':', 1)[1]) for item in incoming['tunnels']]
            if ports not in ([19001], [19001, 19002]):
                raise ValueError('invalid entry projection')
            for item, port in zip(incoming['tunnels'], ports):
                item['address'] = f'10.0.2.15:{port}'
            meta['ports'] = ports
            add('mihomo.yaml', json.dumps(incoming).encode())
        else:
            directory = (RUNTIME / 'effective').resolve(strict=True)
            meta.update(network=json.loads(Path(settings['network']).read_bytes()),
                        snapshot=os.environ['LF_CONTROLLER_SNAPSHOT'],
                        targets=os.environ['LF_CONTROLLER_DNS_TARGETS'],
                        chain=directory == RUNTIME / 'chain')
            for name in ('mihomo.yaml', 'source-manifest.json', 'GeoIP.dat', 'GeoSite.dat',
                         'Country.mmdb', 'ASN.mmdb'):
                if (directory / name).is_file():
                    add(name, (directory / name).read_bytes())
            add('policy.json', Path(os.environ['LF_MANAGED_PROXY_POLICY']).read_bytes())
            add('namespace.nft', Path(settings['firewall']).read_bytes())
            blocklist = Path('/etc/netsec/dns-blocklist.txt')
            if blocklist.is_file():
                add('blocklist', blocklist.read_bytes())
            for name, path in settings['validators'].items():
                if name != 'identity' or meta['chain']:
                    add(name + '.conf', Path(path).read_bytes())
        add('boot.json', json.dumps(meta).encode())
    os.lseek(fd, 0, os.SEEK_SET)
    fcntl.fcntl(fd, fcntl.F_ADD_SEALS, fcntl.F_SEAL_SEAL | fcntl.F_SEAL_SHRINK |
                fcntl.F_SEAL_GROW | fcntl.F_SEAL_WRITE)
    os.set_inheritable(fd, True)
    return fd, meta


def open_cache(settings):
    """The host never mounts or parses guest-written filesystems."""
    if not CACHE.exists():
        with tempfile.NamedTemporaryFile(dir=CACHE.parent) as raw:
            raw.truncate(CACHE_SIZE)
            subprocess.run([settings['mkfs'], '-q', '-m', '0', '-F', raw.name],
                           check=True, timeout=5)
            os.link(raw.name, CACHE)
    fd = os.open(CACHE, os.O_RDWR | os.O_NOFOLLOW | os.O_NONBLOCK)
    status = os.fstat(fd)
    if (not stat.S_ISREG(status.st_mode) or status.st_size != CACHE_SIZE or
            status.st_uid != os.getuid() or status.st_mode & 0o077 or status.st_nlink != 1):
        os.close(fd)
        raise ValueError('invalid VM cache')
    return fd


def command(s, meta, fd, cache=None):
    entry = meta['role'] == 'entry'
    args = [s['qemu'], '-M', 'microvm,accel=kvm,mem-merge=off,rtc=on', '-cpu', 'host',
            '-smp', '1' if entry else '2', '-m', '512' if entry else '768',
            '-nodefaults', '-no-user-config', '-display', 'none', '-no-reboot',
            '-monitor', 'none', '-serial', 'none', '-sandbox',
            'on,obsolete=deny,elevateprivileges=deny,spawn=deny,resourcecontrol=deny',
            '-kernel', s['kernel'], '-initrd', s['initrd'], '-append', 'panic=1 reboot=t',
            '-device', 'virtio-rng-device']
    for name, path in (('system', s['image']), ('config', '/proc/self/fd/' + str(fd))):
        args.extend(['-drive', f'if=none,id={name},file={path},format=raw,readonly=on',
                     '-device', 'virtio-blk-device,drive=' + name])
    if cache is not None:
        if entry or meta['chain']:
            raise ValueError('single-hop cache on isolated path')
        args.extend(['-drive', f'if=none,id=cache,file=/proc/self/fd/{cache},format=raw',
                     '-device', 'virtio-blk-device,drive=cache'])
    if entry:
        # The entry VMM runs inside lf-mihomo-entry. Even slirp's outbound
        # sockets are subject to the original UID + pinned endpoint filter.
        forwards = ''.join(f',hostfwd=tcp:10.255.252.2:{port}-:{port}' for port in meta['ports'])
        args.extend(['-netdev', 'user,id=wan,hostfwd=tcp:127.0.0.1:19003-:19003' + forwards,
                     '-device', 'virtio-net-device,netdev=wan,mac=02:4c:46:65:00:05'])
    else:
        interfaces = [(net.DATA, meta['network']['coreMac']), (net.CONTROL, '02:4c:46:65:00:06')]
        if meta['chain']:
            interfaces.append((net.CHAIN, '02:4c:46:65:00:01'))
        for name, mac in interfaces:
            args.extend(['-netdev', f'tap,id={name},ifname={name},script=no,downscript=no,vhost=off',
                         '-device', f'virtio-net-device,netdev={name},mac={mac}'])
    return args


def authority():
    data = {}
    for name in PUBLIC:
        try:
            raw = (Path('/run') / name).read_text()
            if len(raw) > 262144:
                raise ValueError('oversized authority')
            data[name] = raw
        except FileNotFoundError:
            pass
    for name in ('dns-policy/sleeping', 'netsec/failed'):
        if (Path('/run') / name).exists():
            data[name] = '1'
    return {'files': data, 'now': time.clock_gettime(time.CLOCK_BOOTTIME)}


def controller(client):
    port = net.ADMIN if transport.credentials(client) == 0 else net.DESKTOP
    with socket.create_connection((net.GUEST, port), timeout=3) as remote:
        transport.transfer(client, remote)


def supervise(process):
    # The MainPID owns the Unix controller, so the host can authenticate its
    # identity before forwarding any requests. Both PIDs bind the host lease.
    CONTROLLER.unlink(missing_ok=True)
    deadline = time.monotonic() + 25
    ready = False
    while process.poll() is None:
        try:
            with socket.create_connection((net.GUEST, net.UPDATE), timeout=1) as stream:
                stream.sendall(json.dumps(authority()).encode() + b'\n')
                if stream.recv(1) != b'1':
                    raise OSError('guest not ready')
            if not ready:
                server = socket.socket(socket.AF_UNIX)
                server.bind(str(CONTROLLER))
                # The 0750 parent controls traversal. The root supervisor has
                # DAC_READ_SEARCH only, so it also needs socket write access.
                CONTROLLER.chmod(0o666)
                server.listen(64)
                threading.Thread(target=transport.serve, args=(server, controller), daemon=True).start()
                ready = True
            deadline = time.monotonic() + 5
        except OSError:
            if time.monotonic() >= deadline:
                raise RuntimeError('exit VM control link unavailable') from None
        time.sleep(.2)
    raise RuntimeError('exit VM stopped')


def main():
    settings = json.loads(Path(sys.argv[1]).read_bytes())
    fd, meta = project(settings, sys.argv[2])
    if meta['role'] == 'entry':
        os.execv(settings['qemu'], command(settings, meta, fd))
    cache = None if meta['chain'] else open_cache(settings)
    devices = (fd,) if cache is None else (fd, cache)
    process = subprocess.Popen(command(settings, meta, fd, cache), pass_fds=devices)
    for device in devices:
        os.close(device)
    try:
        supervise(process)
    finally:
        CONTROLLER.unlink(missing_ok=True)
        if process.poll() is None:
            process.terminate()
            process.wait(timeout=2)


if __name__ == '__main__':
    main()
