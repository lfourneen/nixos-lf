"""Immutable selection, failure boundaries, status binding and real DNS isolation."""
from contextlib import nullcontext
import copy
import importlib.util
import json
import os
from pathlib import Path
import socket
import stat
import subprocess
import sys
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

ROOT = Path(sys.argv.pop(1)) if len(sys.argv) > 1 else Path(__file__).resolve().parents[3]


def module(name, relative):
    spec = importlib.util.spec_from_file_location(name, ROOT / relative)
    result = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(result)
    return result


routing = module('routing', 'system/config/network/proxy/routing.py')
state = module('state', 'system/config/network/proxy/state.py')
dns = module('real_dns', 'system/config/network/dns/real_proxy.py')


probe = module('probe', 'system/config/network/proxy/exit_probe.py')
broker = module('broker', 'system/programs/mihomo/control/broker.py')


class SpeedTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.cfg = {'state': str(self.root), 'authorization_tool': 'auth', 'runtime': str(self.root),
                    'exit_probe': dict(core='core', uid=10, gid=11), 'uplinks': ['wan'],
                    'policies': {'proxy-only': self.root / 'policy'}, 'real_dns_port': 12053}
        (self.root / 'policy').write_text('{"lf-private-targets":{}}')
        self.route = Mock()
        self.route.module.return_value.speed_binding.return_value = 'a' * 64
        self.route.view.return_value = {'routing_applied': 'rules'}
        self.route.transition_locks.side_effect = lambda _: nullcontext('source')
        self.request = dict(generation='a' * 64, name='node / +', direction='download', sample='batch')
        a, b = socket.socketpair()
        self.peer, self.client = self.enterContext(a), self.enterContext(b)

    def test_speed_broker_rejects_unpaired_or_locked_requests_and_wrong_peer(self):
        settings = {'routing': 'tool'}
        data = dict(self.request, action='speed.measure', ticket='2' * 64)
        props = dict(User='1', Active='yes', Seat='seat0', Type='wayland', Remote='no', LockedHint='yes')
        self.enterContext(patch.object(broker, 'session_properties', return_value=props))
        socket_mock = self.enterContext(patch.object(socket, 'socket'))
        sock = socket_mock.return_value.__enter__.return_value
        run = self.enterContext(patch.object(subprocess, 'run', return_value=SimpleNamespace(stdout=b'{"status":"ok"}')))
        def submit(session='s1', payload=data):
            return broker.speed_request(settings, self.peer, 42, 1, session, payload)
        with self.assertRaises(broker.Refused):
            submit()
        props['LockedHint'] = 'no'
        with self.assertRaises(broker.Refused):
            submit(None)
        with self.assertRaises(broker.Refused):
            submit(payload=data | dict(url='https://invalid/'))
        socket_mock.assert_not_called()
        sock.getsockopt.return_value = broker.struct.pack('3i', 41, 1, 1)
        with self.assertRaises(broker.Refused):
            submit()
        sock.getsockopt.return_value = broker.struct.pack('3i', 42, 1, 1)
        sock.recv.return_value = b''
        with self.assertRaises(broker.Refused):
            submit()
        run.assert_not_called()
        sock.recv.return_value = b'ok\n'
        self.assertEqual(submit()['status'], 'ok')
        self.assertEqual(json.loads(run.call_args.kwargs['input']), self.request)
        self.assertEqual(run.call_args.kwargs['pass_fds'], (self.peer.fileno(),))

    def test_single_leaf_and_no_request_on_revocation_or_disconnect(self):
        with patch.object(probe, 'rules_speed', return_value={'status': 'ok'}) as drive:
            def submit():
                return probe.speed(self.cfg, self.request, self.peer, self.route)
            self.assertEqual(submit()['status'], 'ok')
            self.assertEqual(drive.call_args.args[1], 'node / +')
            self.route.module.return_value.speed_binding.return_value = None
            self.assertEqual(submit()['error'], 'controller-denied')
            self.route.module.return_value.speed_binding.return_value = 'a' * 64
            self.client.close()
            self.assertEqual(submit()['error'], 'controller-denied')
            drive.assert_called_once()

    def test_rules_request_uses_only_the_controller_and_closes_on_generation_change(self):
        with patch.object(socket, 'socket') as client, patch.object(probe.select, 'select', return_value=([], [], [])):
            reply = probe.rules_speed(self.cfg, self.request['name'], dict(direction='upload', sample='single'),
                                      Mock(side_effect=[True, False]))
            self.assertEqual(reply['error'], 'controller-denied')
            client.assert_called_once_with(socket.AF_UNIX)
            client.return_value.connect.assert_called_once_with(str(self.root / 'core/mihomo.sock'))
            self.assertIn(b'GET /proxies/node%20%2F%20%2B/speed?direction=upload&sample=single HTTP',
                          client.return_value.sendall.call_args.args[0])
            client.return_value.close.assert_called_once()

    def test_fixed_job_grants_only_one_exit_and_flushes_on_error(self):
        self.route.view.return_value = {'routing_applied': 'proxy-only'}
        worker = Mock()
        selected = {'name': 'only'}
        worker.select_pinned_egress.return_value = selected
        worker.node_identity.return_value = 'e' * 64
        self.route.egress_catalog.return_value = worker, [selected, {'name': 'other'}], 'b' * 64
        self.route.node_endpoints.return_value = [(4, '192.0.2.1', 'tcp', 443)]
        data = dict(self.request, id='e' * 64, binding='b' * 64)
        del data['name']
        with patch.object(probe, 'apply') as apply, patch.object(probe, 'fixed_speed', side_effect=OSError) as transfer:
            with self.assertRaises(OSError):
                probe.speed(self.cfg, data, self.peer, self.route)
            self.route.node_endpoints.assert_called_once_with([selected])
            self.assertEqual(json.loads(transfer.call_args.args[2])['nodes'], [selected])
            self.assertEqual(apply.call_count, 2)
            self.assertIn('192.0.2.1', apply.call_args_list[0].args[1])
            self.assertEqual(apply.call_args.args[1], probe.FLUSH)
            apply.reset_mock()
            data['binding'] = 'c' * 64
            self.assertEqual(probe.speed(self.cfg, data, self.peer, self.route)['error'], 'egress-selection-changed')
            apply.assert_not_called()

    def test_fixed_child_stops_on_revocation(self):
        with patch.object(subprocess, 'Popen') as start:
            child = start.return_value.__enter__.return_value
            child.communicate.side_effect = subprocess.TimeoutExpired('core', .15)
            child.poll.return_value = None
            result = probe.fixed_speed(['core'], {}, '{}', Mock(side_effect=[True, True, False]))
            self.assertEqual(result['error'], 'controller-denied')
            child.kill.assert_called_once()
            child.wait.assert_called_once()


