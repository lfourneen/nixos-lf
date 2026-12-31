"""Read-only state views used by proxy-status and proxy-inspect."""

import hashlib
import importlib.util
import json
from pathlib import Path
import sys
import tempfile
import time
import unittest

source = Path(sys.argv.pop(1)) if len(sys.argv) > 1 else (
    Path(__file__).resolve().parents[3] / 'system/config/network/proxy/state.py')
spec = importlib.util.spec_from_file_location('network_state', source)
state = importlib.util.module_from_spec(spec)
spec.loader.exec_module(state)

BOOT = '00000000-1111-2222-3333-444444444444'
NORMALIZED = 'external-controller-unix: /run/mihomo-core/core/mihomo.sock\nmode: rule\n'


class StateTests(unittest.TestCase):
    def test_application_observations_expire_on_policy_or_snapshot_change(self):
        policy = self.root / 'proxy-mode/state.json'
        source = self.root / 'proxy-mode/source.json'
        policy.write_text(json.dumps(dict(mode='proxy', policy_version=4, routing_epoch=2)))
        source.write_text(json.dumps(dict(boot_id=BOOT, snapshot='a' * 64)))
        report = self.root / 'proxy-application-health/status.json'
        report.parent.mkdir()
        report.write_text(json.dumps(dict(binding=state.application_probe_binding(self.root),
            checks={'system-dns': 'passed', 'strict-https': 'failed', 'unexpected': 'passed'},
            at=time.time(), monotonic_seconds=time.clock_gettime(time.CLOCK_BOOTTIME))))
        self.assertEqual(state.application_health(self.root)['checks'], {'system-dns': 'passed', 'strict-https': 'failed'})
        source.write_text(json.dumps(dict(boot_id=BOOT, snapshot='b' * 64)))
        self.assertEqual(state.application_health(self.root), {})

    def test_active_source_is_bound_to_boot_and_sanitized(self):
        record = {'boot_id': BOOT, 'provenance': 'controlled-fetch',
                  'source_id': 'secondary', 'revision': 'a' * 64}
        path = self.root / 'proxy-mode/source.json'
        path.write_text(json.dumps(record))
        self.assertEqual(state.source_trust(self.root, BOOT)['source_id'], 'secondary')
        path.write_text(json.dumps(dict(record, dropped=3)))
        self.assertEqual(state.source_trust(self.root, BOOT)['dropped'], 3)
        path.write_text(json.dumps(dict(record, dropped='3')))
        self.assertEqual(state.source_trust(self.root, BOOT)['dropped'], 0)
        path.write_text(json.dumps(dict(record, source_id='https://private.invalid/token')))
        self.assertEqual(state.source_trust(self.root, BOOT)['source_id'], '')
        self.assertNotIn('source_id', state.source_trust(self.root, 'other-boot'))

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        (self.root / 'proxy-mode').mkdir()
        (self.root / 'proxy-mode/boot-id').write_text(BOOT + '\n')
        self.profiles = self.root / 'profiles.yaml'
        self.profiles.write_text(
            'current: a\nitems:\n'
            '- {uid: a, type: remote, updated: 1000, option: {update_interval: 1440, allow_auto_update: true}}\n'
            '- {uid: b, type: remote, updated: 2000, option: {update_interval: 60}}\n')

    def write_refresh(self, **values):
        record = {'at': 1000, 'boot_id': BOOT, 'policy': 'auto', 'result': 'accepted',
                  'reason': 'unknown', 'digest': 'a' * 64, 'previous_digest': 'b' * 64,
                  'snapshot_at': 900, 'last_accepted_at': 1000, 'history': []}
        record.update(values)
        (self.root / 'proxy-mode/profile-refresh.json').write_text(json.dumps(record))

    def test_refresh_allowlist_rejects_unknown_values(self):
        self.write_refresh()
        value = state.profile_refresh(self.root, now=1100, boot=BOOT)
        self.assertEqual((value['result'], value['digest']), ('accepted', 'a' * 12))
        for field, bad in (('result', 'imported'), ('policy', 'loose'),
                           ('reason', 'https://secret.invalid'), ('digest', 'not-a-digest'),
                           ('boot_id', 'other-boot')):
            self.write_refresh(**{field: bad})
            self.assertIsNone(state.profile_refresh(self.root, now=1100, boot=BOOT), field)

    def test_history_is_sanitized_and_capped(self):
        self.write_refresh(history=[{'at': 1000, 'boot_id': BOOT, 'policy': 'auto',
                                     'result': 'accepted', 'reason': 'unknown',
                                     'digest': 'c' * 64, 'snapshot_at': 900}] * 30)
        value = state.profile_refresh(self.root, now=1100, boot=BOOT, history=True)
        self.assertEqual(len(value['history']), 20)
        self.assertNotIn('https://', json.dumps(value))

    def test_automatic_summary_only_publishes_counts_categories_and_time(self):
        automatic = dict(at=1000, nodes=45, categories={'node_identity': 45},
                         url='https://private.invalid/token', names=['private-node'])
        self.write_refresh(last_auto_approval=automatic)
        value = state.profile_refresh(self.root, now=1100, boot=BOOT)
        self.assertEqual(value['last_auto_approval'], dict(at=1000, nodes=45, categories={'node_identity': 45}))
        self.assertNotIn('private', json.dumps(value))
        for invalid in (dict(automatic, categories={'certificate': 1}),
                        dict(automatic, nodes=46), dict(automatic, at=1200)):
            self.write_refresh(last_auto_approval=invalid)
            self.assertNotIn('last_auto_approval', state.profile_refresh(self.root, now=1100, boot=BOOT))

    def test_history_entries_without_policy_inherit_the_record_policy(self):
        entry = {'at': 1000, 'boot_id': BOOT, 'result': 'accepted',
                 'reason': 'unknown', 'digest': 'c' * 64, 'snapshot_at': 900}
        self.write_refresh(history=[entry, entry])
        value = state.profile_refresh(self.root, now=1100, boot=BOOT, history=True)
        self.assertEqual(len(value['history']), 2)
        self.assertEqual(value['history'][0]['result'], 'accepted')

    def test_auto_update_states(self):
        now = 5000
        self.assertEqual(state.auto_update(self.profiles, now=now, running=True)['state'], 'ok')
        overdue = state.auto_update(self.profiles, now=1000 + 86400 + 601, running=True)
        self.assertEqual(overdue['state'], 'overdue')
        closed = state.auto_update(self.profiles, now=now, running=False)
        self.assertEqual(closed['state'], 'profile-closed')
        self.profiles.write_text(
            'current: a\nitems:\n- {uid: a, type: remote, updated: 1000, '
            'option: {update_interval: 1440, allow_auto_update: false}}\n')
        self.assertEqual(state.auto_update(self.profiles, now=now, running=True)['state'],
                         'timer-off')
        self.profiles.write_text(
            'current: a\nitems:\n- {uid: a, type: remote, updated: 1000, option: {update_interval: 0}}\n')
        self.assertEqual(state.auto_update(self.profiles, now=now, running=True)['state'],
                         'timer-off')
        self.assertEqual(state.auto_update(self.profiles, now=now, running=True).get('reason'),
                         'no interval')

    def test_subscription_health_ignores_non_current_items(self):
        refresh = {'result': 'accepted', 'last_accepted_at': 1000}
        value = state.subscription_health(self.profiles, refresh, now=1000 + 4 * 86400)
        self.assertTrue(value['stale'], 'non-current item must not mask the current one')
        self.assertEqual(value['last_update'], 1000)
        value = state.subscription_health(self.profiles, refresh, now=1000 + 86400)
        self.assertFalse(value['stale'])
        failed = state.subscription_health(
            self.profiles, {'result': 'fallback', 'last_accepted_at': 1000}, now=1100)
        self.assertFalse(failed['stale'])
        self.assertTrue(failed['update_failed'])

    def test_download_outcome_is_sanitized_boot_bound_and_separate_from_acceptance(self):
        path = self.root / 'proxy-mode/source-fetch.json'
        record = dict(at=1000, boot_id=BOOT, result='failed', phase='fetch', reason='http rejected',
                      http_status=503, url='https://private.invalid/token')
        path.write_text(json.dumps(record))
        value = state.source_fetch(self.root, now=1100)
        self.assertEqual(value, dict(at=1000, result='failed', phase='fetch', reason='http rejected', http_status=503))
        self.assertIsNone(state.source_fetch(self.root, boot='other', now=1100))
        path.write_text(json.dumps(dict(record, reason=record['url'], http_status=True)))
        self.assertNotIn('reason', state.source_fetch(self.root, now=1100))
        self.assertNotIn('http_status', state.source_fetch(self.root, now=1100))
        refresh = dict(result='restored', last_accepted_at=900, at=950)
        health = state.subscription_health('/missing/profiles', refresh, now=1100, fetch=value)
        self.assertFalse(health['stale'])
        self.assertTrue(health['update_failed'])
        refresh.update(result='accepted', at=1050)
        self.assertFalse(state.subscription_health('/missing/profiles', refresh, now=1100, fetch=value)['update_failed'])

    def test_controlled_schedule_follows_the_live_queue_and_chain(self):
        directory = self.root / 'proxy-mode'
        record = dict(at=1000, boot_id=BOOT, result='deferred', reason='waiting for stable proxy')
        (directory / 'source-fetch.json').write_text(json.dumps(record))
        view = dict(mode='proxy', source_fetch=state.source_fetch(self.root, now=1100))
        def schedule():
            return state.controlled_schedule(view, self.root)
        pending = directory / 'source-refresh-pending'
        stable = directory / 'source-refresh-stable.json'
        ready = directory / 'source-refresh-ready'
        self.assertEqual(schedule(), 'scheduled')
        pending.touch()
        self.assertEqual(schedule(), 'queued')
        stable.touch()
        self.assertEqual(schedule(), 'waiting-stable')
        view['chain'] = {'entry': 'selected'}
        self.assertEqual(schedule(), 'paused-chain')
        view['mode'] = 'blocked'
        self.assertEqual(schedule(), 'paused-chain')
        pending.unlink()
        stable.unlink()
        self.assertEqual(schedule(), 'paused-chain')
        self.assertEqual(view['source_fetch']['reason'], record['reason'])
        del view['chain']
        self.assertEqual(schedule(), 'scheduled')
        pending.touch()
        self.assertEqual(schedule(), 'waiting-protection')
        view['mode'] = 'proxy'
        view['source_fetch']['reason'] = 'waiting for healthy proxy'
        self.assertEqual(schedule(), 'waiting-health')
        ready.touch()
        self.assertEqual(schedule(), 'queued')
        view['mode'] = 'direct'
        self.assertEqual(schedule(), 'queued')

    def test_protection_deferral_is_visible_without_claiming_a_download_failure(self):
        path = self.root / 'proxy-mode/source-fetch.json'
        path.write_text(json.dumps(dict(at=1000, boot_id=BOOT, result='deferred', reason='network protection active')))
        value = state.source_fetch(self.root, now=1100)
        self.assertEqual(value['result'], 'deferred')
        self.assertEqual(value['reason'], 'network protection active')
        result = state.subscription_health('/missing/profiles', dict(result='restored', at=950), now=1100, fetch=value)
        self.assertFalse(result['update_failed'])
        path.write_text(json.dumps(dict(at=1000, boot_id=BOOT, result='retrying', phase='pin-addresses')))
        value = state.source_fetch(self.root, now=1100)
        self.assertEqual(value['result'], 'retrying')
        self.assertFalse(state.subscription_health('/missing/profiles', now=1100, fetch=value)['update_failed'])

    def test_authorization_deferral_is_separate_from_the_next_download(self):
        issues = {'lf-remote': 'members-changed', 'MATCH': 'default-changed'}
        self.write_refresh(result='fallback', reason='operator authorization required',
                           selection_issues=issues)
        record = state.profile_refresh(self.root, now=1100, boot=BOOT)
        self.assertEqual(record['selection_issues'], issues)
        for result, failed in (('downloaded', False), ('failed', True)):
            health = state.subscription_health(self.profiles, record, now=1100, fetch=dict(result=result, at=1090))
            self.assertEqual(health['update_failed'], failed)
            self.assertEqual(health['last_accepted'], 1000)
        self.write_refresh(result='fallback', reason='operator authorization required',
                           selection_issues={'MATCH': 'private-member'})
        self.assertNotIn('selection_issues', state.profile_refresh(self.root, now=1100, boot=BOOT))

    def test_leaf_history_is_bound_to_the_snapshot_and_never_promotes_old_success(self):
        directory = self.root / 'proxy-mode'
        current = dict(boot_id=BOOT, routing_epoch=2, routing_policy_digest='a' * 64, digest='b' * 64, ok=False)
        previous = dict(current, at=time.time() - 5, ok=True, remote_leaf_rotated=True, dns_leaf_rotated=True, dns_survey_ok=2,
                        dns_survey_total=7, dns_survey_tested=4, remote_selection='private')
        history = [previous, dict(previous, routing_epoch=3, dns_survey_ok=3),
                   dict(previous, digest='c' * 64, dns_survey_ok=4), dict(previous, at=time.time() - 700)]
        (directory / 'health-observations.json').write_text(json.dumps(history))
        self.assertEqual(state.recent_leaf_activity(directory, current), {
            'remote_recovered_at': int(previous['at']), 'dns_survey_ok': 2, 'dns_survey_total': 7,
            'dns_survey_tested': 4, 'dns_switched_at': int(previous['at'])})
        self.assertEqual(state.recent_leaf_activity(directory, dict(current, boot_id='other')), {})

    def test_application_status_is_tied_to_the_download(self):
        directory = self.root / 'proxy-mode'
        (directory / 'source-fetch.json').write_text(json.dumps(dict(at=1000, boot_id=BOOT, result='downloaded')))
        status = directory / 'source-apply-status.json'
        for result, at, expected in (('pending', 1000, 'pending'), ('submitted', 1000, None),
                                     ('discarded', 1000, 'discarded'), ('pending', 999, None)):
            status.write_text(json.dumps(dict(at=at, boot_id=BOOT, result=result)))
            self.assertEqual(state.source_fetch(self.root, now=1100).get('application'), expected)
        for boot, at, expected in ((BOOT, 1000, 'names-deferred'), (BOOT, 999, None), ('other', 1000, None)):
            status.write_text(json.dumps(dict(at=at, boot_id=boot, result='submitted', decision='names-deferred')))
            self.assertEqual(state.source_fetch(self.root, now=1100).get('application'), expected)
        status.write_text(json.dumps(dict(at=1000, boot_id=BOOT, result='submitted', decision='exit-deferred')))
        self.assertEqual(state.source_fetch(self.root, now=1100)['application'], 'exit-deferred')
        for at, issues, expected in ((1000, {'MATCH': 'choice-missing'}, {'MATCH': 'choice-missing'}),
                                     (999, {'MATCH': 'choice-missing'}, None),
                                     (1000, {'private': 'choice-missing'}, None)):
            status.write_text(json.dumps(dict(at=at, boot_id=BOOT, result='submitted', decision='exit-deferred',
                                               selection_issues=issues)))
            self.assertEqual(state.source_fetch(self.root, now=1100).get('selection_issues'), expected)

    def test_profile_vs_runtime_digest_reconciliation(self):
        (self.root / 'mihomo.yaml').write_text(
            NORMALIZED.replace('/run/mihomo-core/core/mihomo.sock', '/old.sock'))
        digest = hashlib.sha256(NORMALIZED.encode()).hexdigest()
        (self.root / 'proxy-mode/effective-config.json').write_text(json.dumps(
            dict(boot_id=BOOT, yaml_digest=digest)))
        value = state.profile_vs_runtime(self.profiles, self.root)
        self.assertEqual((value['state'], value['runtime']), ('in sync', digest[:12]))
        (self.root / 'mihomo.yaml').write_text(NORMALIZED + 'log-level: debug\n')
        self.assertEqual(state.profile_vs_runtime(self.profiles, self.root)['state'], 'differs')
        (self.root / 'mihomo.yaml').write_text('mode: rule\n')
        self.assertEqual(state.profile_vs_runtime(self.profiles, self.root)['state'], 'unknown')

    def test_malformed_profiles_are_unknown_without_parser_output(self):
        self.profiles.write_text('url: "https://x.invalid/?token=TESTSECRET\n')
        self.assertEqual(state.auto_update(self.profiles)['state'], 'unknown')
        self.assertIsNone(state.subscription_health(self.profiles)['last_update'])

    def test_closed_gui_still_exposes_overdue_and_bad_dates_are_unknown(self):
        self.assertEqual(state.auto_update(self.profiles, now=1000 + 86400 + 601, running=False)['state'], 'overdue')
        self.profiles.write_text('current: a\nitems: [{uid: a, type: remote, updated: .inf, option: {update_interval: 1}}]\n')
        self.assertEqual(state.auto_update(self.profiles, running=True)['state'], 'unknown')

    def test_boot_identity_has_no_proc_fallback_and_rejects_symlinks(self):
        path = self.root / 'proxy-mode/boot-id'
        self.assertEqual(state.boot_identity(self.root), BOOT)
        path.unlink()
        self.assertEqual(state.boot_identity(self.root), '')
        path.symlink_to('/proc/sys/kernel/random/boot_id')
        self.assertEqual(state.boot_identity(self.root), '')

    def test_runtime_digest_requires_matching_boot_and_preserves_crlf(self):
        text = NORMALIZED.replace('\n', '\r\n')
        (self.root / 'mihomo.yaml').write_bytes(text.encode())
        digest = hashlib.sha256(text.replace('mihomo.sock\r\n', 'mihomo.sock\n').encode()).hexdigest()
        record = dict(boot_id=BOOT, yaml_digest=digest)
        path = self.root / 'proxy-mode/effective-config.json'
        path.write_text(json.dumps(record))
        self.assertEqual(state.profile_vs_runtime(self.profiles, self.root)['state'], 'in sync')
        path.write_text(json.dumps(dict(record, boot_id='previous-boot')))
        self.assertEqual(state.profile_vs_runtime(self.profiles, self.root)['state'], 'unknown')


if __name__ == '__main__':
    unittest.main()
