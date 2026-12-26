"""Guest projection, device isolation and host observation boundaries."""
import fcntl
import json
import os
from pathlib import Path
import socket
import sys
import tarfile
import tempfile
import time
import unittest
from unittest.mock import patch


root = Path(sys.argv.pop(1)) if len(sys.argv) > 1 else Path(__file__).resolve().parents[3]
sys.path.insert(0, str(root / 'system/config/network/proxy/microvm'))
sys.path.insert(0, str(root / 'system/config/network/proxy'))

import core_network
import launch
import listeners
import network
import transport


class MicroVMTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.settings = dict(qemu='qemu', kernel='kernel', initrd='boot', image='image',
                             network=str(self.root / 'network'), firewall=str(self.root / 'rules'),
                             validators={})
        (self.root / 'rules').write_text('test')
        (self.root / 'network').write_text(json.dumps(dict(coreMac='02:4c:46:00:00:02')))
        (self.root / 'chain-entry').mkdir()
        (self.root / 'chain-entry/mihomo.yaml').write_text(json.dumps(dict(
            proxies=['ENTRY_SECRET'], tunnels=[dict(address='10.255.252.2:19001')])))
        (self.root / 'chain').mkdir()
        (self.root / 'chain/mihomo.yaml').write_text('EXIT_SECRET')
        (self.root / 'chain/source-data.json').write_text('SUBSCRIPTION_SECRET')
        (self.root / 'chain/cache.db').symlink_to(self.root / 'chain-entry/mihomo.yaml')
        (self.root / 'effective').symlink_to(self.root / 'chain')
        patches = [patch.object(launch, 'RUNTIME', self.root), patch.object(launch, 'STATE', self.root),
                   patch.object(launch, 'CA', self.root / 'rules'),
                   patch.dict(os.environ, LF_CONTROLLER_DNS_TARGETS='[]', LF_CONTROLLER_SNAPSHOT='abc',
                              LF_MANAGED_PROXY_POLICY=str(self.root / 'rules'))]
        for item in patches:
            item.start()
            self.addCleanup(item.stop)

    def test_four_node_projection_exposes_only_credentials_for_the_guest_role(self):
        (self.root / 'chain-entry/mihomo.yaml').write_text(json.dumps(dict(
            proxies=['MAIN_IN', 'PRIVATE_IN'],
            tunnels=[dict(address=f'10.255.252.2:{port}') for port in (19001, 19002)])))
        (self.root / 'chain/mihomo.yaml').write_text('MAIN_OUT PRIVATE_OUT')
        for role in ('entry', 'exit'):
            fd, meta = launch.project(self.settings, role)
            self.addCleanup(os.close, fd)
            with os.fdopen(os.dup(fd), 'rb') as data, tarfile.open(fileobj=data) as archive:
                contents = b''.join(archive.extractfile(name).read() for name in archive.getnames())
            for scope in (b'MAIN', b'PRIVATE'):
                self.assertEqual(scope + b'_IN' in contents, role == 'entry')
                self.assertEqual(scope + b'_OUT' in contents, role == 'exit')
            self.assertNotIn(b'SUBSCRIPTION_SECRET', contents)
            with self.assertRaises(PermissionError):
                os.write(fd, b'other configuration')
            if role == 'entry':
                self.assertEqual(meta['ports'], [19001, 19002])

    def test_only_projected_secrets_enter_each_sealed_config(self):
        for role in ('entry', 'exit'):
            fd, meta = launch.project(self.settings, role)
            self.addCleanup(os.close, fd)
            self.assertTrue(fcntl.fcntl(fd, fcntl.F_GET_SEALS) & fcntl.F_SEAL_WRITE)
            with os.fdopen(os.dup(fd), 'rb') as data, tarfile.open(fileobj=data) as archive:
                contents = b''.join(archive.extractfile(name).read() for name in archive.getnames())
            self.assertEqual(b'ENTRY_SECRET' in contents, role == 'entry')
            self.assertEqual(b'EXIT_SECRET' in contents, role == 'exit')
            self.assertNotIn(b'SUBSCRIPTION_SECRET', contents)
            args = ' '.join(launch.command(self.settings, meta, fd))
            self.assertIn('microvm,accel=kvm', args)
            self.assertNotIn('tcg', args)
            self.assertNotIn('SECRET', args)
            self.assertNotIn('-virtfs', args)
            self.assertEqual('ifname=lf-chain' in args, role == 'exit')
            self.assertEqual('user,id=wan' in args, role == 'entry')
            self.assertNotIn('19002', args)
            with self.assertRaises(ValueError):
                launch.command(self.settings, meta, fd, 100)
            if role == 'exit':
                meta['chain'] = False
                single = ' '.join(launch.command(self.settings, meta, fd, 100))
                self.assertNotIn('ifname=lf-chain', single)
                self.assertIn('file=/proc/self/fd/100,format=raw', single)

    def test_cache_rejects_symlinks_and_foreign_images(self):
        raw = self.root / 'disk'
        with patch.object(launch, 'CACHE', raw):
            raw.symlink_to(self.root / 'rules')
            with self.assertRaises(OSError):
                launch.open_cache(self.settings)
            raw.unlink()
            raw.write_bytes(b'wrong size')
            with self.assertRaises(ValueError):
                launch.open_cache(self.settings)

    def test_guest_clock_cannot_extend_authority(self):
        message = dict(now=8000, files={
            'proxy-mode/authorization.json': json.dumps(dict(until=8030, monotonic_seconds=7997)),
            'netsec-tailnet/domain': json.dumps(dict(until=7999)),
        })
        result = transport.guest_files(message, 7)
        self.assertEqual(json.loads(result['proxy-mode/authorization.json']), dict(until=8, monotonic_seconds=4))
        self.assertEqual(json.loads(result['netsec-tailnet/domain'])['until'], 6)

    def test_missing_host_tap_cannot_be_hidden_by_guest_readiness(self):
        with patch.object(network, 'verify_link', side_effect=network.Mismatch('foreign TAP')), \
                patch.object(network.socket, 'create_connection') as control:
            with self.assertRaises(network.Mismatch):
                network.observe({'peer': 'lf-host'}, 'tun', 10)
            control.assert_not_called()

    def test_untrusted_guest_cannot_supply_host_commands_or_arbitrary_fields(self):
        for addresses in (['::1'], ['9.9.9.9\nlink show'], ['9.9.9.9'] * 17, [1]):
            with self.assertRaises(ValueError):
                network.validated('uplink-peers', {'peers': {'4': addresses, '6': []}})
        with self.assertRaises(network.Mismatch):
            network.validated('listeners', {'sockets': [dict(namespace=False)]})
        self.assertEqual(network.validated('tun', {'ok': True, 'cmd': 'untrusted'}), {})
        with self.assertRaises(ValueError):
            network.validated('write', {'ok': True})

    def test_listener_budget_excludes_ephemeral_udp_but_preserves_duplicates(self):
        def bind(port=0):
            sock = self.enterContext(socket.socket(socket.AF_INET, socket.SOCK_DGRAM))
            if port:
                sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            sock.bind(('127.0.0.1', port))
            return sock
        sockets = [bind() for _ in range(3)]
        first, second, unrelated = (sock.getsockname()[1] for sock in sockets)
        sockets[0].setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        bind(first)
        cfg = dict(ss='ss', coreListenerPorts=[first, second])
        capture, *_ = core_network.kernel_operations(cfg, listeners, None)
        rows = network.validated('listeners', capture(time.monotonic() + 2))['sockets']
        ports = [r['port'] for r in rows if r['protocol'] == 'udp' and r['address'] == '127.0.0.1']
        self.assertNotIn(unrelated, ports)
        self.assertCountEqual(ports, [first, first, second])
        with self.assertRaisesRegex(network.Mismatch, 'too many'):
            network.validated('listeners', {'sockets': rows[:1] * 1025})
        item = dict(namespace=True, protocol='udp', address='127.0.0.1', port=first)
        with self.assertRaises(listeners.ListenerMismatch) as caught:
            listeners.verify([item], rows)
        self.assertEqual(caught.exception.diagnosis, 'core duplicate')


if __name__ == '__main__':
    unittest.main()
