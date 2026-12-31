"""Authorization/permission regressions using real files, without root or VM."""

import errno
import hashlib
import importlib.util
import fcntl
import json
import os
from pathlib import Path
import stat
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import Mock, patch

source = Path(sys.argv.pop(1)) if len(sys.argv) > 1 else (
    Path(__file__).resolve().parents[3] / 'system/programs/mihomo/service/mihomo-stage.py')
health_source = Path(sys.argv.pop(1)) if len(sys.argv) > 1 else Path(__file__).resolve().parents[3] / 'system/config/network/proxy/health.py'
preflight_source = Path(sys.argv.pop(1)) if len(sys.argv) > 1 else source.with_name('preflight.py')
spec = importlib.util.spec_from_file_location('stage', source)
stage = importlib.util.module_from_spec(spec)
spec.loader.exec_module(stage)
spec = importlib.util.spec_from_file_location('health_probe', health_source)
health_probe = importlib.util.module_from_spec(spec)
spec.loader.exec_module(health_probe)
spec = importlib.util.spec_from_file_location('preflight', preflight_source)
preflight = importlib.util.module_from_spec(spec)
spec.loader.exec_module(preflight)


class ControlledPreflightTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name) / 'source'
        self.settings = {'source_root': str(self.root), 'snapshot_tool': str(source)}

    def test_non_root_receives_sudo_instruction_before_accessing_private_state(self):
        with patch.object(preflight.os, 'geteuid', return_value=1000):
            result = preflight.inspect({'source_root': str(self.root)})
        self.assertFalse(result['ready'])
        self.assertEqual(result['phase'], 'prepare-source-access')
        self.assertIn('sudo proxy-control preflight', result['next_action'])
        self.assertNotIn('Controlled source has not been registered', result['issues'])

    def test_root_can_distinguish_missing_directory_permissions_and_registration(self):
        with patch.object(preflight.os, 'geteuid', return_value=0):
            missing = preflight.inspect(self.settings)
            self.root.mkdir(mode=0o700)
            with patch.object(Path, 'open', side_effect=PermissionError(errno.EACCES, 'denied')):
                unreadable = preflight.inspect(self.settings)
            unregistered = preflight.inspect(self.settings)
        for result in (missing, unreadable, unregistered):
            self.assertFalse(result['ready'])
        self.assertEqual(missing['issues'], ['Controlled source state directory is missing'])
        self.assertEqual(unreadable['issues'], ['Controlled source state is not readable'])
        self.assertEqual(unregistered['issues'], ['Controlled source has not been registered'])

    def test_registered_source_uses_existing_root_checks(self):
        self.root.mkdir(mode=0o700)
        source_dir = self.root / 'sources/one'
        source_dir.mkdir(mode=0o700, parents=True)
        (source_dir / 'registry.json').write_text('{"id":"one"}')
        (self.root / 'selected').symlink_to('sources/one')
        expected = {'ready': True, 'phase': 'prepared'}
        # Only substitute the root ownership of the fixture directory and file.
        stat = os.stat
        fstat = os.fstat
        def owned(info):
            return os.stat_result((*info[:4], 0, *info[5:]))
        with patch.object(preflight.os, 'geteuid', return_value=0), \
                patch.object(Path, 'stat', lambda path, **kwargs: owned(stat(path, **kwargs))), \
                patch.object(os, 'fstat', lambda fd: owned(fstat(fd))), \
                patch.object(preflight, 'inspect_unlocked', return_value=expected) as inspect:
            self.assertEqual(preflight.inspect(self.settings), expected)
        inspect.assert_called_once_with(self.settings)

    def test_revocation_can_leave_unselected_registrations(self):
        remaining = self.root / 'sources' / 'other'
        remaining.mkdir(parents=True)
        (remaining / 'registry.json').write_text('{"id":"other"}')
        with patch.object(preflight.os, 'geteuid', return_value=0):
            self.assertEqual(preflight.inspect(self.settings)['issues'], ['No registered source is selected'])
            (self.root / 'selected').symlink_to('sources/gone')
            self.assertEqual(preflight.inspect(self.settings)['issues'], ['Controlled source selection is invalid'])


