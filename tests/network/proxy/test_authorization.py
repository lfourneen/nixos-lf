"""Authorization replay, generation, suspend and ambiguous-commit regressions."""
import copy
import importlib.util
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch


spec = importlib.util.spec_from_file_location('authorization', sys.argv.pop(1))
authorization = importlib.util.module_from_spec(spec)
spec.loader.exec_module(authorization)


class AuthorizationTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.root = Path(self.directory.name)
        self.state = self.root / 'proxy-mode'
        self.state.mkdir()
        (self.root / 'dns-policy').mkdir()
        self.settings = {'nft': 'nft', 'seconds': 60}
        self.proof = dict(ok=True, boot_id='boot', digest='digest', policy_version=7,
                          monotonic_seconds=100., proof_id='one', authorization_epoch='0')
        self.write('health.json', self.proof)
        self.write('state.json', dict(mode='proxy', policy_version=8))
        for name, value in [('boot-id', 'boot'), ('config-digest', 'digest'), ('intent', 'proxy')]:
            (self.state / name).write_text(value + '\n')
        self.transactions = []

    def write(self, name, value):
        (self.state / name).write_text(json.dumps(value))

    def nft(self, argv, **kwargs):
        self.transactions.append(kwargs['input'])
        return subprocess.CompletedProcess(argv, 0)

    def grant(self, now=110, run=None):
        authorization.grant(self.settings, 7, self.root, now=now, run=run or self.nft)

    def test_speed_generation_tracks_source_and_authority_but_survives_renewals(self):
        policy = dict(mode='proxy', policy_version=7, isolation_backend='microvm', routing_epoch=2, routing_policy_digest='policy',
                      routing_requested='rules', routing_applied='rules', routing_phase='ready',
                      authorization_lease_seconds=60, boot_id='boot')
        self.write('state.json', policy)
        self.write('routing.json', policy)
        (self.state / 'authorized-config').write_text('digest')
        (self.root / 'netsec').mkdir()
        self.write('../netsec/state.json', dict(version=7, boot_id='boot', result='ok'))
        source = dict(source_id='a', revision=1, boot_id='boot', snapshot='digest')
        self.write('source.json', source)
        lease = dict(self.proof, isolation_backend='microvm', routing_epoch=2, routing_policy_digest='policy', core_stamp='one', until=1e12)
        self.write('authorization.json', lease)
        def generation():
            return authorization.speed_binding(self.root)
        initial = generation()
        self.assertTrue(initial)
        self.assertEqual(initial, authorization.speed_binding(self.root, public_snapshot=True))
        self.write('authorization.json', dict(lease, proof_id='two', until=2e12))
        self.assertEqual(generation(), initial)
        self.write('source.json', dict(source, revision=2))
        self.assertNotEqual(generation(), initial)
        self.write('source.json', source)
        self.write('authorization.json', dict(lease, core_stamp='two'))
        self.assertNotEqual(generation(), initial)
        self.write('authorization.json', dict(lease, until=0))
        self.assertIsNone(generation())
        self.write('authorization.json', lease)
        (self.state / 'authorization-epoch').write_text('1')
        self.assertIsNone(generation())

    def test_blocked_measurement_generation_is_not_an_application_lease(self):
        now = time.clock_gettime(time.CLOCK_BOOTTIME)
        policy = dict(mode='blocked', policy_version=7, isolation_backend='microvm', routing_epoch=2,
                      routing_policy_digest='policy', routing_requested='rules', routing_applied='rules',
                      routing_phase='ready', boot_id='boot')
        self.write('state.json', policy)
        self.write('routing.json', policy)
        (self.state / 'status').write_text('blocked')
        (self.root / 'netsec').mkdir()
        self.write('../netsec/state.json', dict(version=7, result='ok', detail='blocked', boot_id='boot', monotonic_seconds=now))
        self.write('heartbeat.json', dict(mode='blocked', policy_version=7, monotonic_seconds=now))
        self.write('source.json', dict(source_id='a', revision=1, boot_id='boot', snapshot='digest'))
        def generation():
            return authorization.speed_binding(self.root)
        initial = generation()
        self.assertTrue(initial)
        self.assertEqual(initial, authorization.speed_binding(self.root, public_snapshot=True))
        self.assertFalse((self.state / 'authorization.json').exists())
        (self.state / 'authorization-epoch').write_text('2')
        self.assertTrue(generation())
        self.assertNotEqual(initial, generation())
        for mismatch in (dict(routing_epoch=3), dict(routing_phase='preparing'), dict(boot_id='old'),
                         dict(pending_comparison=True), dict(chain={'entry': 'other'})):
            self.write('routing.json', policy | mismatch)
            self.assertIsNone(generation())
        self.write('routing.json', policy)
        for name in ('../dns-policy/sleeping', '../netsec/failed', 'chain-stopping'):
            (self.state / name).touch()
            self.assertIsNone(generation())
            (self.state / name).unlink()
        (self.state / 'intent').write_text('direct')
        self.assertIsNone(generation())
        (self.state / 'intent').write_text('proxy')
        self.write('heartbeat.json', dict(mode='blocked', policy_version=7, monotonic_seconds=now-121))
        self.assertIsNone(generation())

    def test_once_only_remaining_lifetime_and_fresh_recovery(self):
        self.grant()
        self.assertIn('timeout 50000ms', self.transactions[0])
        self.assertEqual(json.loads((self.state / 'authorization.json').read_text())['until'], 160)
        with self.assertRaises(ValueError):
            self.grant(now=115)
        self.assertEqual(len(self.transactions), 1)
        self.write('health.json', dict(self.proof, proof_id='two', monotonic_seconds=120))
        self.grant(now=125)
        self.assertEqual(len(self.transactions), 2)

    def test_stale_failed_cross_boot_generation_digest_and_future_proofs(self):
        invalid = [dict(ok=False), dict(ok=False, data_plane_ok=True, dns_ok=False, tun_ok=False),
                   dict(ok=False, data_plane_ok=True, dns_ok=True, tun_ok=False),
                   dict(boot_id='old'), dict(digest='old'), dict(policy_version=6),
                   dict(monotonic_seconds=0), dict(monotonic_seconds=120), dict(monotonic_seconds=float('nan')),
                   dict(proof_id=''), dict(authorization_epoch='old')]
        for change in invalid:
            with self.subTest(change=change):
                self.write('health.json', dict(self.proof, **change))
                with self.assertRaises(ValueError):
                    self.grant()
        self.assertFalse(self.transactions)

    def test_operator_changes_sleep_and_resume_require_new_proof(self):
        for policy in [dict(mode='blocked', policy_version=8), dict(mode='proxy', policy_version=9)]:
            self.write('state.json', policy)
            with self.assertRaises(ValueError): self.grant()
        self.write('state.json', dict(mode='proxy', policy_version=8))
        (self.root / 'dns-policy/sleeping').touch()
        with self.assertRaises(ValueError): self.grant()
        (self.root / 'dns-policy/sleeping').unlink()
        (self.state / 'authorization-epoch').write_text('1\n')
        with self.assertRaises(ValueError): self.grant()
        self.write('health.json', dict(self.proof, authorization_epoch='1'))
        self.grant()

    def test_ambiguous_kernel_apply_consumes_proof_without_claiming_access(self):
        def failed(argv, **kwargs):
            raise subprocess.CalledProcessError(1, argv)
        with self.assertRaises(subprocess.CalledProcessError): self.grant(run=failed)
        self.assertEqual(json.loads((self.state / 'authorization.json').read_text())['until'], 0)
        with self.assertRaises(ValueError): self.grant()
        self.assertFalse(self.transactions)

    def test_renewal_keeps_only_the_last_committed_deadline_until_nft_returns(self):
        self.grant()
        public = self.state / 'authorization.json'
        old = public.read_bytes()
        self.write('health.json', dict(self.proof, proof_id='two', monotonic_seconds=120))

        def interrupted(*args, **kwargs):
            self.assertEqual(public.read_bytes(), old)
            raise subprocess.TimeoutExpired('nft', 5)

        with self.assertRaises(subprocess.TimeoutExpired):
            self.grant(now=125, run=interrupted)
        self.assertEqual(public.read_bytes(), old)
        with self.assertRaises(ValueError):
            self.grant(now=125)
        self.write('health.json', dict(self.proof, proof_id='three', monotonic_seconds=130))
        def commit(*args, **kwargs):
            self.assertEqual(public.read_bytes(), old)
            return self.nft(*args, **kwargs)
        self.grant(now=135, run=commit)
        self.assertEqual(json.loads(public.read_text())['until'], 190)
        self.write('health.json', self.proof)
        with self.assertRaises(ValueError):
            self.grant(now=135)

    def test_legacy_or_rebound_lease_is_never_carried_across_commit(self):
        public = self.state / 'authorization.json'
        self.write(public, dict(boot_id='boot', proof_id='one', policy_version=8, until=160))
        with self.assertRaises(ValueError):
            self.grant()
        def pending(*args, **kwargs):
            self.assertEqual(json.loads(public.read_text())['until'], 0)
            return self.nft(*args, **kwargs)
        self.write('health.json', dict(self.proof, proof_id='two', monotonic_seconds=115))
        self.grant(now=120, run=pending)
        (self.state / 'authorization-epoch').write_text('1')
        with self.assertRaises(ValueError):
            self.grant(now=120)
        self.write('health.json', dict(self.proof, proof_id='three', authorization_epoch='1', monotonic_seconds=125))
        self.grant(now=130, run=pending)

    def test_desktop_fallback_is_published_only_by_a_successful_commit(self):
        self.grant()
        public = self.state / 'authorization.json'
        fallback = 'e' * 64
        self.write('health.json', dict(self.proof, proof_id='two', monotonic_seconds=115, delay_fallback=fallback))
        def pending(*args, **kwargs):
            self.assertNotIn('delay_fallback', json.loads(public.read_text()))
            return self.nft(*args, **kwargs)
        self.grant(now=120, run=pending)
        lease = json.loads(public.read_text())
        self.assertEqual((lease['delay_fallback'], lease['monotonic_seconds']), (fallback, 115))
        self.write('health.json', dict(self.proof, proof_id='three', monotonic_seconds=125))
        self.grant(now=130)
        self.assertNotIn('delay_fallback', json.loads(public.read_text()))

    def test_rules_outage_can_use_only_the_remaining_authorized_lease(self):
        routing = dict(routing_requested='rules', routing_applied='rules', routing_phase='ready',
                       isolation_backend='microvm', routing_epoch=4, routing_policy_digest='a' * 64)
        policy = dict(mode='proxy', policy_version=8, authorization_lease_seconds=60, **routing)
        selection = dict(boot_id='boot', **routing)
        lease = dict(boot_id='boot', policy_version=8, authorization_epoch='0', digest='digest', until=160,
                     isolation_backend='microvm', routing_epoch=4, routing_policy_digest='a' * 64)
        (self.state / 'authorized-config').write_text('digest\n')
        records = {'state.json': policy, 'routing.json': selection, 'authorization.json': lease}
        for name, record in records.items():
            self.write(name, record)
        self.assertTrue(authorization.rules_lease_active(self.root, now=159.9))
        self.assertFalse(authorization.rules_lease_active(self.root, now=160))
        for name, change in (
            ('state.json', {'mode': 'blocked'}), ('state.json', {'policy_version': 9}),
            ('routing.json', {'routing_requested': 'proxy-only'}), ('routing.json', {'routing_epoch': 5}),
            ('authorization.json', {'authorization_epoch': '1'}), ('authorization.json', {'digest': 'old'}),
        ):
            with self.subTest(change=change):
                self.write(name, records[name] | change)
                self.assertFalse(authorization.rules_lease_active(self.root, now=159.9))
                self.write(name, records[name])
        for name, record in records.items():
            self.write(name, dict(record, isolation_backend='netns'))
        self.assertFalse(authorization.rules_lease_active(self.root, now=159.9))
        for name, record in records.items():
            self.write(name, record)
        (self.root / 'dns-policy/sleeping').touch()
        self.assertFalse(authorization.rules_lease_active(self.root, now=159.9))
        self.assertFalse(self.transactions)
        self.assertEqual(json.loads((self.state / 'authorization.json').read_text()), lease)

    def test_observer_outage_requires_the_same_running_core_and_snapshot(self):
        self.write('state.json', dict(mode='proxy', policy_version=8, authorization_lease_seconds=60))
        self.write('health.json', dict(self.proof, core_stamp='123'))
        (self.state / 'authorized-config').write_text('digest\n')
        self.write('source.json', dict(boot_id='boot', snapshot='digest'))
        self.grant()
        record = (self.state / 'authorization.json').read_bytes()

        for public_snapshot in (False, True):
            def active(now=159.9, stamp='123', version=8):
                return authorization.lease_active(self.root, now=now, core_stamp=stamp, version=version,
                                                  public_snapshot=public_snapshot)

            self.assertTrue(active())
            self.assertFalse(active(now=160))
            self.assertFalse(active(stamp='124'))
            self.assertFalse(active(stamp=''))
            self.assertFalse(active(version=9))
            alarm = self.root / 'netsec/failed'
            alarm.parent.mkdir(exist_ok=True)
            alarm.touch()
            self.assertFalse(active())
            alarm.unlink()
            (self.state / 'authorization-epoch').write_text('1\n')
            self.assertFalse(active())
            (self.state / 'authorization-epoch').unlink()

        (self.state / 'config-digest').write_text('other\n')
        self.assertFalse(authorization.lease_active(self.root, now=159.9, core_stamp='123', version=8))
        self.write('source.json', dict(boot_id='boot', snapshot='other'))
        self.assertFalse(authorization.lease_active(self.root, now=159.9, core_stamp='123', version=8,
                                                    public_snapshot=True))
        self.assertEqual((self.state / 'authorization.json').read_bytes(), record)
        self.assertEqual(len(self.transactions), 1)

    def test_routing_epoch_backend_and_policy_digest_cannot_reuse_an_old_full_proof(self):
        binding = dict(isolation_backend='microvm', routing_requested='proxy-only', routing_applied='proxy-only',
                       routing_phase='ready', routing_epoch=4, routing_policy_digest='a' * 64,
                       egress_requested='c' * 64, egress_epoch=2)
        self.write('state.json', dict(mode='proxy', policy_version=8, **binding))
        self.write('routing.json', dict(boot_id='boot', **binding))
        proof = dict(self.proof, **binding, scope={'requests': ['mixed-tcp', 'fake-ip-tcp', 'real-address-dns']},
                     **dict.fromkeys(('data_plane_ok', 'route_ok', 'dns_ok', 'tun_ok', 'config_ok', 'listener_ok', 'real_dns_ok'), True))
        self.write('health.json', proof)
        for change in (dict(routing_epoch=3), dict(isolation_backend='netns'), dict(routing_policy_digest='b' * 64),
                       dict(egress_requested='d' * 64), dict(egress_epoch=1)):
            self.write('health.json', proof | change)
            with self.assertRaises(ValueError):
                self.grant()
        self.assertFalse(self.transactions)
        self.write('health.json', proof)
        self.grant()
        lease = json.loads((self.state / 'authorization.json').read_text())
        self.assertEqual(lease['isolation_backend'], 'microvm')
        self.assertEqual(lease['routing_epoch'], 4)
        self.assertEqual(lease['routing_policy_digest'], 'a' * 64)

    def test_guest_success_cannot_replace_host_proofs_or_rebind_an_entry(self):
        binding = dict(isolation_backend='microvm', routing_requested='rules', routing_applied='rules',
                       routing_phase='ready', routing_epoch=4, routing_policy_digest='a' * 64)
        chain = dict(entry='1' * 64, exit='2' * 64, identity='3' * 64, identity_entry='4' * 64)
        (self.state / 'authorized-config').write_text('digest')
        self.write('state.json', dict(mode='proxy', policy_version=8, chain=chain, authorization_lease_seconds=60, **binding))
        self.write('routing.json', dict(boot_id='boot', chain=chain, chain_snapshot='digest', **binding))
        claim = dict(self.proof, **binding, chain=chain, entry_stamp='entry/22', core_stamp='42')
        observations = ('data_plane_ok', 'route_ok', 'dns_ok', 'tun_ok', 'config_ok', 'listener_ok')
        proof = dict(claim, scope={'requests': ['mixed-tcp', 'fake-ip-tcp']}, **dict.fromkeys(observations, True))
        with patch.object(authorization, 'entry_stamp', return_value='entry/22'):
            for failed in [claim, dict(proof, entry_stamp='entry/21'), dict(proof, chain=dict(chain, identity_entry=chain['entry'])),
                           dict(proof, scope={'requests': ['mixed-tcp']}), *(proof | {field: False} for field in observations)]:
                self.write('health.json', failed)
                with self.assertRaises(ValueError):
                    self.grant()
            self.assertFalse(self.transactions)
            self.write('health.json', proof)
            self.grant()
            self.assertEqual(len(self.transactions), 1)
            lease = json.loads((self.state / 'authorization.json').read_text())
            self.assertEqual(lease['chain'], chain)
            self.assertTrue(authorization.lease_active(self.root, now=110, core_stamp='42'))
            self.assertFalse(authorization.lease_active(self.root, now=110, core_stamp='41'))
            self.assertFalse(authorization.lease_active(self.root, now=160, core_stamp='42'))
            self.assertIn('ipv4 timeout 50000ms, ipv6 timeout 50000ms', self.transactions[0])

    def test_wireguard_lease_needs_both_echo_paths(self):
        proof = dict(ok=True, scope={'requests': ['mixed-tcp', 'fake-ip-tcp', 'real-address-dns',
                                                  'icmp4-echo', 'icmp6-echo']},
                     **dict.fromkeys(('data_plane_ok', 'route_ok', 'dns_ok', 'tun_ok', 'config_ok',
                                      'listener_ok', 'real_dns_ok', 'ip_tunnel_ok'), True))
        for family in ('icmp4-echo', 'icmp6-echo'):
            without_echo = dict(proof, scope={'requests': [name for name in proof['scope']['requests'] if name != family]})
            self.assertFalse(authorization.full_routing_proof(without_echo, 'proxy-only', {}))
        self.assertFalse(authorization.full_routing_proof(dict(proof, ip_tunnel_ok=False), 'proxy-only', {}))
        self.assertTrue(authorization.full_routing_proof(proof, 'proxy-only', {}))


unittest.main()