class RoutingTests(unittest.TestCase):
    def test_fixed_exit_catalog_binding_expires_when_snapshot_or_route_changes(self):
        source_root = self.root / 'sources'
        source_root.mkdir()
        source_settings = self.root / 'source-settings.json'
        source_settings.write_text(json.dumps({'root': str(source_root)}))
        self.settings.update(source_settings=source_settings, source_tool='broker')
        worker = SimpleNamespace(egress_nodes=Mock(return_value=['approved']),
                                 select_pinned_egress=lambda nodes, egress: egress if egress in nodes else None)
        snapshot = Mock(return_value=(worker, {}, None, Path('/approved/first'), {'revision': 'revision'}))
        broker = SimpleNamespace(selected=Mock(return_value=source_root / 'one'),
                                 pending_revocation=Mock(return_value={}), local_source=snapshot)
        with patch.object(routing, 'module', return_value=broker):
            with routing.transition_locks(self.settings) as source:
                _, _, binding = routing.egress_catalog(self.settings, source)
            routing.check_egress(self.settings, 'approved', binding)
            with self.assertRaises(routing.EgressSelectionChanged):
                routing.check_egress(self.settings, 'removed', binding)
            record = routing.binding(self.settings)
            routing.atomic(self.state / 'routing.json', dict(record, routing_epoch=record['routing_epoch'] + 1))
            with self.assertRaises(routing.EgressSelectionChanged):
                routing.check_egress(self.settings, 'approved', binding)
            routing.atomic(self.state / 'routing.json', record)
            snapshot.return_value = (worker, {}, None, Path('/approved/second'), {'revision': 'revision'})
            with self.assertRaises(routing.EgressSelectionChanged):
                routing.check_egress(self.settings, 'approved', binding)

    def test_unknown_egress_and_cross_egress_proofs_fail_closed(self):
        with self.assertRaises(ValueError):
            routing.begin(self.settings, 'proxy-only', '../node')
        record = routing.binding(self.settings)
        routing.activate(self.settings, 'proxy-only')
        record.update(routing_requested='proxy-only', egress_requested='a' * 64, egress_epoch=1,
            routing_policy_digest=routing.sha(Path(self.settings['policies']['proxy-only']).read_bytes()))
        routing.atomic(self.state / 'routing.json', record)
        (self.state / 'config-digest').write_text('snapshot')
        proof = dict(record, ok=True, digest='snapshot',
            scope={'requests': ['mixed-tcp', 'fake-ip-tcp', 'real-address-dns']},
            **dict.fromkeys(('data_plane_ok', 'route_ok', 'dns_ok', 'tun_ok', 'config_ok', 'listener_ok', 'real_dns_ok'), True))
        for change in (dict(egress_epoch=0), dict(egress_requested='b' * 64)):
            routing.atomic(self.state / 'health.json', proof | change)
            with self.assertRaises(ValueError):
                routing.applied(self.settings)
        routing.atomic(self.state / 'health.json', proof)
        routing.applied(self.settings)
        self.assertEqual(routing.binding(self.settings)['routing_phase'], 'ready')

    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.state = self.root / 'proxy-mode'
        self.state.mkdir()
        (self.state / 'boot-id').write_text('fixture-boot')
        self.settings = dict(enabled=True, state=str(self.state), runtime=str(self.root / 'core'),
                             source_recovery_connmark='0x4c460003', core_link_connmark_bit=2147483648,
                             reference_nft='test-reference-nft',
                             authorization_tool=str(ROOT / 'system/config/network/proxy/authorization.py'),
                             rules_tool=str(ROOT / 'system/config/network/firewall/rules.py'),
                             ip_tunnel_cleanup={'ownership': self.state / 'ip-tunnel-owner.json', 'module': 'tunnel'},
                             policies={}, artifacts={})
        for mode in routing.MODES:
            artifact = self.root / mode
            artifact.mkdir()
            policy = artifact / 'policy.json'
            policy.write_text(json.dumps({'proxy-only': mode == 'proxy-only'}))
            self.settings['policies'][mode] = str(policy)
            self.settings['artifacts'][mode] = str(artifact)
        routing.initialize(self.settings)
        permission = patch.object(routing, 'safe_file', side_effect=lambda path, private=False: Path(path))
        permission.start()
        self.addCleanup(permission.stop)

    def test_boot_defaults_to_rules_and_restarts_do_not_reset_selection(self):
        record = routing.binding(self.settings)
        self.assertEqual(record['routing_requested'], 'rules')
        routing.activate(self.settings, 'proxy-only')
        routing.atomic(self.state / 'routing.json', dict(record, routing_requested='proxy-only',
            routing_policy_digest=routing.sha(Path(self.settings['policies']['proxy-only']).read_bytes()), routing_epoch=2))
        routing.initialize(self.settings)
        self.assertEqual(routing.binding(self.settings)['routing_requested'], 'proxy-only')
        (self.state / 'boot-id').write_text('another-boot')
        with self.assertRaises(ValueError):
            routing.initialize(self.settings)

    def test_direct_switch_rebinds_stale_policy_without_requesting_proxy(self):
        record = routing.binding(self.settings)
        routing.activate(self.settings, 'proxy-only')
        routing.atomic(self.state / 'routing.json', dict(record, routing_requested='proxy-only',
            routing_applied='proxy-only', routing_phase='ready', egress_requested='a' * 64,
            routing_policy_digest=routing.sha(Path(self.settings['policies']['proxy-only']).read_bytes())))
        Path(self.settings['policies']['proxy-only']).write_text('{"proxy-only":true,"changed":true}')
        (self.state / 'intent').write_text('direct')
        routing.initialize(self.settings, 'blocked')
        with self.assertRaises(routing.StalePolicy):
            routing.binding(self.settings)
        routing.initialize(self.settings, 'direct')
        current = routing.binding(self.settings)
        self.assertEqual(current['routing_epoch'], record['routing_epoch'] + 1)
        self.assertEqual(current['routing_requested'], 'rules')
        self.assertIsNone(current['routing_applied'])
        self.assertIsNone(current['egress_requested'])
        self.assertEqual((self.state / 'intent').read_text(), 'direct')
        self.assertFalse((self.state / 'authorized-config').exists())

    def test_blocked_transport_reloads_when_candidate_authority_appears(self):
        record = routing.binding(self.settings)
        routing.activate(self.settings, 'proxy-only')
        routing.atomic(self.state / 'routing.json', dict(record, routing_requested='proxy-only',
            routing_policy_digest=routing.sha(Path(self.settings['policies']['proxy-only']).read_bytes())))
        self.settings.update(topology={'core4': '10.255.253.2', 'core6': 'fd46:6c66:636f::2'},
            interface='mihomo0', uplinks=['uplink'], guest_interfaces=[], guests=[], dhcp_uid=101, stage_tool='stage')
        calls = []

        def firewall_call(settings, *args, **kwargs):
            if 'input' in kwargs and '-e' not in args:
                calls.append(kwargs['input'])
            return SimpleNamespace(stdout='{}')

        verify = Mock()
        with patch.object(routing, 'nft', side_effect=firewall_call), \
                patch.object(routing, 'table_views', side_effect=lambda settings, document,
                             names=tuple(routing.FIREWALL_TABLES.values()), **kwargs: {
                                 name: dict(objects={}, rules={}) for name in names}), \
                patch.object(routing, 'module', return_value=SimpleNamespace(verify=verify)):
            routing.enforce(self.settings, 'blocked')
            effective = Path(self.settings['runtime']) / 'effective'
            effective.mkdir(parents=True)
            (effective / 'source-manifest.json').write_text(json.dumps({'policy':
                routing.binding(self.settings)['routing_policy_digest']}))
            (effective / 'mihomo.yaml').write_text('proxies: [{server: 1.1.1.1, port: 443, type: vless}]')
            (self.state / 'authorized-config').write_text('candidate')
            routing.enforce(self.settings, 'blocked')
            routing.enforce(self.settings, 'blocked')
        self.assertEqual(len(calls), 2)
        self.assertNotIn('elements =', calls[0])
        self.assertIn('1.1.1.1 . tcp . 443', calls[1])
        verify.assert_called_with(effective, self.state / 'config-digest', self.state / 'authorized-config', fast=True)

    def test_corrupt_candidate_cannot_stall_blocked_transport_enforcement(self):
        record = routing.binding(self.settings)
        routing.activate(self.settings, 'proxy-only')
        routing.atomic(self.state / 'routing.json', dict(record, routing_requested='proxy-only',
            routing_policy_digest=routing.sha(Path(self.settings['policies']['proxy-only']).read_bytes())))
        self.settings.update(topology={'core4': '10.255.253.2', 'core6': 'fd46:6c66:636f::2'},
            interface='mihomo0', uplinks=['uplink'], guest_interfaces=[], guests=[], dhcp_uid=101)
        with patch.object(routing, 'endpoints', side_effect=ValueError('invalid snapshot')):
            blocked = routing.firewall(self.settings, 'blocked')
            self.assertNotIn('elements =', blocked)
            self.assertIn('counter drop', blocked)
            with self.assertRaisesRegex(ValueError, 'invalid snapshot'):
                routing.firewall(self.settings, 'proxy')

    def test_unknown_stale_digest_and_foreign_policy_paths_never_become_rules(self):
        original = json.loads((self.state / 'routing.json').read_text())
        for change in (dict(routing_requested='global'), dict(routing_epoch=0), dict(boot_id='old'),
                       dict(routing_policy_digest='0' * 64), dict(routing_phase='accepted')):
            routing.atomic(self.state / 'routing.json', original | change)
            with self.subTest(change=change), self.assertRaises(ValueError):
                routing.binding(self.settings)
        routing.atomic(self.state / 'routing.json', original)
        (self.state / 'routing-active').unlink()
        (self.state / 'routing-active').symlink_to(self.root)
        with self.assertRaises(ValueError):
            routing.binding(self.settings)

    def test_new_generation_requires_explicit_rules_and_retires_old_egress(self):
        previous = dict(routing.binding(self.settings), routing_requested='proxy-only',
                        routing_applied='proxy-only', routing_epoch=3, routing_phase='ready',
                        egress_requested='a' * 64, egress_epoch=2,
                        routing_policy_digest=routing.sha(Path(self.settings['policies']['proxy-only']).read_bytes()))
        routing.activate(self.settings, 'proxy-only')
        routing.atomic(self.state / 'routing.json', previous)
        source = self.root / 'source'
        source.mkdir()
        source_settings = self.root / 'source-settings'
        source_settings.write_text(json.dumps({'root': str(source)}))
        next_artifact = self.root / 'updated-strict'
        next_artifact.mkdir()
        next_policy = next_artifact / 'policy.json'
        next_policy.write_text('{"proxy-only": true, "new-generation": true}')
        self.settings.update(source_settings=source_settings, stage_tool='stage', source_tool='source',
                             ip_tunnel=None)
        self.settings['policies']['proxy-only'] = next_policy
        self.settings['artifacts']['proxy-only'] = next_artifact
        (self.state / 'intent').write_text('proxy')
        (self.state / 'health.json').write_text('old')
        (self.state / 'authorize-window').touch()
        self.settings['ip_tunnel_cleanup']['ownership'].touch()

        routing.initialize(self.settings)
        self.assertEqual(routing.read(self.state / 'routing.json'), previous)
        with self.assertRaises(routing.StalePolicy):
            routing.binding(self.settings)
        with self.assertRaises(routing.StalePolicy):
            routing.begin(self.settings, 'proxy-only', 'b' * 64)
        (self.root / 'proxy-only/policy.json').unlink()
        (self.root / 'proxy-only').rmdir()
        routing.initialize(self.settings)

        calls = Mock()
        stage = SimpleNamespace(clear_refresh=Mock())
        broker = SimpleNamespace(selected=lambda root: root, render_local=calls.render)
        tools = {'stage': stage, 'source': broker, 'tunnel': SimpleNamespace(stop=calls.stop)}
        with patch.object(routing, 'module', side_effect=lambda path, _: tools[path]), \
                patch.object(routing, 'enforce', calls.enforce):
            routing.begin(self.settings, 'rules')

        record = routing.binding(self.settings)
        self.assertEqual((record['routing_requested'], record['routing_epoch']), ('rules', 4))
        self.assertEqual((record['egress_requested'], record['egress_epoch']), (None, 3))
        self.assertEqual(record['routing_phase'], 'verifying')
        self.assertFalse((self.state / 'health.json').exists())
        self.assertEqual([call[0] for call in calls.mock_calls], ['enforce', 'stop', 'render'])

    def test_partial_cross_epoch_and_cross_digest_proofs_cannot_apply_routing(self):
        record = routing.binding(self.settings)
        (self.state / 'config-digest').write_text('snapshot')
        proof = dict(ok=True, boot_id='fixture-boot', digest='snapshot',
                     routing_epoch=record['routing_epoch'], routing_policy_digest=record['routing_policy_digest'],
                     scope={'requests': ['mixed-tcp', 'fake-ip-tcp']},
                     **dict.fromkeys(('data_plane_ok', 'route_ok', 'dns_ok', 'tun_ok', 'config_ok', 'listener_ok'), True))
        for change in (dict(ok=False, data_plane_ok=True), dict(routing_epoch=0),
                       dict(routing_policy_digest='b' * 64), dict(digest='another'), dict(boot_id='old'),
                       dict(scope={'requests': []}), dict(tun_ok=False), dict(dns_ok=False)):
            routing.atomic(self.state / 'health.json', proof | change)
            with self.subTest(change=change), self.assertRaises(ValueError):
                routing.applied(self.settings)
        self.assertIsNone(routing.binding(self.settings)['routing_applied'])
        routing.atomic(self.state / 'health.json', proof)
        routing.applied(self.settings)
        applied = routing.binding(self.settings)
        self.assertEqual((applied['routing_applied'], applied['routing_phase']), ('rules', 'ready'))

    def test_preparation_failure_revokes_authority_and_preserves_the_requested_mode(self):
        source = self.root / 'source'
        source.mkdir()
        source_settings = self.root / 'source-settings'
        source_settings.write_text(json.dumps({'root': str(source)}))
        self.settings.update(source_settings=str(source_settings), stage_tool='stage', source_tool='source')
        for name in ('authorized-config', 'config-digest', 'health.json'):
            (self.state / name).write_text('old')
        (self.state / 'intent').write_text('proxy')
        stage = SimpleNamespace(clear_refresh=Mock())
        broker = SimpleNamespace(selected=lambda root: root, render_local=Mock(side_effect=ValueError('refused')))
        with patch.object(routing, 'module', side_effect=lambda path, _: stage if path == 'stage' else broker), \
                patch.object(routing, 'enforce') as enforce:
            with self.assertRaises(ValueError):
                routing.begin(self.settings, 'proxy-only')
        self.assertFalse((self.state / 'authorized-config').exists())
        self.assertFalse((self.state / 'health.json').exists())
        self.assertEqual(routing.binding(self.settings)['routing_requested'], 'proxy-only')
        self.assertEqual((self.state / 'intent').read_text(), 'proxy')
        enforce.assert_called_once_with(self.settings, 'blocked')

    def test_direct_transition_retires_a_pending_routing_epoch(self):
        previous = routing.binding(self.settings)
        self.assertEqual(previous['routing_phase'], 'verifying')
        routing.initialize(self.settings, 'direct')
        inactive = routing.binding(self.settings)
        self.assertEqual(inactive['routing_phase'], 'inactive')
        self.assertEqual(inactive['routing_requested'], previous['routing_requested'])
        self.assertEqual(inactive['routing_epoch'], previous['routing_epoch'] + 1)
        self.assertIsNone(inactive['routing_applied'])
        routing.initialize(self.settings, 'direct')
        self.assertEqual(routing.binding(self.settings), inactive)

    def test_interrupted_preparation_removes_partial_authority_and_restores_verifying_phase(self):
        record = dict(routing.binding(self.settings), routing_phase='preparing')
        routing.atomic(self.state / 'routing.json', record)
        routing.activate(self.settings, 'proxy-only')
        (self.state / 'intent').write_text('proxy')
        for name in ('authorized-config', 'config-digest', 'health.json'):
            (self.state / name).write_text('partial')

        routing.recover(self.settings)

        self.assertEqual(routing.binding(self.settings), dict(record, routing_phase='verifying'))
        self.assertEqual((self.state / 'intent').read_text(), 'proxy')
        for name in ('authorized-config', 'config-digest', 'health.json'):
            self.assertFalse((self.state / name).exists())

    def test_recovery_reopens_older_failed_records_with_existing_authority(self):
        record = dict(routing.binding(self.settings), routing_phase='failed')
        routing.atomic(self.state / 'routing.json', record)
        authority = self.state / 'authorized-config'
        authority.write_text('validated')

        routing.recover(self.settings)

        self.assertEqual(routing.binding(self.settings), dict(record, routing_phase='verifying'))
        self.assertEqual(authority.read_text(), 'validated')

    def test_recovery_never_adopts_a_changed_policy(self):
        record = dict(routing.binding(self.settings), routing_phase='failed')
        routing.atomic(self.state / 'routing.json', record)
        Path(self.settings['policies']['rules']).write_text('{}')

        with self.assertRaises(routing.StalePolicy):
            routing.recover(self.settings)

        self.assertEqual(routing.read(self.state / 'routing.json'), record)

    def test_status_redacts_bad_records_and_marks_applied_policy_mismatch(self):
        record = routing.binding(self.settings)
        info = SimpleNamespace(st_uid=0, st_mode=stat.S_IFREG | 0o644)
        with patch.object(Path, 'lstat', return_value=info):
            view = state.routing_view(self.root, record, 'fixture-boot')
            self.assertTrue(view['routing_consistent'])
            view = state.routing_view(self.root, record | dict(routing_epoch=2), 'fixture-boot')
            self.assertFalse(view['routing_consistent'])
            routing.atomic(self.state / 'routing.json', record | dict(routing_requested='private-token'))
            view = state.routing_view(self.root, record, 'fixture-boot')
            self.assertEqual(view['routing_requested'], 'unknown')
            self.assertNotIn('private-token', json.dumps(view))

    def test_strict_dns_failure_does_not_fall_back_to_host_unbound(self):
        record = routing.binding(self.settings)
        routing.atomic(self.state / 'routing.json', record | dict(routing_requested='proxy-only'))
        (self.state / 'intent').write_text('proxy')
        packet = b'\x12\x34\x01\x00\x00\x01' + b'\x00' * 6 + b'\x01a\x00\x00\x01\x00\x01'
        fake = Mock()
        fake.__enter__ = Mock(return_value=fake)
        fake.__exit__ = Mock(return_value=False)
        fake.connect.side_effect = ConnectionRefusedError()
        with patch.object(Path, 'lstat', return_value=SimpleNamespace(st_uid=0, st_mode=stat.S_IFREG | 0o644)), \
                patch.object(dns.socket, 'socket', return_value=fake), patch.object(dns.socket, 'create_connection') as host:
            with self.assertRaises(ConnectionRefusedError):
                dns.query({'state': str(self.state)}, packet)
            host.assert_not_called()
        reply = dns.error_reply(packet)
        self.assertEqual(reply[:2], packet[:2])
        self.assertEqual(reply[3] & 15, 2)
        self.assertFalse(reply[3] & 32, 'SERVFAIL cannot claim authenticated data')

    def test_dns_stream_deadline_is_shared_across_all_bytes(self):
        stream = Mock()
        stream.recv.return_value = b'x'
        with patch.object(dns.time, 'monotonic', side_effect=[0.0, .4, 1.1]):
            with self.assertRaises(TimeoutError):
                dns.receive(stream, 4, 1)
        self.assertEqual(stream.recv.call_count, 2)

    def test_stale_application_real_dns_route_cannot_use_the_infrastructure_resolver(self):
        packet = b'\x12\x34\x01\x00\x00\x01' + b'\x00' * 6 + b'\x01a\x00\x00\x01\x00\x01'
        settings = {'state': str(self.state), 'infrastructure_validator_port': 1061}
        for intent in ('direct', 'proxy'):
            (self.state / 'intent').write_text(intent)
            with patch.object(Path, 'lstat', return_value=SimpleNamespace(st_uid=0, st_mode=stat.S_IFREG | 0o644)), \
                    patch.object(dns.socket, 'create_connection') as host, patch.object(dns, 'exchange'):
                with self.assertRaisesRegex(ValueError, 'application DNS unavailable'):
                    dns.query(settings, packet)
                host.assert_not_called()
                dns.query(settings, packet, infrastructure=True)
                self.assertEqual(host.call_args.args, (('127.0.0.1', 1061),))

    def test_nft_echo_and_listing_preserve_exact_node_tuples(self):
        table = {'table': {'family': 'inet', 'name': 'lf_routing'}}
        declaration = dict(family='inet', table='lf_routing', name='nodes4',
                           type=['ipv4_addr', 'inet_proto', 'inet_service'])
        echo = {'nftables': [{'add': entry} for entry in [table, {'set': declaration}, {'element': dict(
            family='inet', table='lf_routing', name='nodes4', elem={'set': [{'concat': ['1.1.1.1', 6, 443]}]})}]]}
        live = {'nftables': [table, {'set': declaration | dict(elem=[{'concat': ['1.1.1.1', 'tcp', 443]}])}]}
        self.assertEqual(routing.table_view(self.settings, echo), routing.table_view(self.settings, live))
        changed = copy.deepcopy(live)
        changed['nftables'][1]['set']['elem'][0]['concat'][2] = 8443
        self.assertNotEqual(routing.table_view(self.settings, echo), routing.table_view(self.settings, changed))

    def test_commit_checks_the_live_transaction_against_an_isolated_reference(self):
        self.settings.update(topology={'core4': '10.255.253.2', 'core6': 'fd46:6c66:636f::2'},
            interface='mihomo0', uplinks=['uplink'], guest_interfaces=[], guests=[], dhcp_uid=101)
        names = ('lf_routing', 'lf_policy_guard')
        live = {name: [{'table': {'family': 'inet', 'name': name}}] for name in names}
        guard = live['lf_policy_guard']
        guard.extend({'chain': {'family': 'inet', 'table': 'lf_policy_guard', 'name': chain}}
                     for chain in ('lf_guard_require_input', 'lf_routing_require_input'))
        echo = [{'add': entry} for entries in live.values() for entry in entries]
        transactions = []
        references = []
        reads = []

        def firewall_call(settings, *args, **kwargs):
            if '-e' in args:
                references.append(kwargs['input'])
                self.assertTrue(kwargs['reference'])
                return SimpleNamespace(stdout=json.dumps({'nftables': echo}))
            if '-f' in args:
                self.assertFalse(kwargs.get('reference', False))
                transactions.append(kwargs['input'])
                return SimpleNamespace(stdout='')
            self.assertEqual(args, ('-j', 'list', 'ruleset'))
            reads.append(args)
            return SimpleNamespace(stdout=json.dumps({'nftables': [entry for entries in live.values() for entry in entries]}))

        prefix = 'table inet fixture_main { }\n'
        reset = ('flush chain inet lf_policy_guard lf_routing_require_input\n'
                 'destroy chain inet lf_policy_guard lf_routing_require_input\n')
        observed = {'nftables': [entry for entries in live.values() for entry in entries]}
        with patch.object(routing, 'nft', side_effect=firewall_call), \
                patch.object(routing, 'binding', side_effect=FileNotFoundError):
            routing.commit(self.settings, 'blocked', prefix, observed)
            script = routing.firewall(self.settings, 'blocked')
            self.assertEqual(references, [script])
            self.assertEqual(transactions, [reset + prefix + '\n' + script])
            self.assertEqual(len(reads), 1)
            routing.check(self.settings, 'blocked', observed)
            self.assertEqual(len(reads), 1)
            with patch.dict(live, {'lf_policy_guard': []}):
                with self.assertRaisesRegex(ValueError, 'routing guard table is absent'):
                    routing.check(self.settings, 'blocked')
            with patch.dict(live, {'lf_routing': []}):
                with self.assertRaisesRegex(ValueError, 'routing firewall is absent'):
                    routing.check(self.settings, 'blocked')
            guard.pop()
            with self.assertRaisesRegex(ValueError, 'routing firewall differs'):
                routing.check(self.settings, 'blocked')
            with self.assertRaisesRegex(ValueError, 'routing firewall differs'):
                routing.commit(self.settings, 'blocked', prefix, observed)
            self.assertEqual(len(reads), 5)

    def test_fixed_tcp_alternate_is_bound_to_the_snapshot_and_port(self):
        runtime = self.root / 'runtime'
        directory = runtime / 'effective'
        directory.mkdir(parents=True)
        self.settings.update(runtime=str(runtime), stage_tool='unused')
        (self.state / 'authorized-config').touch()
        record = dict(routing_policy_digest='policy')
        (directory / 'source-manifest.json').write_text(json.dumps(dict(policy='policy')))
        node = dict(server='1.1.1.1', port=443, type='trojan',
                    **{'lf-node-alternates': ['2606:4700:4700::1111']})
        profile = directory / 'mihomo.yaml'
        profile.write_text(json.dumps(dict(proxies=[node])))
        with patch.object(routing, 'module', return_value=SimpleNamespace(verify=Mock())):
            self.assertEqual(routing.endpoints(self.settings, record), [
                (4, '1.1.1.1', 'tcp', 443), (4, '1.1.1.1', 'udp', 443),
                (6, '2606:4700:4700::1111', 'tcp', 443)])
            self.assertEqual(routing.endpoints(self.settings, dict(routing_policy_digest='other')), [])
            profile.write_text(json.dumps(dict(proxies=[dict(node, type='anytls', udp=True)])))
            self.assertEqual(routing.endpoints(self.settings, record), [
                (4, '1.1.1.1', 'tcp', 443), (6, '2606:4700:4700::1111', 'tcp', 443)])
            node['lf-node-alternates'] = ['169.254.169.254']
            profile.write_text(json.dumps(dict(proxies=[node])))
            with self.assertRaises(ValueError):
                routing.endpoints(self.settings, record)


if __name__ == '__main__':
    unittest.main()