class SnapshotTests(unittest.TestCase):
    def test_snapshot_publication_holds_policy_lock_through_both_authority_writes(self):
        write_authority = stage.atomic_authority

        def observe(path, digest):
            if path.parent == self.state:
                with (self.state / 'lock').open('a') as observer:
                    with self.assertRaises(BlockingIOError):
                        fcntl.flock(observer, fcntl.LOCK_SH | fcntl.LOCK_NB)
            write_authority(path, digest)

        with patch.object(stage, 'atomic_authority', side_effect=observe) as publish:
            self.authorize()
        self.assertEqual([call.args[0].name for call in publish.call_args_list],
                         ['authorized-config', 'config-digest'])
        with (self.state / 'lock').open('a') as observer:
            fcntl.flock(observer, fcntl.LOCK_SH | fcntl.LOCK_NB)

    def test_busy_source_fetch_does_not_block_the_verifier_or_operator(self):
        with (self.root / 'source.lock').open('a') as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            with stage.source_lock({'source_root': str(self.root)}, blocking=False) as acquired:
                self.assertFalse(acquired)
            stage.verify_refresh(dict(self.settings, source_root=str(self.root)),
                                 restart=lambda: self.fail('busy fetch must defer verification'))
            with (self.state / 'operator.lock').open('a') as operator:
                fcntl.flock(operator, fcntl.LOCK_EX | fcntl.LOCK_NB)
        with stage.source_lock({'source_root': str(self.root)}, blocking=False) as acquired:
            self.assertTrue(acquired)

    def setUp(self):
        read = Path.read_text
        def boot_identity(path, *args, **kwargs):
            if str(path) in ('/proc/sys/kernel/random/boot_id', '/run/proxy-mode/boot-id'):
                return 'fixture-boot'
            return read(path, *args, **kwargs)
        self.boot_patch = patch.object(Path, 'read_text', boot_identity)
        self.boot_patch.start()
        self.addCleanup(self.boot_patch.stop)
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.gui, self.runtime, self.state, self.data = [self.root / n for n in ('gui', 'run', 'state', 'data')]
        for path in (self.gui, self.runtime, self.state, self.data):
            path.mkdir()
        (self.state / 'boot-id').write_text('00000000-1111-2222-3333-444444444444\n')
        self.settings = dict(gui_data=str(self.gui), runtime=str(self.runtime), state=str(self.state),
                             data=str(self.data), desktop_uid=os.getuid(), core_gid=os.getgid())
        (self.state / 'intent').write_text('proxy\n')
        self.config = self.gui / 'mihomo.yaml'
        self.config.write_text('external-controller-unix: /old.sock\nmode: rule\nrules: [MATCH,Proxy]\n')
        (self.gui / 'geosite.dat').write_bytes(b'authorized fixture database')
        (self.data / 'cache.db').touch()
        self.validated = []

    def validate(self, directory):
        self.validated.append(directory)
        self.assertTrue((directory / 'mihomo.yaml').is_file())

    def authorize(self, validate=None):
        for name in ('authorized-config', 'config-digest'):
            (self.state / name).unlink(missing_ok=True)
        (self.state / 'authorize-window').touch()
        stage.stage(self.settings, str(self.config), validate or self.validate)

    def restart(self):
        stage.stage(self.settings, str(self.config), self.validate)

    def verify(self):
        return stage.verify(self.runtime / 'effective', self.state / 'config-digest', self.state / 'authorized-config')

    def test_system_controls_reuse_only_the_accepted_snapshot(self):
        yq = os.environ.get('LF_TEST_YQ')
        if not yq:
            self.skipTest('yq is not supplied by the test harness')
        self.settings['yq'] = yq
        accepted = self.runtime / 'effective'
        accepted.mkdir()
        (accepted / 'mihomo.yaml').write_text(
            'external-controller-unix: /old.sock\nmode: rule\ntun:\n  enable: false\n'
            'rules: [MATCH,Proxy]\n')
        control_only = (
            'external-controller-unix: /old.sock\nmode: global\ntun:\n  enable: true\n'
            'rules: [MATCH,Proxy]\n').encode()
        self.assertEqual(stage.system_control_input(self.settings, control_only, accepted),
                         (accepted / 'mihomo.yaml').read_bytes())
        changed_rule = (
            'external-controller-unix: /old.sock\nmode: global\ntun:\n  enable: true\n'
            'rules: [MATCH,DIRECT]\n').encode()
        self.assertEqual(stage.system_control_input(self.settings, changed_rule, accepted),
                         changed_rule)
        non_mapping = b'[\nexternal-controller-unix: /old.sock\n]\n'
        self.assertEqual(stage.system_control_input(self.settings, non_mapping, accepted), non_mapping)

    def test_provider_cache_is_separate_from_snapshot_authority(self):
        self.authorize()
        effective=self.runtime/'effective'
        self.assertEqual((effective/'proxies').readlink(),self.data/'proxies')
        (self.data/'proxies').mkdir()
        (self.data/'proxies/provider').write_bytes(b'first contents')
        digest=self.verify()
        (self.data/'proxies/provider').write_bytes(b'updated contents')
        self.assertEqual(self.verify(),digest)
        (effective/'proxies').unlink()
        self.restart()
        self.assertEqual((effective/'proxies').readlink(),self.data/'proxies')
        (effective/'proxies').unlink()
        (effective/'proxies').symlink_to('/tmp/wrong-cache')
        with self.assertRaises(ValueError):
            self.restart()


    def test_import_binds_config_and_databases_and_restarts_use_snapshot(self):
        self.authorize()
        digest = self.verify()
        (self.gui / 'geosite.dat').write_bytes(b'unapproved replacement')
        self.restart()
        self.assertEqual(self.verify(), digest)
        self.assertEqual((self.runtime / 'effective/GeoSite.dat').read_bytes(), b'authorized fixture database')
        self.authorize()
        self.assertNotEqual(self.verify(), digest)
        self.assertEqual((self.runtime / 'effective/GeoSite.dat').read_bytes(), b'unapproved replacement')

    def test_changed_config_requires_another_operator_authorization(self):
        self.authorize()
        old = self.verify()
        self.config.write_text(self.config.read_text() + 'log-level: debug\n')
        with self.assertRaisesRegex(ValueError, 'configuration changed'):
            self.restart()
        self.assertEqual(stage.read_record(self.state / 'profile-refresh.json')['reason'],
                         'operator authorization required')
        self.assertEqual(self.verify(), old)
        self.authorize()
        self.assertNotEqual(self.verify(), old)

    def test_window_is_single_use_and_failed_validation_does_not_authorize(self):
        def reject(directory):
            raise ValueError('invalid database')
        with self.assertRaisesRegex(ValueError, 'invalid database'):
            self.authorize(reject)
        self.assertFalse((self.state / 'authorize-window').exists())
        self.assertFalse((self.state / 'authorized-config').exists())
        self.assertEqual(list((self.runtime / 'snapshots').iterdir()), [])
        with self.assertRaises((ValueError, OSError)):
            self.restart()

    def test_expired_and_future_windows_are_not_authorization(self):
        for age in (301, -60):
            window = self.state / 'authorize-window'
            window.touch()
            os.utime(window, (time.time() - age, time.time() - age))
            with self.assertRaises((ValueError, OSError)):
                self.restart()
            self.assertFalse(window.exists())

    def test_intent_is_checked_again_after_validation(self):
        def revoke(directory):
            (self.state / 'intent').write_text('direct')
        with self.assertRaisesRegex(ValueError, 'revoked'):
            self.authorize(revoke)
        self.assertFalse((self.state / 'authorized-config').exists())

    def test_private_modes_and_cache_is_the_only_writable_input(self):
        self.authorize()
        effective = self.runtime / 'effective'
        for path in (effective, self.runtime / 'snapshots'):
            self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o750)
        for path in (effective / 'mihomo.yaml', effective / 'GeoSite.dat'):
            self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o640)
        self.assertEqual(stat.S_IMODE((self.state / 'authorized-config').stat().st_mode), 0o600)
        digest = self.verify()
        (effective / 'cache.db').write_bytes(b'new runtime cache')
        self.assertEqual(self.verify(), digest)
        (effective / 'GeoSite.dat').write_bytes(b'changed snapshot')
        with self.assertRaisesRegex(ValueError, 'digest mismatch'):
            self.verify()
        with self.assertRaisesRegex(ValueError, 'digest mismatch'):
            self.restart()

    def test_absent_database_is_bound_and_missing_database_is_detected(self):
        (self.gui / 'geosite.dat').unlink()
        self.authorize()
        old = self.verify()
        (self.gui / 'geosite.dat').write_bytes(b'new database')
        self.restart()
        self.assertEqual(self.verify(), old)
        self.authorize()
        (self.runtime / 'effective/GeoSite.dat').unlink()
        with self.assertRaises(ValueError):
            self.verify()

    def test_symlink_and_nonregular_sources_are_rejected_without_hanging(self):
        for kind in ('symlink', 'fifo'):
            self.config.unlink()
            if kind == 'symlink':
                self.config.symlink_to('/etc/passwd')
            else:
                os.mkfifo(self.config)
            with self.assertRaises((ValueError, OSError)):
                self.authorize()

    def test_controller_field_is_required_and_cannot_be_duplicated(self):
        for text in ('mode: rule\n', 'external-controller-unix: /a\nexternal-controller-unix: /b\n'):
            self.config.write_text(text)
            with self.assertRaisesRegex(ValueError, 'one external-controller'):
                self.authorize()

    def test_outside_path_and_ambiguous_databases_are_rejected(self):
        with self.assertRaises(ValueError):
            stage.config_input(self.settings, str(self.root / 'config.yaml'))
        (self.gui / 'GeoSite.dat').write_bytes(b'ambiguous')
        with self.assertRaisesRegex(ValueError, 'ambiguous database'):
            self.authorize()

    def test_fast_snapshot_check_detects_changes_and_periodically_rehashes(self):
        self.authorize()
        effective = self.runtime / 'effective'
        auth, digest = self.state / 'authorized-config', self.state / 'config-digest'
        stage.verify(effective, digest, auth, fast=True)
        record = self.state / 'snapshot-verification.json'
        before = record.read_text()
        stage.verify(effective, digest, auth, fast=True, cached_only=True)
        stage.verify(effective, digest, auth, fast=True)
        self.assertEqual(record.read_text(), before)
        original = (effective / 'GeoSite.dat').read_bytes()
        (effective / 'GeoSite.dat').write_bytes(b'x' * len(original))
        with self.assertRaises(stage.FullVerificationRequired):
            stage.verify(effective, digest, auth, fast=True, cached_only=True)
        with self.assertRaises(ValueError): stage.verify(effective, digest, auth, fast=True)

    def test_hidden_boot_identity_requires_full_verification(self):
        self.authorize()
        effective = self.runtime / 'effective'
        auth, digest = self.state / 'authorized-config', self.state / 'config-digest'
        stage.verify(effective, digest, auth)
        record = self.state / 'snapshot-verification.json'
        import json
        before = json.loads(record.read_text())['full_verifications']
        read = Path.read_text
        def restricted(path, *args, **kwargs):
            if str(path) == '/proc/sys/kernel/random/boot_id':
                raise FileNotFoundError()
            return read(path, *args, **kwargs)
        with patch.object(stage, 'boot_id', side_effect=FileNotFoundError('identity unavailable')):
            stage.verify(effective, digest, auth, fast=True)
            stage.verify(effective, digest, auth, fast=True)
        self.assertEqual(json.loads(record.read_text())['full_verifications'], before + 2)

    def test_health_reuses_protected_metadata_without_spawning_a_verifier(self):
        self.authorize()
        effective = self.runtime / 'effective'
        auth, digest = self.state / 'authorized-config', self.state / 'config-digest'
        stage.verify(effective, digest, auth)
        spec = importlib.util.spec_from_file_location('health_probe', health_source)
        health = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(health)
        settings = dict(expected={}, effective_directory=str(effective), snapshot_required=True,
                        digest_file=str(digest), authorization_file=str(auth), snapshot_tool=str(source))
        with patch.object(health.subprocess, 'run', side_effect=AssertionError('unnecessary verifier process')):
            health.check_config({'mode':'rule'}, settings)
        effective.chmod(0o777)
        with self.assertRaises(ValueError):
            stage.verify(effective, digest, auth, fast=True)

    def record(self, name='profile-refresh.json'):
        return json.loads((self.state / name).read_text())

    def settle(self, ok=True, reason='node', restart=None):
        path = self.state / 'profile-refresh-verifying.json'
        pending = self.record(path.name)
        pending['monotonic_seconds'] -= 61
        path.write_text(json.dumps(pending))
        (self.state / 'state.json').write_text(json.dumps(dict(mode='proxy' if ok else 'blocked', reason=reason)))
        (self.state / 'health.json').write_text(json.dumps(dict(
            ok=ok, reason=reason, at=time.time(), boot_id='00000000-1111-2222-3333-444444444444', digest=self.verify())))
        restarts = []
        stage.verify_refresh(self.settings, restart=restart or (lambda: restarts.append(self.verify())))
        return restarts

    def auto_baseline(self):
        self.settings['refresh_policy'] = 'auto'
        self.authorize()
        self.settle()
        return self.verify()

    def test_auto_accepts_and_settles_without_a_window_retaining_one_previous(self):
        old = self.auto_baseline()
        for index in range(3):
            self.config.write_text(self.config.read_text() + f'# refresh {index}\n')
            self.restart()
            pending = self.record()
            self.assertEqual(pending['result'], 'verifying')
            self.assertEqual(pending['previous_digest'], old)
            self.assertEqual(len(list((self.runtime / 'snapshots').iterdir())), 2)
            self.assertEqual(self.settle(), [])
            self.assertEqual(self.record()['result'], 'accepted')
            self.assertEqual(self.record()['snapshot_at'], pending['snapshot_at'])
            self.assertFalse((self.state / 'profile-refresh-pin.json').exists())
            old = self.verify()
        for name in ('profile-refresh.json',):
            self.assertEqual(stat.S_IMODE((self.state / name).stat().st_mode), 0o644)

    def test_auto_bad_configuration_falls_back_and_pins_without_revalidation(self):
        old = self.auto_baseline()
        self.config.write_text(self.config.read_text() + '# bad configuration\n')
        calls = []
        def reject(directory):
            calls.append(directory)
            raise ValueError('https://secret.invalid/?token=private')
        stage.stage(self.settings, str(self.config), reject)
        record = self.record()
        self.assertEqual(record['result'], 'fallback')
        self.assertEqual(record['reason'], 'configuration invalid')
        self.assertEqual(self.verify(), old)
        stage.stage(self.settings, str(self.config), reject)
        self.assertEqual(len(calls), 1)
        self.assertEqual(self.record(), record)
        self.assertEqual(stat.S_IMODE((self.state / 'profile-refresh-pin.json').stat().st_mode), 0o644)
        self.assertNotIn('secret', json.dumps(record))
        pin = self.record('profile-refresh-pin.json')
        pin['at'] -= stage.PIN_TTL + 1
        (self.state / 'profile-refresh-pin.json').write_text(json.dumps(pin))
        stage.stage(self.settings, str(self.config), reject)
        self.assertEqual(len(calls), 2)
        self.config.write_text(self.config.read_text() + '# repaired\n')
        self.restart()
        self.assertNotEqual(self.verify(), old)

    def test_auto_input_errors_timeout_and_mutating_validator_are_sanitized(self):
        old = self.auto_baseline()
        for kind, expected in [('timeout', 'validation timeout'), ('mutate', 'snapshot mismatch'),
                               ('unreadable', 'input unreadable'), ('malformed', 'configuration invalid')]:
            stage.clear_refresh(self.state)
            self.config.write_text('external-controller-unix: /old.sock\n# ' + kind + '\n')
            def reject(directory):
                if kind == 'timeout':
                    raise subprocess.TimeoutExpired('secret command', 60)
                (directory / 'mihomo.yaml').write_text('mutated')
            if kind == 'unreadable':
                self.config.unlink()
            if kind == 'malformed':
                self.config.write_bytes(b'\xff')
            stage.stage(self.settings, str(self.config), reject)
            self.assertEqual(self.verify(), old)
            self.assertEqual(self.record()['reason'], expected)
            self.assertEqual(self.record()['result'], 'fallback')
            self.assertFalse(any(p.name.startswith('.candidate-') for p in (self.runtime / 'snapshots').iterdir()))

    def test_auto_first_import_failure_is_refused_and_tampered_history_never_falls_back(self):
        self.settings['refresh_policy'] = 'auto'
        def reject(directory):
            raise ValueError('invalid')
        with self.assertRaises(ValueError):
            stage.stage(self.settings, str(self.config), reject)
        self.assertEqual(self.record()['result'], 'refused')
        self.auto_baseline()
        (self.runtime / 'effective/mihomo.yaml').write_text('tampered')
        self.config.write_text(self.config.read_text() + '# changed\n')
        with self.assertRaisesRegex(ValueError, 'digest mismatch'):
            self.restart()

    def test_health_rollback_restores_authority_and_pin_survives_gui_restart(self):
        old = self.auto_baseline()
        self.config.write_text(self.config.read_text() + '# dead nodes\n')
        self.restart()
        rejected = self.verify()
        self.assertNotEqual(old, rejected)
        self.assertEqual(self.settle(ok=False), [old])
        record = self.record()
        self.assertEqual((record['result'], record['reason']), ('rolled_back', 'node'))
        self.assertEqual(self.record('profile-refresh-pin.json')['digest'], rejected)
        self.validated.clear()
        self.restart()
        self.assertEqual(self.verify(), old)
        self.assertEqual(self.validated, [])
        self.assertEqual(self.record(), record)
        (self.state / 'authorize-window').touch()
        self.restart()
        self.assertEqual(self.verify(), rejected)
        self.assertFalse((self.state / 'profile-refresh-pin.json').exists())

    def test_verifier_waits_and_cannot_settle_on_stale_or_foreign_health(self):
        self.auto_baseline()
        self.config.write_text(self.config.read_text() + '# new\n')
        self.restart()
        stage.verify_refresh(self.settings, restart=lambda: self.fail('too early'))
        self.assertEqual(self.record()['result'], 'verifying')
        self.settle(ok=False, reason='no-tun')
        self.assertEqual(self.record()['reason'], 'tun')

    def test_early_rollback_requires_repeated_fresh_full_health_for_this_candidate(self):
        old = self.auto_baseline()
        self.config.write_text(self.config.read_text() + '# failed candidate\n')
        self.restart()
        pending_path = self.state / 'profile-refresh-verifying.json'
        pending = self.record(pending_path.name)
        pending['monotonic_seconds'] -= 21
        pending_path.write_text(json.dumps(pending))
        (self.state / 'state.json').write_text(json.dumps(dict(mode='blocked', reason='obs', policy_version=7)))
        health = dict(ok=False, reason='obs', at=time.time(), boot_id=pending['boot_id'],
            digest=pending['digest'], policy_version=7, failure_streak=2,
            scope={'requests': ['mixed-tcp', 'fake-ip-tcp']})
        self.settings['require_tun'] = True
        for wrong in (dict(ok=True), dict(reason='observer-unavailable'), dict(boot_id='other'), dict(digest=old), dict(failure_streak=1),
                      dict(policy_version=6), dict(at=time.time() - 30), dict(scope={'requests': []})):
            (self.state / 'health.json').write_text(json.dumps(dict(health, **wrong)))
            stage.verify_refresh(self.settings, restart=lambda: self.fail('insufficient proof'))
            self.assertEqual(self.record()['result'], 'verifying')
        (self.state / 'health.json').write_text(json.dumps(health))
        restarted = []
        def restart():
            for name in ('operator.lock', 'authorization.lock'):
                with (self.state / name).open('a') as lock:
                    fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            restarted.append(self.verify())
        stage.verify_refresh(self.settings, restart=restart)
        self.assertEqual(restarted, [old])
        self.assertEqual((self.record()['result'], self.record()['reason']), ('rolled_back', 'obs'))
        self.assertTrue(self.record('profile-refresh-pin.json')['health'])

    def test_serving_candidate_waits_through_a_soft_miss_but_cannot_settle_on_it(self):
        old = self.auto_baseline()
        self.config.write_text(self.config.read_text() + '# candidate\n')
        self.restart()
        path = self.state / 'profile-refresh-verifying.json'
        pending = self.record(path.name)
        pending['monotonic_seconds'] -= 61
        path.write_text(json.dumps(pending))
        (self.state / 'state.json').write_text(json.dumps(dict(mode='proxy', policy_version=7)))
        for reason, streak in [('node', 1), ('dns', 1), ('rules-degraded', 3)]:
            (self.state / 'health.json').write_text(json.dumps(dict(
                ok=False, reason=reason, at=time.time(), boot_id=pending['boot_id'], digest=pending['digest'],
                failure_streak=streak, policy_version=7, scope={'requests': ['mixed-tcp', 'fake-ip-tcp']})))
            stage.verify_refresh(self.settings, restart=lambda: self.fail('premature rollback'))
            self.assertEqual(self.record()['result'], 'verifying')
            self.assertFalse((self.state / 'profile-refresh-pin.json').exists())
        pending['monotonic_seconds'] -= 30
        path.write_text(json.dumps(pending))
        restarted = []
        stage.verify_refresh(self.settings, restart=lambda: restarted.append(self.verify()))
        self.assertEqual(restarted, [old])
        self.assertEqual(self.record()['result'], 'rolled_back')

    def test_profile_stays_pending_until_local_observation_recovers(self):
        self.auto_baseline()
        self.config.write_text(self.config.read_text() + '# candidate\n')
        self.restart()
        self.assertEqual(self.settle(ok=False, reason='observer-unavailable'), [])
        self.assertEqual(self.record()['result'], 'verifying')
        self.assertEqual(self.settle(ok=True, reason='observer-unavailable'), [])
        self.assertEqual(self.record()['result'], 'verifying')
        self.settle(ok=True, reason='')
        self.assertEqual(self.record()['result'], 'accepted')

    def test_startup_import_keeps_full_window_despite_repeated_cold_health_failures(self):
        self.auto_baseline()
        self.config.write_text(self.config.read_text() + '# startup candidate\n')
        window = self.state / 'authorize-window'
        window.touch()
        stamp = time.time() - 1
        os.utime(window, (stamp, stamp))
        self.restart()
        path = self.state / 'profile-refresh-verifying.json'
        pending = self.record(path.name)
        self.assertTrue(pending['startup'])
        pending['monotonic_seconds'] -= 25
        path.write_text(json.dumps(pending))
        (self.state / 'state.json').write_text(json.dumps(dict(mode='blocked', reason='obs', policy_version=7)))
        (self.state / 'health.json').write_text(json.dumps(dict(ok=False, reason='obs', at=time.time(),
            boot_id=pending['boot_id'], digest=pending['digest'], policy_version=7, failure_streak=4,
            scope={'requests': ['mixed-tcp', 'fake-ip-tcp']})))
        self.settings['require_tun'] = True
        stage.verify_refresh(self.settings, restart=lambda: self.fail('cold startup rolled back early'))
        self.assertEqual(self.record()['result'], 'verifying')
        self.settle(ok=True)
        self.assertEqual(self.record()['result'], 'accepted')

    def test_consecutive_refreshes_during_probation_keep_last_settled_snapshot(self):
        old = self.auto_baseline()
        for suffix in ('first', 'second'):
            self.config.write_text(self.config.read_text() + '# ' + suffix + '\n')
            self.restart()
        self.assertEqual(self.record()['previous_digest'], old)
        self.assertEqual(self.settle(ok=False, reason='dns'), [old])
        self.assertEqual(self.record()['reason'], 'dns')

    def test_first_import_chain_never_borrows_an_unsettled_rollback_target(self):
        self.settings['refresh_policy'] = 'auto'
        self.authorize()
        self.config.write_text(self.config.read_text() + '# another candidate\n')
        self.restart()
        self.assertFalse(self.record()['previous_digest'])
        self.assertEqual(self.settle(ok=False), [])
        self.assertEqual(self.record()['result'], 'refused')

        self.assertFalse((self.runtime / 'effective').exists())
        self.assertFalse((self.state / 'authorized-config').exists())

    def test_first_import_controller_outage_can_recover(self):
        self.settings['refresh_policy'] = 'auto'
        self.authorize()
        self.settle(ok=False, reason='controller-unavailable')
        self.assertEqual(self.record()['result'], 'verifying')
        self.settle(ok=True)
        self.assertEqual(self.record()['result'], 'accepted')

    def test_audit_baseline_remains_settled_during_consecutive_imports(self):
        original = self.auto_baseline()
        for name in ('first', 'second'):
            self.config.write_text(self.config.read_text() + '# ' + name + '\n')
            with patch.object(stage, 'run_audit', return_value=None) as worker:
                self.restart()
            self.assertEqual(worker.call_args.args[2], self.runtime / 'snapshots' / original)

    def test_corrupt_settled_authority_never_relearns_from_current_candidate(self):
        self.auto_baseline()
        record = self.state / 'profile-refresh-settled.json'
        record.write_text('{broken')
        with self.assertRaisesRegex(ValueError, 'invalid settled authority'):
            self.restart()

    def test_interrupted_authority_replacements_are_replayed_before_start(self):
        self.auto_baseline()
        for filename in ('authorized-config', 'config-digest', 'profile-refresh-verifying.json',
                         'profile-refresh.json', 'effective-config.json'):
            self.config.write_text(self.config.read_text() + '# ' + filename + '\n')
            writer_name = 'atomic_authority' if filename in ('authorized-config', 'config-digest') else 'atomic_record'
            original = getattr(stage, writer_name)
            def interrupt(path, *args, **kwargs):
                original(path, *args, **kwargs)
                if path.name == filename:
                    raise OSError('simulated commit interruption')
            with self.subTest(filename=filename), patch.object(stage, writer_name, interrupt):
                with self.assertRaises(OSError):
                    self.restart()
            self.assertTrue((self.state / 'profile-refresh-commit.json').exists())
            self.restart()
            self.verify()
            self.assertFalse((self.state / 'profile-refresh-commit.json').exists())
            self.assertEqual(self.record()['result'], 'verifying')
            self.settle()

    def test_failed_restart_retains_recovery_work_for_the_next_timer(self):
        old = self.auto_baseline()
        self.config.write_text(self.config.read_text() + '# bad nodes\n')
        self.restart()
        def fail():
            raise OSError('simulated restart failure')
        with self.assertRaises(OSError):
            self.settle(ok=False, restart=fail)
        self.assertEqual(self.verify(), old)
        self.assertTrue((self.state / 'profile-refresh-restart.json').exists())
        called = []
        stage.verify_refresh(self.settings, restart=lambda: called.append(self.verify()))
        self.assertEqual(called, [old])
        self.assertFalse((self.state / 'profile-refresh-restart.json').exists())

    def test_auto_explicit_window_can_fall_back_to_valid_authority(self):
        old = self.auto_baseline()
        (self.state / 'authorize-window').touch()
        self.config.write_text(self.config.read_text() + '# invalid\n')
        def reject(directory):
            raise ValueError('invalid')
        stage.stage(self.settings, str(self.config), reject)
        self.assertEqual(self.verify(), old)
        self.assertEqual(self.record()['result'], 'fallback')

    def test_source_restart_restores_settled_authority_over_an_effective_link(self):
        old = self.auto_baseline()
        baseline = (self.runtime / 'effective').resolve()
        self.config.write_text(self.config.read_text() + '# unobserved candidate\n')
        self.restart()
        self.assertNotEqual(self.verify(), old)
        # Off revokes both authority records and leaves the effective link.
        for name in ('authorized-config', 'config-digest'):
            (self.state / name).unlink()
        self.settings['source_root'] = str(self.root)
        with patch.object(stage, 'source_baseline', return_value=(baseline, old, time.time())) as restore, \
                patch.object(stage, 'restart_eligible', return_value=True):
            stage.restore_persistent(self.settings, self.runtime, self.state, os.getgid(), lambda _: None)
        restore.assert_called_once()
        self.assertEqual(self.verify(), old)
        self.assertEqual((self.runtime / 'effective').resolve(), baseline)

    def test_partial_source_authority_is_not_silently_restored(self):
        self.auto_baseline()
        self.settings['source_root'] = str(self.root)
        for missing in ('authorized-config', 'config-digest'):
            original = (self.state / missing).read_bytes()
            (self.state / missing).unlink()
            with patch.object(stage, 'source_baseline', side_effect=AssertionError('partial authority restored')), \
                    self.assertRaises((ValueError, OSError)):
                stage.stage(self.settings, str(self.config), lambda _: None)
            (self.state / missing).write_bytes(original)
            (self.state / missing).chmod(0o600)


    def enable_audit(self):
        self.audit_settings = self.root / 'audit-settings.json'
        self.audit_settings.write_text('{}')
        self.audit_tool = self.root / 'audit.py'
        self.audit_tool.write_text("""import json, sys
text = open(sys.argv[2]).read()
def result(verdict, field=None, category=None):
    value = {"verdict": verdict, "deny": {}, "warn": {}, "unknown": {}}
    if field:
        value[field][category] = 1
    print(json.dumps(value))
if '# audit fail' in text:
    raise SystemExit(1)
if '# audit deny' in text:
    result('deny', 'deny', 'sensitive_route')
elif '# audit unknown' in text:
    result('unknown', 'unknown', 'route_unknown')
elif '# audit warn' in text:
    result('warn', 'warn', 'rule_volume')
else:
    result('pass')
""")
        self.settings.update(audit_policy='enforce', audit_python=sys.executable,
                             audit_tool=str(self.audit_tool),
                             audit_settings=str(self.audit_settings))
        self.settings.pop('setpriv', None)

    def test_audit_deny_falls_back_and_pins(self):
        old = self.auto_baseline()
        self.enable_audit()
        self.config.write_text(self.config.read_text() + '# audit deny\n')
        self.restart()
        record = self.record()
        self.assertEqual(record['result'], 'fallback')
        self.assertEqual(record['reason'], 'blocked by audit')
        self.assertEqual(record['audit']['verdict'], 'deny')
        self.assertEqual(self.verify(), old)
        self.assertTrue((self.state / 'profile-refresh-pin.json').exists())

    def test_exit_selection_audit_never_publishes_worker_names(self):
        fields = dict(verdict='pass', warn={}, deny={}, unknown={}, changed_nodes=0)
        for issues in ({'private-selector': 'choice-missing'}, {'MATCH': 'private-member'}):
            stage.audit(self.state, 'fallback', 'auto', 'b' * 64, 'a' * 64,
                        'operator authorization required', findings=dict(fields, selection_issues=issues))
            record = self.record()
            self.assertEqual(record['selection_issues'], dict.fromkeys(('lf-remote', 'MATCH'), 'selection-unconfirmed'))
            self.assertNotIn('private-', json.dumps(record))
        stage.audit(self.state, 'fallback', 'auto', 'b' * 64, 'a' * 64,
                    'blocked by audit', findings=dict(fields, selection_issues={'MATCH': 'peer-changed'}))
        self.assertNotIn('selection_issues', self.record())

    def test_audit_indeterminate_blocks_in_enforce(self):
        old = self.auto_baseline()
        self.enable_audit()
        for marker, reason in (('# audit unknown', 'audit indeterminate'),
                               ('# audit fail', 'audit indeterminate')):
            stage.clear_refresh(self.state)
            self.config.write_text(self.config.read_text() + '\n' + marker + '\n')
            self.restart()
            self.assertEqual(self.record()['result'], 'fallback')
            self.assertEqual(self.record()['reason'], reason)
            self.assertEqual(self.verify(), old)

    def test_audit_warn_imports_and_records_findings(self):
        self.auto_baseline()
        self.enable_audit()
        self.config.write_text(self.config.read_text() + '# audit warn\n')
        self.restart()
        self.assertEqual(self.record()['result'], 'verifying')
        self.assertEqual(self.record()['audit']['verdict'], 'warn')
        self.settle()
        self.assertEqual(self.record()['result'], 'accepted')
        self.assertEqual(self.record()['audit']['verdict'], 'warn')

    def test_slow_audit_shares_the_preparation_deadline_and_falls_back(self):
        old = self.auto_baseline()
        self.enable_audit()
        self.audit_tool.write_text('import time; time.sleep(10)\n')
        self.config.write_text(self.config.read_text() + '# slow audit\n')
        self.settings['_prepare_deadline'] = time.monotonic() + .1
        started = time.monotonic()
        self.restart()
        self.assertLess(time.monotonic() - started, 1)
        self.assertEqual((self.record()['result'], self.record()['reason']),
                         ('fallback', 'audit indeterminate'))
        self.assertEqual(self.verify(), old)

    def test_audit_deny_refuses_explicit_authorization(self):
        self.settings['refresh_policy'] = 'strict'
        self.enable_audit()
        self.config.write_text(self.config.read_text() + '# audit deny\n')
        with self.assertRaisesRegex(ValueError, 'blocked by audit'):
            self.authorize()
        self.assertEqual(self.record()['result'], 'refused')
        self.assertEqual(self.record()['reason'], 'blocked by audit')



class HealthLeafTests(unittest.TestCase):
    url = 'https://probe.example/204'
    host = 'probe.example'

    def probe(self, delays=None, **values):
        settings = dict(budget_seconds=30, urls=[self.url], dns_port=5353, dns_leaf_group=True)
        probe = health_probe.Probe(settings | values, clock=lambda: 0)
        probe.selection_requests = []
        probe.selection_binding = Mock(side_effect=lambda group, current: {
            'path': '/proxies/' + group + '/selection', 'token': current})
        def api(path, *_, body=None, **_options):
            if path.endswith('/selection'):
                probe.selection_requests.append((path.split('/')[2], body))
                return {'token': str(len(probe.selection_requests))}
            if path == '/proxies/lf-remote':
                return {'type': 'Selector', 'all': ['a', 'b', 'c', 'd', 'e'], 'now': 'b'}
            if path == '/proxies/lf-dns':
                return {'type': 'Selector', 'all': ['b', 'a', 'c'], 'now': 'b'}
            if isinstance(delays, Exception):
                raise delays
            return delays
        probe.api = Mock(side_effect=api)
        return probe

    @staticmethod
    def trials(probe):
        return [(group, body['name']) for group, body in probe.selection_requests if body['action'] == 'trial']

    def test_candidates_rank_positive_delays_and_keep_unmeasured_authorized_members(self):
        probe = self.probe({'b': 1, 'foreign': 2, 'c': 30, 'd': 0, 'e': 20})
        self.assertEqual(probe.leaf_candidates(self.url), ['e', 'c', 'd', 'a'])
        path, maximum = probe.api.call_args.args
        self.assertIn('/group/lf-remote/delay', path)
        self.assertIn('timeout=1200', path)
        self.assertEqual(maximum, 1.8)

    def test_empty_and_unavailable_group_delay_use_authorized_order_after_current_leaf(self):
        for delays in ({}, [], health_probe.ProbeFailure('obs', 'controller reply unavailable or invalid')):
            with self.subTest(delays=delays):
                probe = self.probe(delays)
                self.assertEqual(probe.leaf_candidates(self.url), ['c', 'd', 'e', 'a'])

    def test_rotation_never_moves_the_selected_application_exit(self):
        probe = self.probe({'e': 20})
        mixed_failure = health_probe.ProbeFailure('obs', 'mixed HTTP request failed')
        probe.target = Mock(side_effect=mixed_failure)
        self.assertFalse(probe.rotate_leaf(None, self.url))
        self.assertEqual(self.trials(probe), [])
        probe.target.assert_not_called()

    def test_fixed_egress_never_tries_a_different_leaf(self):
        probe = self.probe({})
        probe.routing = {'routing_requested': 'proxy-only', 'egress_requested': 'a' * 64}
        self.assertFalse(probe.rotate_leaf(None, self.url))
        probe.api.assert_not_called()

    def test_node_failure_reports_when_all_authorized_leaves_fail_mixed_request(self):
        probe = self.probe({})
        mixed_failure = health_probe.ProbeFailure('obs', 'mixed HTTP request failed')
        probe.attempt_targets = Mock(side_effect=mixed_failure)
        probe.target = Mock(side_effect=mixed_failure)
        probe.dns_answer = Mock(return_value=True)
        probe.application_path = Mock()
        with self.assertRaises(health_probe.ProbeFailure) as failure:
            probe.data_paths(None)
        self.assertEqual(failure.exception.layer, 'node')
        self.assertEqual(health_probe.failure_stage(failure.exception.detail), 'leaf-unavailable')
        self.assertEqual(self.trials(probe), [])
        self.assertEqual(probe.selection_requests, [])
        probe.application_path.assert_called_once_with()

    def test_dns_failure_rotates_only_the_managed_dns_selector_and_retries_the_current_application_leaf(self):
        probe = self.probe({})
        probe.attempt_targets = Mock(side_effect=health_probe.ProbeFailure('obs', 'mixed HTTP request failed'))
        probe.target = Mock()
        probe.dns_answer = Mock(side_effect=[False, True])
        probe.application_path = Mock()
        probe.application_dns = Mock()
        probe.tun_test = Mock()
        probe.data_paths(None)
        self.assertEqual(self.trials(probe), [('lf-dns', 'a')])
        self.assertEqual(probe.selection_requests[-1][1]['action'], 'commit')
        probe.target.assert_called_once_with(self.url, None, maximum=2.5)
        self.assertTrue(probe.diagnostics['dns_leaf_rotated'])
        self.assertTrue(probe.diagnostics['managed_dns_ok'])

    def test_managed_dns_failure_is_distinct_from_node_failure(self):
        probe = self.probe({})
        probe.attempt_targets = Mock(side_effect=health_probe.ProbeFailure('obs', 'mixed HTTP request failed'))
        probe.dns_answer = Mock(return_value=False)
        probe.rotate_leaf = Mock(return_value=False)
        with self.assertRaises(health_probe.ProbeFailure) as failure:
            probe.data_paths(None)
        self.assertEqual(failure.exception.layer, 'dns')
        self.assertEqual(health_probe.failure_stage(failure.exception.detail), 'validator-dns')
        self.assertFalse(probe.diagnostics['managed_dns_ok'])
        probe.rotate_leaf.assert_called_once_with(None, self.url, self.host)

    def test_dns_failure_preserves_remote_leaf_when_restoring_dns_is_enough(self):
        probe = self.probe({'e': 15})
        def selector(group):
            return ('b', ['a', 'c', 'e']) if group == 'lf-dns' else ('e', ['b', 'a', 'c'])
        probe.selector = Mock(side_effect=selector)
        probe.attempt_targets = Mock(side_effect=health_probe.ProbeFailure('obs', 'mixed HTTP request failed'))
        probe.target = Mock()
        probe.dns_answer = Mock(side_effect=[False, False, False, True])
        probe.application_path = Mock()
        probe.application_dns = Mock()
        probe.tun_test = Mock()
        probe.data_paths(None)
        self.assertEqual(self.trials(probe), [('lf-dns', 'a'), ('lf-dns', 'c'), ('lf-dns', 'e')])
        self.assertTrue(probe.diagnostics['managed_dns_ok'])
        probe.target.assert_called_once()
        probe.tun_test.assert_called_once()

    def test_working_dns_leaf_precedes_repeated_application_members(self):
        probe = self.probe(None, session_urls=['https://203.0.113.53/dns-query'])
        banners = [f'bad{index}' for index in range(29)]
        probe.selector = Mock(side_effect=[('good', banners), ('bad0', [*banners[1:], 'good'])])
        probe.dns_answer = Mock(return_value=True)
        probe.sample_sessions = Mock()
        probe.recover_dns(self.host)
        self.assertEqual(probe.leaf_candidates(self.url)[0], 'good')

    def test_explicit_authentication_evidence_does_not_report_validator_dns(self):
        probe = self.probe({}, session_urls=['https://203.0.113.53/dns-query'])
        probe.attempt_targets = Mock(side_effect=health_probe.ProbeFailure('obs', 'mixed HTTP request failed'))
        original_api = probe.api.side_effect
        probe.api.side_effect = lambda path, *args, **kwargs: (
            {'session': 'node-auth'} if '/session?' in path else original_api(path, *args, **kwargs))
        probe.target = Mock()
        probe.dns_answer = Mock(return_value=False)
        with self.assertRaises(health_probe.ProbeFailure) as failure:
            probe.data_paths(None)
        self.assertEqual(health_probe.failure_stage(failure.exception.detail), 'node-auth')
        self.assertEqual(probe.diagnostics['dns_leaf_session'], 'node-auth')
        self.assertEqual(probe.diagnostics['leaf_sessions']['node-auth'], 5)
        samples = [call.args[0] for call in probe.api.call_args_list if '/session?' in call.args[0]]
        self.assertEqual(len(samples), len(set(samples)))

        # An unsampled region may still restore the subscription.
        probe.sessions.clear()
        probe.selector = Mock(return_value=('b', ['a', 'c', 'd', 'e', 'unmeasured']))
        with self.assertRaises(health_probe.ProbeFailure) as failure:
            probe.data_paths(None)
        self.assertEqual(failure.exception.layer, 'dns')

    def test_remote_http_trial_does_not_change_the_selected_exit(self):
        probe = self.probe()
        probe.sessions = {'b': 'session-unavailable', 'c': 'session-unavailable'}
        probe.target = Mock(side_effect=lambda *args, **kwargs:
                            probe.exit_identities.update(mixed=hashlib.sha256(b'c').hexdigest()))
        self.assertFalse(probe.rotate_leaf(None, self.url))
        self.assertEqual(self.trials(probe), [])
        probe.target.assert_not_called()

    def dns_observer(self, runtime, session):
        (runtime / 'boot-id').write_text('boot')
        probe = self.probe(runtime=str(runtime), budget_seconds=18,
                           session_urls=['https://203.0.113.53/dns-query'])
        probe.routing = {'routing_requested': 'rules', 'routing_epoch': 1}
        probe.snapshot = 'a' * 64
        api = probe.api.side_effect
        def reply(path, *args, **kwargs):
            if '/session?' in path:
                return {'session': session(path.split('/')[2])}
            return api(path, *args, **kwargs)
        probe.api.side_effect = reply
        return probe

    def test_background_survey_covers_all_dns_members_without_switching_a_healthy_leaf(self):
        with tempfile.TemporaryDirectory() as directory:
            runtime = Path(directory)
            alternatives = ['n' + str(i) for i in range(8)]
            for _ in range(3):
                probe = self.dns_observer(runtime, lambda name: 'node-auth' if name == 'n3' else 'ok')
                probe.settings['survey_dns'] = True
                probe.observe_dns_leaf('b', alternatives)
                self.assertLessEqual(len(probe.sessions), 4)
                self.assertEqual(self.trials(probe), [])
                os.utime(runtime / 'dns-leaf-observed', (1, 1))
            self.assertEqual(probe.diagnostics['dns_survey_tested'], 9)
            self.assertEqual(probe.diagnostics['dns_survey_ok'], 8)
            path = runtime / 'dns-sessions.json'
            self.assertEqual(path.stat().st_mode & 0o777, 0o600)
            self.assertNotIn('"n3"', path.read_text())
            later = self.dns_observer(runtime, lambda name: 'ok')
            later.settings['survey_dns'] = True
            self.assertEqual(set(later.survey(alternatives)), set(alternatives) - {'n3'})
            with patch.object(health_probe.time, 'clock_gettime',
                              return_value=time.clock_gettime(time.CLOCK_BOOTTIME) + 1801):
                self.assertEqual(later.survey(alternatives), [])
            later.snapshot = 'c' * 64
            self.assertEqual(later.survey(alternatives), [])

    def test_new_refresh_rechecks_current_dns_and_retests_recent_backup_once(self):
        with tempfile.TemporaryDirectory() as directory:
            runtime = Path(directory)
            probe = self.dns_observer(runtime, lambda name: 'ok' if name == 'backup' else 'session-unavailable')
            probe.settings['survey_dns'] = True
            probe.sessions['backup'] = 'ok'
            probe.session_ms['backup'] = 25
            probe.survey(['backup'], update=True)
            probe.sessions.clear()
            checked = runtime / 'dns-leaf-observed'
            checked.touch()
            os.utime(checked, (time.time() - 1,) * 2)
            (runtime / 'source-refresh-pending').touch()
            probe.dns_answer = Mock(return_value=True)
            probe.observe_dns_leaf('b', ['a', 'c', 'd', 'e', 'backup'])
            self.assertEqual(self.trials(probe), [('lf-dns', 'backup')])
            self.assertEqual(probe.diagnostics['dns_leaf_session'], 'ok')
            self.assertIn('backup', probe.sessions)
            probe.dns_answer.assert_called_once()
            calls = probe.api.call_count
            probe.observe_dns_leaf('backup', ['a', 'b', 'c'])
            self.assertEqual(probe.api.call_count, calls)

    def blocked_probe(self, runtime, *, live=('c',), session=lambda name: 'ok', verdict='matched'):
        probe = self.dns_observer(runtime, session)
        probe.settings.update(recover_strict_exit=True, survey_dns=True, require_tun=True)
        probe.core_mode = 'rule'
        for name, value in [('intent', 'proxy'), ('status', 'blocked'), ('version', '7'),
                            ('authorized-config', probe.snapshot)]:
            (runtime / name).write_text(value)
        probe.routing_binding = Mock(return_value=probe.routing)
        probe.attempt_targets = Mock(side_effect=health_probe.ProbeFailure('obs', 'mixed HTTP request failed'))
        probe.dns_answer = Mock(return_value=True)
        probe.application_path = Mock()
        api = probe.api.side_effect
        def reply(path, *args, **kwargs):
            if '/health-delay?' in path:
                return {'ok': path.split('/')[2] in live}
            if kwargs.get('body', {}).get('action') == 'compare':
                return {'exit': verdict}
            return api(path, *args, **kwargs)
        probe.api.side_effect = reply
        identity = hashlib.sha256(b'c').hexdigest()
        probe.target = Mock(side_effect=lambda *args, **kwargs: probe.exit_identities.update(mixed=identity))
        probe.tun_test = Mock(side_effect=lambda *args: probe.exit_identities.update(TUN=identity))
        probe.real_dns = Mock()
        return probe

    def previous_failure(self, runtime, probe, **changes):
        record = dict(probe.routing, boot_id='boot', ok=False, reason='node', digest=probe.snapshot,
                      failure_stage='leaf-unavailable', failure_stages=['mixed-request', 'leaf-unavailable'],
                      managed_dns_ok=True, policy_version=7, remote_selection=hashlib.sha256(b'b').hexdigest(),
                      monotonic_seconds=time.clock_gettime(time.CLOCK_BOOTTIME))
        (runtime / 'health.json').write_text(json.dumps(record | changes))

    def test_healthy_transition_does_not_wait_for_periodic_doh_sampling(self):
        with tempfile.TemporaryDirectory() as directory:
            runtime = Path(directory)
            for mode in ('blocked', 'proxy'):
                probe = self.blocked_probe(runtime)
                (runtime / 'status').write_text(mode)
                probe.settings.update(listener_check='listeners', socket='controller', curl='curl')
                probe.initial_config = Mock(return_value={'mode': 'rule'})
                probe.attempt_targets = Mock()
                probe.observe_dns_leaf = Mock()
                probe.observe_strict = Mock()
                identity = hashlib.sha256(b'b').hexdigest()
                probe.exit_identities.update(mixed=identity, TUN=identity)
                probe.tun_test = Mock()
                with (patch.object(health_probe, 'check_config', return_value='verified'),
                      patch.object(subprocess, 'run', return_value=Mock(returncode=0)),
                      patch.object(subprocess, 'Popen'), patch.object(time, 'sleep')):
                    self.assertEqual(probe.run(), 'verified')
                probe.attempt_targets.assert_called_once()
                probe.tun_test.assert_called_once()
                probe.real_dns.assert_called_once()
                if mode == 'blocked':
                    probe.observe_dns_leaf.assert_not_called()
                    self.assertEqual(probe.diagnostics['dns_leaf_session'], 'unmeasured')
                else:
                    probe.observe_dns_leaf.assert_called_once()

    def test_cached_dns_answer_does_not_hide_a_dead_doh_session_in_c(self):
        with tempfile.TemporaryDirectory() as directory:
            runtime = Path(directory)
            probe = self.blocked_probe(runtime, session=lambda name: 'ok' if name == 'c' else 'session-unavailable')
            probe.data_paths(None)
            self.assertEqual(self.trials(probe), [('lf-dns', 'c')])
            self.assertEqual(probe.selection_requests[-1][1]['action'], 'commit')
            self.assertEqual(probe.dns_answer.call_count, 2)
            self.assertTrue(probe.diagnostics['dns_leaf_rotated'])
            probe.tun_test.assert_called_once()

    def test_application_recovery_only_considers_shared_manual_remote_members(self):
        probe = self.probe()
        probe.routing = dict(routing_requested='rules')
        probe.selection_binding = health_probe.Probe.selection_binding.__get__(probe)
        group = {'type': 'Selector', 'now': 'b', 'all': ['nested', 'b', 'DIRECT', 'c', 'ech']}
        records = {'/proxies/lf-remote/selection': {'match': 'My Group'},
                   '/proxies/My%20Group': group, '/proxies/My%20Group/selection': {'now': 'b', 'token': 'v1'},
                   '/proxies/lf-remote': {'type': 'Selector', 'all': ['b', 'c', 'd'], 'now': 'c'}}
        probe.api.side_effect = records.__getitem__
        self.assertEqual(probe.application_selection(),
                         ('b', ['c'], {'path': '/proxies/My%20Group/selection', 'token': 'v1'}))
        group['now'] = 'nested'
        self.assertIsNone(probe.application_selection())
        group.update(type='URLTest', now='b')
        self.assertIsNone(probe.application_selection())
        group.update(type='Selector')
        probe.routing.update(routing_requested='proxy-only')
        self.assertIsNone(probe.application_selection())

    def test_blocked_strict_recovery_requires_two_bound_failures_and_full_same_leaf_proof(self):
        with tempfile.TemporaryDirectory() as directory:
            runtime = Path(directory)
            first = self.blocked_probe(runtime)
            with self.assertRaises(health_probe.ProbeFailure):
                first.data_paths(None)
            self.assertEqual(self.trials(first), [])
            probe = self.blocked_probe(runtime)
            self.previous_failure(runtime, probe, remote_selection=first.diagnostics['remote_selection'])
            probe.data_paths(None)
            self.assertEqual(self.trials(probe), [('lf-remote', 'c')])
            self.assertEqual(probe.selection_requests[-1][1]['action'], 'commit')
            self.assertTrue(probe.diagnostics['remote_leaf_rotated'])
            probe.target.assert_called_once()
            probe.tun_test.assert_called_once()
            probe.real_dns.assert_called_once()

    def test_independent_success_does_not_move_the_selector_without_matching_exits(self):
        with tempfile.TemporaryDirectory() as directory:
            runtime = Path(directory)
            for verdict in (*health_probe.EXIT_ISSUES, None, True):
                probe = self.blocked_probe(runtime, verdict=verdict)
                self.previous_failure(runtime, probe)
                with self.assertRaises(health_probe.ProbeFailure):
                    probe.data_paths(None)
                self.assertEqual(probe.diagnostics['alternatives_ok'], 1)
                self.assertFalse(probe.diagnostics['remote_leaf_ok'])
                self.assertEqual(probe.diagnostics['exit_check'], verdict if isinstance(verdict, str) else 'unavailable')
                self.assertEqual(self.trials(probe), [])
                probe.tun_test.assert_not_called()

    def test_strict_trial_uses_the_responding_target_before_another_dns_survey(self):
        with tempfile.TemporaryDirectory() as directory:
            runtime = Path(directory)
            probe = self.blocked_probe(runtime)
            self.previous_failure(runtime, probe)
            blocked = 'https://down.example/204'
            probe.settings['urls'] = [self.url, blocked]
            probe.last_target = blocked
            probe.observe_dns_leaf = Mock(side_effect=AssertionError('survey consumed recovery budget'))
            original = probe.api.side_effect
            probe.api.side_effect = lambda path, *args, **kwargs: (
                {'ok': False} if '/health-delay?' in path and 'down.example' in path
                else original(path, *args, **kwargs))
            probe.data_paths(None)
            self.assertEqual(self.trials(probe), [('lf-remote', 'c')])
            probe.target.assert_called_once_with(self.url, None, maximum=2.5)
            probe.tun_test.assert_called_once()

    def test_cold_dns_compares_strict_candidates_but_only_a_full_later_proof_can_switch(self):
        with tempfile.TemporaryDirectory() as directory:
            runtime = Path(directory)
            probe = self.blocked_probe(runtime, session=lambda leaf: 'ok' if leaf == 'c' else 'session-unavailable')
            previous = dict(reason='dns', managed_dns_ok=False, failure_stage='validator-dns',
                            failure_stages=['mixed-request', 'validator-dns'])
            self.previous_failure(runtime, probe, **previous)
            probe.dns_answer = Mock(return_value=False)
            with self.assertRaises(health_probe.ProbeFailure) as failure:
                probe.data_paths(None)
            self.assertEqual(failure.exception.layer, 'dns')
            self.assertEqual(self.trials(probe), [('lf-dns', 'c')])
            self.assertEqual(probe.diagnostics['dns_recovery'], 'cold-validator')
            self.assertEqual(probe.diagnostics['dns_candidates_ok'], 1)
            self.assertEqual(probe.diagnostics['exit_check'], 'matched')
            self.assertFalse(probe.diagnostics['managed_dns_ok'])
            self.assertFalse(any('/health-delay?' in call.args[0] for call in probe.api.call_args_list))
            self.assertIn('strict_recovery', probe.timings)
            probe.tun_test.assert_not_called()

            after = self.blocked_probe(runtime)
            self.previous_failure(runtime, after, **previous)
            after.data_paths(None)
            self.assertEqual(self.trials(after), [('lf-remote', 'c')])
            self.assertTrue(after.diagnostics['managed_dns_ok'])
            after.tun_test.assert_called_once()
            after.real_dns.assert_called_once()

    def test_cold_recovery_overlaps_validator_and_larger_bounded_session_batch(self):
        with tempfile.TemporaryDirectory() as directory:
            runtime = Path(directory)
            lookup, measuring = threading.Event(), threading.Event()
            def session(name):
                measuring.set()
                self.assertTrue(lookup.wait(1))
                return 'ok' if name == 'n2' else 'session-unavailable'
            def answer(*args):
                if lookup.is_set():
                    return True
                lookup.set()
                self.assertTrue(measuring.wait(1))
                return False
            probe = self.blocked_probe(runtime, session=session)
            probe.selector = Mock(return_value=('bad', [f'n{i}' for i in range(118)]))
            probe.dns_answer = Mock(side_effect=answer)
            self.assertEqual(probe.recover_dns(self.host), self.host)
            self.assertEqual(self.trials(probe), [('lf-dns', 'n2')])
            self.assertEqual(probe.diagnostics['dns_survey_tested'], 8)
            self.assertEqual(probe.diagnostics['dns_survey_total'], 119)
            self.assertEqual(probe.diagnostics['dns_recovery'], 'validated')
            self.assertIn('session_sample', probe.timings)
            self.assertIn('validator_dns', probe.timings)

    def test_failed_sessions_expire_and_late_success_is_ranked_without_authorization(self):
        with tempfile.TemporaryDirectory() as directory:
            probe = self.blocked_probe(Path(directory))
            probe.sessions = {'a': 'ok', 'b': 'session-unavailable'}
            probe.session_ms = {'a': 2100}
            self.assertEqual(probe.survey(['a', 'b'], update=True), ['a'])
            probe.sessions.clear()
            with patch.object(health_probe.time, 'clock_gettime',
                              return_value=time.clock_gettime(time.CLOCK_BOOTTIME) + 61):
                self.assertEqual(probe.survey(['a', 'b'], update=True), ['a'])
                self.assertEqual(probe.diagnostics['dns_survey_tested'], 1)
            self.assertFalse(self.trials(probe))

    def test_incomplete_controller_sample_cannot_retire_a_leaf(self):
        with tempfile.TemporaryDirectory() as directory:
            probe = self.blocked_probe(Path(directory))
            probe.settings['session_urls'].append('https://203.0.113.54/dns-query')
            probe.api.side_effect = [dict(session='session-unavailable', reason='timeout'),
                                     health_probe.ProbeFailure('obs', 'controller reply unavailable')]
            probe.sample_sessions(['a'])
            self.assertNotIn('a', probe.sessions)
            self.assertEqual(probe.diagnostics['session_failures'], {})
            probe.api.side_effect = [dict(session='session-unavailable', reason='private-name'),
                                     dict(session='session-unavailable', reason='tls-certificate')]
            probe.sample_sessions(['b'])
            self.assertEqual(probe.diagnostics['session_failures'], {'tls-certificate': 1})

    def test_current_city_ranks_first_among_country_matches(self):
        with tempfile.TemporaryDirectory() as directory:
            probe = self.blocked_probe(Path(directory), live=('c', 'd'))
            original = probe.api.side_effect
            def compare(path, *args, **kwargs):
                if kwargs.get('body', {}).get('action') == 'compare':
                    return dict(exit='matched', same_city=kwargs['body']['name'] == 'd')
                return original(path, *args, **kwargs)
            probe.api.side_effect = compare
            choice = probe.remote_alternative('b', ['c', 'd'], self.url, dict(path='/selection', token='v1'))
            self.assertEqual(choice, 'd')

    def test_similar_labels_are_checked_first_but_cannot_authorize_an_exit(self):
        with tempfile.TemporaryDirectory() as directory:
            members = ['elsewhere', 'other', 'far', 'last', 'HK-2', 'HK-3']
            probe = self.blocked_probe(Path(directory), live=members, verdict='different')
            probe.survey = Mock(return_value=members[:2])
            self.assertIsNone(probe.remote_alternative('hk-1', members, self.url, dict(path='/selection', token='v1')))
            compared = {call.kwargs['body']['name'] for call in probe.api.call_args_list
                        if call.kwargs.get('body', {}).get('action') == 'compare'}
            self.assertEqual(compared, {'HK-2', 'HK-3'})
            self.assertEqual(self.trials(probe), [])

    def test_exit_checks_advance_even_with_the_same_two_preferred_nodes(self):
        with tempfile.TemporaryDirectory() as directory:
            members = [f'node{i}' for i in range(18)]
            cursor, observed = 0, set()
            for _ in range(len(members)):
                probe = self.blocked_probe(Path(directory), live=members, verdict='different')
                probe.survey = Mock(return_value=members[:2])
                probe.remote_cursor = cursor
                choice = probe.remote_alternative('b', members, self.url, dict(path='/selection', token='v1'))
                self.assertIsNone(choice)
                comparisons = [call.kwargs['body']['name'] for call in probe.api.call_args_list
                               if call.kwargs.get('body', {}).get('action') == 'compare']
                self.assertLessEqual(len(comparisons), 2)
                observed.update(comparisons)
                cursor = probe.diagnostics['remote_cursor']
            self.assertEqual(observed, set(members))

    def test_strict_observation_requires_b_and_two_bound_routes(self):
        with tempfile.TemporaryDirectory() as directory:
            runtime = Path(directory)
            probe = self.blocked_probe(runtime)
            probe.observe_exit = Mock(return_value='ready')
            probe.exit_identities = dict.fromkeys(('mixed', 'TUN'), hashlib.sha256(b'b').hexdigest())
            probe.observe_strict()
            probe.observe_exit.assert_not_called()
            (runtime / 'status').write_text('proxy')
            probe.exit_identities['mixed'] = 'wrong'
            probe.observe_strict()
            probe.observe_exit.assert_not_called()
            probe.exit_identities['mixed'] = probe.exit_identities['TUN']
            probe.observe_strict()
            probe.observe_exit.assert_called_once_with({'path': '/proxies/lf-remote/selection', 'token': 'b'}, 'b')
            self.assertEqual(probe.diagnostics['exit_check'], 'ready')

    def test_strict_recovery_rejects_stale_manual_fixed_or_working_selections(self):
        with tempfile.TemporaryDirectory() as directory:
            runtime = Path(directory)
            probe = self.blocked_probe(runtime, live=('b', 'c'))
            for change in [dict(boot_id='previous'), dict(policy_version=4), dict(routing_epoch=2),
                           dict(remote_selection='operator'), dict(managed_dns_ok=False),
                           dict(monotonic_seconds=time.clock_gettime(time.CLOCK_BOOTTIME) - 40)]:
                self.previous_failure(runtime, probe, **change)
                self.assertIsNone(probe.blocked_selection())
            self.previous_failure(runtime, probe)
            with self.assertRaises(health_probe.ProbeFailure):
                probe.data_paths(None)
            self.assertEqual(self.trials(probe), [])
            (runtime / 'status').write_text('proxy')
            self.assertIsNone(probe.blocked_selection())
            (runtime / 'status').write_text('blocked')
            probe.routing.update(routing_requested='proxy-only', egress_requested='fixed')
            self.assertIsNone(probe.blocked_selection())

    def test_strict_recovery_rolls_back_on_different_tun_leaf(self):
        with tempfile.TemporaryDirectory() as directory:
            runtime = Path(directory)
            probe = self.blocked_probe(runtime)
            self.previous_failure(runtime, probe)
            probe.tun_test = Mock(side_effect=lambda *args: probe.exit_identities.update(TUN='other'))
            with self.assertRaises(health_probe.ProbeFailure) as failure:
                probe.data_paths(None)
            self.assertEqual(failure.exception.layer, 'route')
            self.assertEqual(probe.selection_requests[-1][1]['action'], 'rollback')

            # The next full round must test the restored selector first.
            # Keep the cursor, not the failure of the rejected candidate.
            token = str(len(probe.selection_requests))
            self.assertEqual(probe.diagnostics['remote_selection'], hashlib.sha256(token.encode()).hexdigest())
            after = self.blocked_probe(runtime)
            after.selection_binding = Mock(return_value={'path': '/selection', 'token': token})
            self.previous_failure(runtime, after, remote_selection=probe.diagnostics['remote_selection'],
                                  remote_cursor=probe.diagnostics['remote_cursor'], reason='route')
            self.assertIsNone(after.blocked_selection())
            self.assertEqual(after.diagnostics['remote_cursor'], probe.diagnostics['remote_cursor'])

    def test_return_to_b_requires_one_current_selection_for_both_http_proofs(self):
        with tempfile.TemporaryDirectory() as directory:
            probe = self.blocked_probe(Path(directory))
            probe.blocked_selection()
            identity = hashlib.sha256(b'b').hexdigest()
            probe.exit_identities = {'mixed': identity, 'TUN': identity}
            probe.confirm_strict_selection()
            probe.exit_identities['TUN'] = 'earlier'
            with self.assertRaises(health_probe.ProbeFailure):
                probe.confirm_strict_selection()
            probe.exit_identities['TUN'] = identity
            probe.selection_binding = Mock(return_value={'token': 'manual-same-name'})
            with self.assertRaises(health_probe.ProbeFailure):
                probe.confirm_strict_selection()

    def test_healthy_dns_observation_keeps_the_cursor_and_minute_interval(self):
        with tempfile.TemporaryDirectory() as directory:
            runtime = Path(directory)
            cursor = runtime / 'dns-leaf-cursor.json'
            cursor.write_text('{}')
            for _ in range(2):
                probe = self.dns_observer(runtime, lambda name: 'ok')
                probe.observe_dns_leaf('b', ['a', 'c', 'd'])
                probe.observe_dns_leaf('b', ['a', 'c', 'd'])
                self.assertEqual(probe.api.call_count, 1)
                self.assertEqual(probe.sessions, {'b': 'ok'})
                self.assertEqual(probe.diagnostics['leaf_sessions']['ok'], 1)
                self.assertEqual(cursor.read_text(), '{}')
                os.utime(runtime / 'dns-leaf-observed', (1, 1))

    def test_successful_alternate_dns_does_not_hide_a_dead_selected_leaf(self):
        for failure, resolved in (('node-auth', True), ('session-unavailable', False)):
            with self.subTest(failure=failure), tempfile.TemporaryDirectory() as directory:
                candidates = threading.Barrier(3, timeout=2)
                def session(name):
                    if name == 'b':
                        return failure
                    candidates.wait()
                    return 'ok' if name == 'a' else 'session-unavailable'
                probe = self.dns_observer(Path(directory), session)
                probe.dns_answer = Mock(return_value=resolved)
                probe.observe_dns_leaf('b', ['a', 'c', 'd'])
                self.assertEqual(self.trials(probe), [('lf-dns', 'a')])
                probe.dns_answer.assert_called_once_with(self.host)
                self.assertEqual(probe.selection_requests[-1][1]['action'], 'commit' if resolved else 'rollback')
                self.assertEqual(probe.diagnostics.get('dns_leaf_rotated', False), resolved)
                self.assertEqual(probe.diagnostics['dns_leaf_session'], 'ok' if resolved else failure)
                probe.observe_dns_leaf('a', ['b'])
                self.assertEqual(len(self.trials(probe)), 1)

    def test_failed_background_batch_advances_to_unmeasured_candidates(self):
        with tempfile.TemporaryDirectory() as directory:
            runtime = Path(directory)
            for expected in (['a', 'c', 'e'], ['d', 'f', 'g']):
                probe = self.dns_observer(runtime, lambda name: 'session-unavailable')
                probe.observe_dns_leaf('b', ['a', 'd', 'c', 'f', 'e', 'g'])
                self.assertEqual(set(probe.sessions), {'b', *expected})
                self.assertEqual(probe.selection_requests, [])
                os.utime(runtime / 'dns-leaf-observed', (1, 1))

    def test_slow_current_dns_still_tries_its_second_target_while_candidates_run(self):
        with tempfile.TemporaryDirectory() as directory:
            runtime = Path(directory)
            started = threading.Event()
            targets = iter(('session-unavailable', 'ok'))
            def session(name):
                if name == 'b':
                    self.assertTrue(started.wait(2))
                    return next(targets)
                started.set()
                return 'ok'
            probe = self.dns_observer(runtime, session)
            probe.settings['session_urls'].append('https://203.0.113.54/dns-query')
            with patch.object(health_probe, 'DNS_SAMPLE_HEAD_START', 0.01):
                probe.observe_dns_leaf('b', ['a', 'c', 'd'])
            self.assertEqual(probe.api.call_count, 5)
            self.assertEqual(probe.diagnostics['leaf_sessions']['ok'], 4)
            self.assertEqual(probe.selection_requests, [])
            self.assertFalse((runtime / 'dns-leaf-cursor.json').exists())

    def test_dns_observation_reserves_trial_budget_and_excludes_fixed_egress(self):
        with tempfile.TemporaryDirectory() as directory:
            runtime = Path(directory)
            probe = self.dns_observer(runtime, lambda name: 'node-auth')
            for mode, fixed, remaining in (('proxy-only', None, 18), ('rules', 'fixed', 18), ('rules', None, 9)):
                probe.routing.update(routing_requested=mode, egress_requested=fixed)
                probe.deadline = remaining
                probe.observe_dns_leaf('b', ['a'])
            probe.api.assert_not_called()
            self.assertFalse((runtime / 'dns-leaf-observed').exists())

            def session(name):
                probe.clock = lambda: 9
                return 'session-unavailable'
            probe = self.dns_observer(runtime, session)
            probe.settings['session_urls'].append('https://203.0.113.54/dns-query')
            probe.observe_dns_leaf('b', ['a'])
            self.assertEqual(probe.api.call_count, 1)
            self.assertEqual(probe.diagnostics['dns_leaf_session'], 'unmeasured')
            self.assertEqual(probe.selection_requests, [])

    def test_real_dns_failure_starts_all_sessions_together(self):
        with tempfile.TemporaryDirectory() as directory:
            sessions = threading.Barrier(4, timeout=2)
            def session(name):
                sessions.wait()
                return 'ok' if name == 'a' else 'node-auth'
            probe = self.dns_observer(Path(directory), session)
            probe.selector = Mock(return_value=('b', ['a', 'c', 'd']))
            probe.dns_answer = Mock(side_effect=[False, True])
            with patch.object(health_probe, 'wait', side_effect=AssertionError('recovery must start immediately')):
                self.assertEqual(probe.recover_dns(self.host), self.host)
            self.assertEqual(self.trials(probe), [('lf-dns', 'a')])

    def test_unreachable_doh_samples_preserve_validator_failure(self):
        probe = self.probe()
        probe.sessions['b'] = 'session-unavailable'
        probe.attempt_targets = Mock(side_effect=health_probe.ProbeFailure('obs', 'mixed HTTP request failed'))
        probe.dns_answer = Mock(return_value=False)
        probe.rotate_leaf = Mock(return_value=False)
        with self.assertRaises(health_probe.ProbeFailure) as failure:
            probe.data_paths(None)
        self.assertEqual(failure.exception.layer, 'dns')

    def test_validator_probe_requires_a_real_address(self):
        probe = self.probe()
        probe.api = Mock(return_value={'Status': 0, 'Answer': [{'type': 1, 'data': '198.18.0.42'}]})
        self.assertFalse(probe.dns_answer(self.host))
        probe.api.return_value['Answer'].append({'type': 1, 'data': '203.0.113.10'})
        self.assertTrue(probe.dns_answer(self.host))

    def test_dns_recovery_rolls_back_a_session_when_validated_answers_still_fail(self):
        probe = self.probe()
        probe.selector = Mock(return_value=('bad', ['also-bad', 'good']))
        probe.sessions = {'bad': 'session-unavailable', 'also-bad': 'session-unavailable', 'good': 'ok'}
        probe.dns_answer = Mock(return_value=False)
        with self.assertRaises(health_probe.ProbeFailure):
            probe.recover_dns(self.host)
        self.assertEqual(self.trials(probe), [('lf-dns', 'good')])
        self.assertEqual(probe.selection_requests[-1][1]['action'], 'rollback')
        self.assertIsNone(probe.dns_transport_leaf)

    def test_dns_sampling_advances_after_unavailable_batch_for_same_snapshot(self):
        with tempfile.TemporaryDirectory() as directory:
            runtime = Path(directory)
            (runtime / 'boot-id').write_text('boot')
            alternatives = ['bad1', 'bad2', 'bad3', 'good', 'bad4']
            for epoch, expected in ((1, ['bad1', 'bad3', 'bad4']), (1, ['bad2', 'good', 'bad1']), (2, ['bad1', 'bad3', 'bad4'])):
                probe = self.probe(runtime=directory, session_urls=['https://203.0.113.53/dns-query'])
                probe.routing = {'routing_epoch': epoch, 'routing_policy_digest': 'b' * 64}
                probe.snapshot = 'a' * 64
                probe.sample_sessions = Mock(side_effect=lambda names, **kwargs: probe.sessions.update(
                    {name: 'ok' if name == 'good' else 'session-unavailable' for name in names}))
                self.assertEqual(probe.sample_leaf_batch('dns', 'bad0', alternatives), expected)
                probe.sample_sessions.assert_called_once_with(['bad0', *expected], current_first=False)

    def test_mixed_and_dns_failures_survive_a_later_controller_disconnect(self):
        probe = self.probe()
        probe.attempt_targets = Mock(side_effect=health_probe.ProbeFailure('obs', 'mixed HTTP request failed'))
        probe.dns_answer = Mock(return_value=False)
        probe.sample_sessions = Mock(side_effect=health_probe.ProbeFailure('controller-unavailable', 'controller socket unavailable'))
        with self.assertRaises(health_probe.ProbeFailure) as failure:
            probe.data_paths(None)
        probe.note_failure(health_probe.failure_stage(failure.exception.detail))
        self.assertEqual(probe.failure_stages, ['mixed-request', 'validator-dns', 'controller'])

    def test_application_lookup_runs_through_system_stub_in_b_and_reports_failure_separately(self):
        with tempfile.TemporaryDirectory() as directory:
            argv = ['systemctl', 'start', 'proxy-application-dns-probe.service']
            probe = self.probe(runtime=directory, application_dns_check=argv)
            status = Path(directory) / 'status'
            with patch.object(health_probe.subprocess, 'run', return_value=Mock(returncode=1)) as run:
                status.write_text('blocked')
                probe.application_path()
                run.assert_not_called()
                status.write_text('proxy')
                with self.assertRaises(health_probe.ProbeFailure) as failure:
                    probe.application_path()
        self.assertEqual(failure.exception.layer, 'application')
        self.assertEqual(health_probe.failure_stage(failure.exception.detail), 'application-dns')
        run.assert_called_once_with(argv, capture_output=True, timeout=3.5, check=False)

    def test_healthy_round_avoids_recovery_queries(self):
        probe = self.probe()
        probe.attempt_targets = Mock()
        probe.application_dns = Mock()
        probe.tun_test = Mock()
        probe.real_dns = Mock()
        probe.dns_answer = Mock()
        probe.data_paths(None)
        probe.dns_answer.assert_not_called()
        probe.api.assert_not_called()

    def test_only_a_failed_primary_and_proven_alternate_enable_desktop_fallback(self):
        fallback = 'https://second.example/check'
        probe = self.probe(urls=[self.url, fallback], delay_primary=self.url, delay_fallback=fallback)
        probe.target = Mock(side_effect=[health_probe.ProbeFailure('obs', 'mixed HTTP request failed'), None])
        self.assertTrue(probe.attempt_targets(None))
        self.assertEqual(probe.diagnostics['delay_fallback'], hashlib.sha256((self.url + '\n' + fallback).encode()).hexdigest())
        probe.dns_answer = Mock(return_value=False)
        probe.delay_diagnosis()
        self.assertIs(probe.diagnostics['delay_primary_dns_ok'], False)
        probe.dns_answer.assert_called_once_with(self.host)
        wrong_route = self.probe(urls=[self.url, fallback], delay_primary=self.url, delay_fallback=fallback)
        wrong_route.target = Mock(side_effect=health_probe.ProbeFailure('route', 'probe selected a non-proxy policy'))
        with self.assertRaises(health_probe.ProbeFailure):
            wrong_route.attempt_targets(None)
        self.assertNotIn('delay_fallback', wrong_route.diagnostics)

    def test_slow_primary_is_cancelled_after_alternate_route_proof(self):
        fallback = 'https://second.example/check'
        probe = self.probe(urls=[self.url, fallback], delay_primary=self.url, delay_fallback=fallback,
                           mixed_hedge_seconds=0.01, request_timeout_seconds=5)
        primary_stopped = threading.Event()

        def target(trial, url, _log, maximum):
            self.assertEqual(maximum, 5)
            if url == self.url:
                self.assertTrue(trial.dns_workers.cancelled.wait(1))
                primary_stopped.set()
                raise health_probe.ProbeFailure('interrupted', 'unused probe cancelled')
            trial.diagnostics.update(data_plane_ok=True, route_ok=True)
            trial.exit_identities['mixed'] = 'alternate-proof'

        with patch.object(health_probe.Probe, 'target', target):
            self.assertTrue(probe.attempt_targets(None))
        self.assertTrue(primary_stopped.is_set())
        self.assertEqual(probe.exit_identities['mixed'], 'alternate-proof')
        self.assertNotIn('delay_primary_ok', probe.diagnostics)
        self.assertNotIn('delay_fallback', probe.diagnostics)

    def test_hedged_candidate_keeps_layers_proven_before_the_attempt(self):
        fallback = 'https://second.example/check'
        probe = self.probe(urls=[self.url, fallback], mixed_hedge_seconds=0.01, request_timeout_seconds=5)
        probe.diagnostics.update(listener_ok=True, config_ok=True)

        def target(trial, _url, _log, maximum):
            self.assertEqual(maximum, 5)
            trial.diagnostics.update(data_plane_ok=True, route_ok=True)

        with patch.object(health_probe.Probe, 'target', target):
            self.assertTrue(probe.attempt_targets(None))
        self.assertIs(probe.diagnostics['data_plane_ok'], True)
        self.assertIs(probe.diagnostics['route_ok'], True)
        self.assertIs(probe.diagnostics['listener_ok'], True)
        self.assertIs(probe.diagnostics['config_ok'], True)

    def test_hedge_keeps_an_observed_route_violation_terminal(self):
        fallback = 'https://second.example/check'
        probe = self.probe(urls=[self.url, fallback], mixed_hedge_seconds=0.01, request_timeout_seconds=5)
        alternate_started = threading.Event()

        def target(trial, url, _log, maximum):
            if url == self.url:
                self.assertTrue(alternate_started.wait(1))
                raise health_probe.ProbeFailure('route', 'probe selected a non-proxy policy')
            alternate_started.set()

        with patch.object(health_probe.Probe, 'target', target), self.assertRaises(health_probe.ProbeFailure) as error:
            probe.attempt_targets(None)
        self.assertEqual(error.exception.layer, 'route')

    def test_one_negative_dns_answer_preserves_the_current_dns_transport(self):
        probe = self.probe(urls=[self.url, 'https://second.example/check'])
        probe.dns_answer = Mock(side_effect=[False, True])
        probe.recover_dns(self.host)
        self.assertTrue(probe.diagnostics['managed_dns_ok'])
        self.assertEqual([call.args[0] for call in probe.dns_answer.call_args_list], [self.host, 'second.example'])
        self.assertFalse(self.trials(probe))

    def test_recovery_tries_next_authenticated_session_if_dns_still_fails(self):
        probe = self.probe()
        probe.selector = Mock(return_value=('failed', ['transport-only', 'working']))
        probe.sessions = {'failed': 'session-unavailable', 'transport-only': 'ok', 'working': 'ok'}
        probe.dns_answer = Mock(side_effect=[False, False, True])
        probe.recover_dns(self.host)
        self.assertEqual(probe.dns_transport_leaf, 'working')
        self.assertEqual(self.trials(probe), [('lf-dns', 'transport-only'), ('lf-dns', 'working')])

    def test_validated_transport_can_warm_the_resolver_in_c_without_proving_b(self):
        with tempfile.TemporaryDirectory() as directory:
            runtime = Path(directory)
            status = runtime / 'status'
            for mode, action in (('blocked', 'commit'), ('proxy', 'rollback')):
                probe = self.blocked_probe(runtime)
                status.write_text(mode)
                probe.selector = Mock(return_value=('failed', ['transport-only']))
                probe.sessions = {'failed': 'session-unavailable', 'transport-only': 'ok'}
                probe.dns_answer = Mock(return_value=False)
                with self.assertRaises(health_probe.ProbeFailure) as failure:
                    probe.recover_dns(self.host)
                self.assertEqual(failure.exception.layer, 'dns')
                self.assertFalse(probe.diagnostics['managed_dns_ok'])
                actions = [call.kwargs['body']['action'] for call in probe.api.call_args_list if 'body' in call.kwargs]
                self.assertEqual(actions, ['trial', action])

    def test_selector_conflict_aborts_recovery_without_an_unconditional_write(self):
        probe = self.probe()
        binding = {'path': '/proxies/lf-remote/selection', 'token': 'before'}
        conflict = health_probe.ProbeFailure('obs', 'recorded leaf no longer matches the selector generation')
        probe.api.side_effect = [{'token': 'in-trial'}, conflict, conflict]
        with self.assertRaises(health_probe.ProbeFailure):
            probe.try_leaf(binding, 'candidate', lambda: True)
        self.assertEqual(binding['token'], '')
        writes = [call.kwargs['body'] for call in probe.api.call_args_list]
        self.assertEqual([(item['action'], item['token']) for item in writes],
                         [('trial', 'before'), ('commit', 'in-trial'), ('rollback', 'in-trial')])

    def test_working_leaf_session_is_preserved_if_all_independent_http_checks_fail(self):
        probe = self.probe({'ok': False})
        probe.sessions['b'] = 'ok'
        probe.target = Mock()
        self.assertFalse(probe.rotate_leaf(None, self.url))
        self.assertFalse(self.trials(probe))
        probe.target.assert_not_called()

    def test_tun_route_starts_while_other_dns_candidate_is_still_running(self):
        probe = health_probe.Probe(dict(budget_seconds=5, require_tun=True, tun_probe_name='slow',
                                        tun_probe_names=['slow', 'fast']))
        slow_started = threading.Event()

        def lookup(name):
            if name == 'slow':
                slow_started.set()
                assert probe.dns_workers.cancelled.wait(1)
            else:
                assert slow_started.wait(1)

        probe.fake_ip = Mock(side_effect=lookup)
        probe.tun_target = Mock()
        probe.tun_test()
        probe.tun_target.assert_called_once_with('fast', None)
        self.assertEqual(probe.tun_name, 'fast')
        self.assertTrue(probe.diagnostics['tun_ok'])

    def test_tun_checks_next_ready_candidate_when_first_route_times_out(self):
        probe = self.probe(require_tun=True, tun_probe_name='first', tun_probe_names=['first', 'second'])
        first = threading.Event()
        def lookup(name):
            if name == 'second':
                assert first.wait(1)
        probe.fake_ip = Mock(side_effect=lookup)
        def target(name, _log):
            if name == 'first':
                first.set()
                raise health_probe.ProbeFailure('obs', 'fake-IP TCP probe failed')
        probe.tun_target = Mock(side_effect=target)
        probe.tun_test()
        self.assertEqual(probe.tun_name, 'second')


if __name__ == '__main__':
    unittest.main(verbosity=2)
