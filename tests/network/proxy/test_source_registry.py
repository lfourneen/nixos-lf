"""Selection transactions with synthetic root-approved registries and no network."""
import importlib.util
import fcntl
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import patch

spec = importlib.util.spec_from_file_location('broker', sys.argv.pop(1))
b = importlib.util.module_from_spec(spec)
spec.loader.exec_module(b)
worker = sys.argv.pop(1)
refresh_tool = b.load_module('source_refresh', sys.argv.pop(1))
stage_tool = b.load_module('source_stage', sys.argv.pop(1))
control_tool = os.environ.get('SOURCE_CONTROL') or (
    Path(__file__).resolve().parents[3] / 'system/programs/mihomo/control/broker.py')
c = b.load_module('desktop_control', control_tool)


class RegistryTests(unittest.TestCase):
    def test_desktop_control_checks_uid_and_rejects_ambiguous_requests(self):
        for uid, request, expected in (
            (os.getuid() + 1, b'', b''),
            (os.getuid(), b'{"action":"proxy.on","action":"proxy.off"}\n',
             b'{"ok": false, "error": "invalid-request"}\n'),
            (os.getuid(), b'{"action":"proxy-control","argv":["off"]}\n',
             b'{"ok": false, "error": "unknown-action"}\n'),
        ):
            client, server = socket.socketpair()
            with client, server, patch.object(c, 'run_control') as operation:
                client.sendall(request)
                c.serve({'desktop_uid': uid}, server)
                server.close()
                self.assertEqual(client.recv(4096), expected)
                operation.assert_not_called()

    def test_desktop_control_uses_fixed_arguments_and_limits_admin_actions(self):
        egress = 'a' * 64
        def approve(action):
            self.assertEqual(action, 'allow-rules')
            return lambda: {'LF_DESKTOP_AUTH_SESSION': 'session'}

        with patch.object(c, 'run_control') as run:
            c.dispatch({}, {'action': 'proxy.routing', 'mode': 'proxy-only', 'egress': egress}, approve)
            run.assert_called_once_with({}, 'desktop-fixed', egress, route_approval=approve)
            run.reset_mock()
            c.dispatch({}, {'action': 'proxy.routing', 'mode': 'rules'}, approve)
            self.assertEqual(run.call_args.args, ({}, 'routing', 'rules'))
            self.assertEqual(run.call_args.kwargs['environment']['LF_DESKTOP_AUTH_SESSION'], 'session')
            run.reset_mock()
            def cancelled(_):
                raise c.Refused('authorization-cancelled')
            with self.assertRaisesRegex(c.Refused, 'authorization-cancelled'):
                c.dispatch({}, {'action': 'proxy.off'}, cancelled)
            with self.assertRaisesRegex(c.Refused, 'invalid-request'):
                c.dispatch({}, {'action': 'egress.use', 'id': '--root'}, approve)
            run.assert_not_called()

    def test_route_changes_recheck_approval_once_and_preserve_bound_arguments(self):
        fixed = dict(action='proxy.routing', mode='proxy-only', egress='a' * 64, binding='b' * 64)
        chain = dict(action='proxy.routing', mode='rules', chain='on', binding='b' * 64,
                     entry='a' * 64, exit='c' * 64)
        for request, authority in ((fixed, 'change-route'), (chain, 'allow-rules'),
                                   (dict(chain, mode='proxy-only'), 'change-route')):
            approvals = []
            def approve(action):
                approvals.append(action)
                return lambda: {'LF_DESKTOP_AUTH_UID': '1000', 'LF_DESKTOP_AUTH_SESSION': '3'}
            # Same route, only nodes change.
            settings = {'control': 'proxy-control'}
            ok = subprocess.CompletedProcess([], 0)
            auth = subprocess.CompletedProcess([], 78)
            with patch.object(c.subprocess, 'run', return_value=ok) as run:
                c.dispatch(settings, request, approve)
                self.assertEqual(approvals, [])
                run.assert_called_once()
            with patch.object(c.subprocess, 'run', side_effect=[auth, ok]) as run:
                c.dispatch(settings, request, approve)
                self.assertEqual(approvals, [authority])
                first, second = run.call_args_list
                self.assertEqual(first.args, second.args)
                self.assertEqual(second.kwargs['env']['LF_DESKTOP_AUTH_SESSION'], '3')
                self.assertEqual(second.kwargs['env'].get('LF_CHAIN_REQUEST'),
                                 (first.kwargs['env'] or {}).get('LF_CHAIN_REQUEST'))
            with patch.object(c.subprocess, 'run', return_value=auth) as run:
                with self.assertRaises(subprocess.CalledProcessError):
                    c.dispatch(settings, request, approve)
                self.assertEqual(run.call_count, 2)
            with patch.object(c.subprocess, 'run', return_value=auth) as run:
                def cancelled(_):
                    raise c.Refused('authorization-cancelled')
                with self.assertRaisesRegex(c.Refused, 'authorization-cancelled'):
                    c.dispatch(settings, request, cancelled)
                run.assert_called_once()

    def test_desktop_proxy_on_uses_the_administrator_action(self):
        def approve(action):
            self.assertEqual(action, 'allow-proxy')
            return lambda: {'LF_DESKTOP_AUTH_SESSION': 'session'}

        with patch.object(c, 'run_control') as run:
            c.dispatch({}, {'action': 'proxy.on'}, approve)
        self.assertEqual(run.call_args.args, ({}, 'desktop-on'))
        self.assertEqual(run.call_args.kwargs['environment']['LF_DESKTOP_AUTH_SESSION'], 'session')

    def test_desktop_control_falls_back_to_the_exact_process_without_a_session(self):
        read_fd, write_fd = os.pipe()
        try:
            class Peer:
                def getsockopt(self, level, option):
                    if level == socket.SOL_SOCKET and option == c.SO_PEERPIDFD:
                        return os.dup(read_fd)
                    raise OSError

                def fileno(self):
                    return read_fd

            uid = os.getuid()
            with patch.object(c, 'active_session', return_value=(None, False)), \
                    patch.object(c.subprocess, 'run',
                                 return_value=subprocess.CompletedProcess([], 0)) as run:
                with c.authorize({'pkcheck': 'pkcheck'}, Peer(), os.getpid(), uid, 'allow-direct') as confirm:
                    self.assertEqual(confirm(), {'LF_DESKTOP_AUTH_UID': str(uid)})
                with self.assertRaisesRegex(c.Refused, 'local-session-required'):
                    with c.authorize({'pkcheck': 'pkcheck'}, Peer(), os.getpid(), uid, 'allow-direct', 'seat-session'):
                        self.fail('an unbound process cannot authorize a browser session')
            command = run.call_args.args[0]
            self.assertIn('--process', command)
            self.assertIn('--allow-user-interaction', command)
            self.assertNotIn('unix-session', command)
        finally:
            os.close(read_fd)
            os.close(write_fd)

    def test_desktop_session_authorization_uses_a_session_member(self):
        read_fd, write_fd = os.pipe()
        try:
            class Peer:
                def getsockopt(self, level, option):
                    if level == socket.SOL_SOCKET and option == c.SO_PEERPIDFD:
                        return os.dup(read_fd)
                    raise OSError

                def fileno(self):
                    return read_fd

            uid = os.getuid()
            with patch.object(c, 'active_session', return_value=('4', False)), \
                    patch.object(c, 'session_process', return_value='4409,2688,1000') as member, \
                    patch.object(c.subprocess, 'run',
                                 return_value=subprocess.CompletedProcess([], 0)) as run:
                with c.authorize({'pkcheck': 'pkcheck'}, Peer(), os.getpid(), uid,
                                 'allow-direct', '4') as confirm:
                    self.assertEqual(confirm(), {'LF_DESKTOP_AUTH_UID': str(uid),
                                                 'LF_DESKTOP_AUTH_SESSION': '4'})
            member.assert_called_once_with({'pkcheck': 'pkcheck'}, '4', uid)
            command = run.call_args.args[0]
            self.assertEqual(command[command.index('--process') + 1], '4409,2688,1000')
            self.assertNotIn('unix-session', command)
        finally:
            os.close(read_fd)
            os.close(write_fd)

    def test_ambiguous_login_sessions_leave_polkit_to_authenticate_the_process(self):
        uid = os.getuid()
        properties = {'User': str(uid), 'Remote': 'no', 'Active': 'yes',
                      'LockedHint': 'no', 'Seat': 'seat0', 'Type': 'wayland'}
        sessions = subprocess.CompletedProcess(
            [], 0, stdout=f'1 {uid} user seat0 tty2\n2 {uid} user seat0 tty3\n')
        with patch.object(c, 'peer_session', return_value=None), \
                patch.object(c.subprocess, 'run', return_value=sessions), \
                patch.object(c, 'session_properties', return_value=properties):
            self.assertEqual(c.active_session({'loginctl': 'loginctl'}, 0, uid), (None, False))

    def test_unique_active_login_session_is_still_bound(self):
        uid = os.getuid()
        sessions = subprocess.CompletedProcess([], 0, stdout=f'1 {uid} user seat0 tty2\n')
        properties = dict(User=uid, Remote='no', Active='yes', LockedHint='no', Seat='seat0', Type='wayland')

        def query(command, **kwargs):
            if command[1] == 'list-sessions':
                return sessions
            fields = [value for flag, value in zip(command, command[1:]) if flag == '-p']
            return subprocess.CompletedProcess(command, 0, stdout='\n'.join(f'{f}={properties[f]}' for f in fields))

        with patch.object(c, 'peer_session', return_value=None), \
                patch.object(c.subprocess, 'run', side_effect=query):
            self.assertEqual(c.active_session({'loginctl': 'loginctl'}, 0, uid), ('1', False))
            properties['LockedHint'] = 'yes'
            self.assertEqual(c.active_session({'loginctl': 'loginctl'}, 0, uid), (None, False))

    def test_recovery_flush_failure_leaves_an_invalidated_marker_for_retry(self):
        recovery = b.load_module('source_recovery', os.environ.get('SOURCE_RECOVERY',
            Path(worker).with_name('source_recovery.py')))
        marker = self.root / 'source-recovery'
        marker.write_text('42\n')
        failure = b.subprocess.CalledProcessError(1, ['nft'])
        with patch.object(recovery, 'STATE', self.root), patch.object(recovery, 'ACTIVE', marker), \
                patch.object(recovery, 'nft', side_effect=[failure, None]) as nft:
            with self.assertRaises(b.subprocess.CalledProcessError):
                recovery.revoke({})
            self.assertNotEqual(marker.read_text(), '42\n')
            recovery.revoke({})
            self.assertFalse(marker.exists())
            self.assertEqual([call.args[1] for call in nft.call_args_list], [recovery.FLUSH] * 2)

    def test_recovery_grants_only_native_destinations(self):
        recovery = b.load_module('source_recovery', os.environ.get('SOURCE_RECOVERY',
            Path(worker).with_name('source_recovery.py')))
        renderer = b.load_module('fixture_worker', worker)
        addresses = {'translated.example': '2001:4860:abcd:64::a9fe:a9fe',
                     'native.example': '2606:4700:4700::1111'}
        registry = {'subscription': {'url': 'https://translated.example/sub',
                    'redirects': ['https://native.example/sub']}}

        def resolve(host, port, *, type):
            return [(socket.AF_INET6, type, 6, '', (addresses[host], port, 0, 0))]

        result = recovery.pinned_addresses(renderer, registry, resolve, recovery.clock() + 5,
            renderer.translation_prefixes(['2001:4860:abcd:64::/96']))
        self.assertEqual(result, {'translated.example': [], 'native.example': [addresses['native.example']]})

    def control(self):
        result = c.SourceControl.__new__(c.SourceControl)
        result.root = self.root
        result.broker = b
        result.settings = {'worker': worker}
        return result

    def test_source_selection_rechecks_revision_and_user_before_mutation(self):
        self.register('one')
        previous = self.register('two')
        control = self.control()
        control.manual = SimpleNamespace(network_mode=lambda *_: ('direct', 'direct', None))
        control.stage_settings, control.stage = {}, None
        request = dict(action='source.use', id='two')

        def changed(action):
            self.assertEqual(action, 'select-source')
            with (self.root / 'source.lock').open('a') as lock:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                self.register('two', b.digest(previous), '-changed')
            return lambda: self.fail('changed subscription must be refused')
        with self.assertRaisesRegex(c.Refused, 'source-changed'):
            control.use(request, changed)

        def cancel():
            raise c.Refused('authorization-cancelled')
        with self.assertRaisesRegex(c.Refused, 'authorization-cancelled'):
            control.use(request, lambda _: cancel)
        self.assertEqual(b.selected(self.root).name, 'one')
        with patch.object(control, 'queue_refresh', return_value=False), patch.object(
                b, 'refresh_context', return_value=(refresh_tool, stage_tool, dict(state=str(self.root)))):
            control.use(request, lambda _: lambda: {})
        self.assertEqual(b.selected(self.root).name, 'two')

    def test_import_checks_revision_and_local_approval(self):
        previous = self.register('one')
        self.register('two')
        control = self.control()
        request = dict(action='source.import', id='one', url='https://fixture.example/new',
                       revision=b.digest(previous))
        phases = []

        def recheck():
            self.assertEqual(b.read_private(self.root / 'sources/one/registry.json'), previous)
            phases.append('commit')

        def approve(action):
            self.assertEqual(action, 'register-source')
            phases.append('approve')
            return recheck

        with patch.object(control, 'queue_refresh', return_value=False):
            result = control.import_source(request, approve)
        self.assertEqual(phases, ['approve', 'commit'])
        self.assertEqual(b.selected(self.root).name, 'one')
        self.assertEqual(result['revision'], b.digest(b.canonical(json.dumps(
            {'id': 'one', 'subscription': {'url': 'https://fixture.example/new'}}))))
        self.assertNotIn('https://', json.dumps(result))

    def test_chain_activated_during_approval_preserves_both_registrations(self):
        control = self.control()
        routing = self.root / 'routing.json'
        control.settings['routing_state'] = str(routing)
        chain = {'source': 'one', 'origins': {'exit': {'source_id': 'two'}}}

        def approve(_):
            routing.write_text(json.dumps({'chain': chain}))
            return lambda: self.fail('protected registration cannot commit')

        for identity in ('one', 'two'):
            original = self.register(identity)
            routing.write_text('{}')
            request = dict(action='source.import', id=identity, url='https://fixture.example/new',
                           revision=b.digest(original))
            with self.assertRaisesRegex(c.Refused, 'chain-source-in-use'):
                control.import_source(request, approve)
            self.assertEqual(b.read_private(self.root / 'sources' / identity / 'registry.json'), original)
        with self.assertRaisesRegex(c.Refused, 'chain-source-in-use'):
            control.refresh()
        self.assertFalse(control.queue_refresh())

    def test_chain_requires_accepted_replacement_after_rule_source_revocation(self):
        self.register('one')
        self.register('two')
        routing = self.root / 'routing.json'
        routing.write_text('{"chain":{"source":"one"}}')
        settings = dict(routing_state=str(routing))
        with self.assertRaisesRegex(b.DefinitionError, 'disable the chain'):
            b.select_registered(settings, self.root, 'two', None)
        (self.root / 'selected').unlink()
        with patch.object(b, 'local_source', side_effect=ValueError('unaccepted')), self.assertRaisesRegex(
                ValueError, 'unaccepted'):
            b.select_registered(settings, self.root, 'two', None)
        self.assertIsNone(b.requested_source(self.root))
        with patch.object(b, 'local_source') as local, patch.object(
                b, 'refresh_context', return_value=(refresh_tool, stage_tool, dict(state=str(self.root)))):
            b.select_registered(settings, self.root, 'two', None)
            local.assert_called_once_with(settings, self.root / 'sources/two', 'proxy-only')
        self.assertEqual(b.selected(self.root).name, 'two')
        self.assertEqual(b.requested_chain(settings), {'source': 'one'})

    def test_import_refuses_competing_registration_during_approval(self):
        previous = self.register('one')
        request = dict(action='source.import', id='one', url='https://fixture.example/new',
                       revision=b.digest(previous))
        changed = b.canonical(json.dumps({'id': 'one', 'subscription': {'url': 'https://fixture.example/other'}}))

        def approve(_):
            with (self.root / 'source.lock').open('a') as lock:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                b.register(self.root, changed, b.digest(changed), b.digest(previous))
            return lambda: self.fail('stale source must not commit')

        with self.assertRaisesRegex(c.Refused, 'source-changed'):
            self.control().import_source(request, approve)
        self.assertEqual(b.read_private(self.root / 'sources/one/registry.json'), changed)

    def test_authorized_sources_parse_and_fail_closed(self):
        path = self.root / 'allowlist'
        settings = {'insecure_sources': str(path)}
        for data, expected in ((b'one\n\ntwo\none\n', {'one', 'two'}),
                               (b'one\nbad id\n', set()), (b'one\nTWO\n', set()),
                               (b'one\n\xff\n', set()), (b'\n', set())):
            with self.subTest(data=data):
                path.write_bytes(data)
                self.assertEqual(b.authorized_sources(settings), expected)
        path.unlink()
        self.assertEqual(b.authorized_sources(settings), set())
        self.assertEqual(b.authorized_sources({}), set())

    def test_refresh_requests_sanitizing_only_for_authorized_sources(self):
        self.register('one')
        self.register('two')
        source = self.root / 'sources/one'
        policy = self.root / 'policy.json'
        policy.write_text('{}')
        whitelist = self.root / 'whitelist'
        settings = dict(root=str(self.root), policy=str(policy), forced_domains=[], assets={},
                        setpriv='/fixed/setpriv', python='/fixed/python', worker=worker, ca='/fixed/ca',
                        insecure_sources=str(whitelist))
        w = b.load_module('worker_fixture', worker)
        audit = b.load_module('audit_fixture', os.environ['SOURCE_AUDIT'])
        good = dict(name='good', type='http', server='1.1.1.1', port=443)
        bad = dict(good, name='rejected', **{'skip-cert-verify': True})
        named = dict(bad, name='named')
        document = dict(proxies=[good, bad, named], rules=['MATCH,good'])
        exceptions = {'insecure-proxy-exceptions': ['named']}
        policy.write_text(json.dumps({'lf-private-targets': exceptions}))
        def download(*args, **kwargs):
            request = json.loads(kwargs['input'])
            result = w.prepare(request, download=lambda *_: json.dumps(document).encode())
            kwargs['stdout'].write(json.dumps(result).encode())
            return SimpleNamespace(returncode=0)
        with patch.object(b.subprocess, 'run', side_effect=download):
            for content, selected, dropped in (
                    (b'one\none\n', source, 2), (b'one\n', self.root / 'sources/two', 0),
                    (b'one\nbad id\n', source, 0), (b'one\n\xff', source, 0), (None, source, 0)):
                with self.subTest(content=content, selected=selected.name):
                    if content is None:
                        whitelist.unlink()
                    else:
                        whitelist.write_bytes(content)
                    b.refresh(settings, selected)
                    generation = selected / 'current'
                    result = json.loads((generation / 'source-manifest.json').read_text())
                    config = audit.load(generation / 'mihomo.yaml')
                    findings = audit.audit(config, settings={'insecure_exceptions': ['named']})
                    self.assertEqual(result['dropped'], dropped)
                    self.assertEqual('named' in {node['name'] for node in config['proxies']}, not dropped)
                    self.assertEqual(findings['deny'], {} if dropped else {'certificate': 2})

    def test_network_wait_releases_publication_lock_and_rechecks_registration_and_selection(self):
        self.register('one')
        self.register('two')
        source = self.root / 'sources/one'
        policy = self.root / 'policy.json'
        policy.write_text('{}')
        settings = dict(root=str(self.root), policy=str(policy), forced_domains=[], assets={},
                        setpriv='/fixed/setpriv', python='/fixed/python', worker=worker, ca='/fixed/ca')
        def download(*args, **kwargs):
            with (self.root / 'source.lock').open('a') as foreground:
                fcntl.flock(foreground, fcntl.LOCK_EX | fcntl.LOCK_NB)
            kwargs['stdout'].write(json.dumps(dict(yaml='proxies: []\n', responses=[], dropped=0)).encode())
            return SimpleNamespace(returncode=0)
        with (self.root / 'source.lock').open('a') as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            settings['_fetch_lock'] = lock
            with patch.object(b.subprocess, 'run', side_effect=download):
                b.refresh(settings, source)
            current = (source / 'current').readlink()
            original = (source / 'registry.json').read_bytes()
            def revoked(*args, **kwargs):
                result = download(*args, **kwargs)
                b.atomic(source / 'registry.json', original + b'\n')
                return result
            with patch.object(b.subprocess, 'run', side_effect=revoked), self.assertRaisesRegex(ValueError, 'changed during download'):
                b.refresh(settings, source)
            self.assertEqual((source / 'current').readlink(), current)
            b.atomic(source / 'registry.json', original)
            def re_registered(*args, **kwargs):
                result = download(*args, **kwargs)
                b.atomic(source / 'registry.json', original)
                return result
            with patch.object(b.subprocess, 'run', side_effect=re_registered), self.assertRaises(b.RequestChanged):
                b.refresh(settings, source)
            self.assertEqual((source / 'current').readlink(), current)

            def switched(*args, **kwargs):
                result = download(*args, **kwargs)
                b.select(self.root, self.root / 'sources/two')
                return result
            with patch.object(b.subprocess, 'run', side_effect=switched), self.assertRaisesRegex(ValueError, 'changed during download'):
                b.refresh(settings, source)
            self.assertEqual((source / 'current').readlink(), current)

    def test_fetch_diagnostics_follow_worker_outcome_without_private_error_text(self):
        state = self.root / 'state'
        state.mkdir()
        (state / 'boot-id').write_text('fixture-boot')
        settings_file = self.root / 'stage.json'
        settings_file.write_text(json.dumps(dict(state=str(state))))
        settings = dict(stageSettings=str(settings_file))
        with patch.object(b, 'refresh_generation'):
            b.refresh(settings, self.root)
        self.assertEqual(json.loads((state / 'source-fetch.json').read_text())['result'], 'downloaded')
        with patch.object(b, 'refresh_generation', side_effect=b.SourceFailure(
                'https://private.invalid/token', 'fetch', 'http rejected', 503)):
            with self.assertRaises(b.SourceFailure):
                b.refresh(settings, self.root)
        record = json.loads((state / 'source-fetch.json').read_text())
        self.assertEqual((record['result'], record['reason'], record['http_status']), ('failed', 'http rejected', 503))
        self.assertNotIn('private', json.dumps(record))
        (state / 'boot-id').unlink()
        with patch.object(b, 'refresh_generation') as generation:
            b.refresh(settings, self.root)
        generation.assert_called_once()

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        (self.root / 'sources').mkdir()
        # Nix builders are unprivileged. Root file ownership is exercised in
        # isolation-vm; here replace only that prerequisite, keeping real I/O.
        def private(path, maximum=1024 * 1024):
            path = Path(path)
            if path.is_symlink() or path.stat().st_mode & 0o077:
                raise ValueError('private fixture required')
            return path.read_bytes()
        for target, replacement in (('read_private', private),
                                    ('state_root', lambda path: path.mkdir(mode=0o700, exist_ok=True))):
            context = patch.object(b, target, replacement)
            context.start()
            self.addCleanup(context.stop)

    def register(self, identity, previous='none', suffix=''):
        registry = {'id': identity, 'subscription': {'url': 'https://subscription.example/' + identity + suffix}}
        data = b.canonical(json.dumps(registry))
        b.register(self.root, data, b.digest(data), previous)
        return data

    def test_cached_recovery_uses_the_recorded_download_and_refuses_stale_authority(self):
        registry = self.register('one')
        source = b.selected(self.root)
        policy = self.root / 'policy.json'
        policy.write_text('{}')
        config = b'proxies: []\n'
        manifest = {'source_id': 'one', 'revision': b.digest(registry), 'yaml': b.digest(config),
                    'policy': b.digest(policy.read_bytes())}
        downloaded = source / 'generations' / b.digest(json.dumps(manifest, sort_keys=True).encode())
        downloaded.mkdir(mode=0o700, parents=True)
        b.atomic(downloaded / 'source-manifest.json', json.dumps(manifest).encode())
        b.atomic(downloaded / 'mihomo.yaml', config)
        b.atomic(source / 'status.json', json.dumps(dict(state='fetched', generation=downloaded.name)).encode())
        local = source / 'generations' / ('a' * 64)
        local.mkdir()
        b.select_generation(source, local)
        settings = dict(managed_policy=str(policy))
        read_input = stage_tool.read_input
        expected = stage_tool.snapshot_digest(downloaded)
        with patch.object(stage_tool, 'read_input', side_effect=lambda directory, name, _: read_input(directory, name, os.geteuid())):
            self.assertEqual(b.cached_generation(source, stage_tool, settings, apply=False), expected)
            self.assertEqual((source / 'current').resolve(), local)
            pin_state = self.root / 'pin-state'
            pin_state.mkdir()
            settings['state'] = str(pin_state)
            stage_tool.pin_candidate(pin_state, 'b' * 64, health=True)
            pin = pin_state / 'profile-refresh-pin.json'
            original = pin.read_bytes()
            self.assertEqual(b.cached_generation(source, stage_tool, settings, apply=False), expected)
            self.assertEqual(pin.read_bytes(), original)
            for health in (True, False):
                stage_tool.pin_candidate(pin_state, expected, health=health)
                for apply in (True, False):
                    with self.assertRaisesRegex(ValueError, 'rejected by validation or health'):
                        b.cached_generation(source, stage_tool, settings, apply=apply)
                    self.assertEqual((source / 'current').resolve(), local)
            (pin_state / 'profile-refresh-pin.json').unlink()
            self.assertEqual(b.cached_generation(source, stage_tool, settings), expected)
            self.assertEqual((source / 'current').resolve(), downloaded)
            b.select_generation(source, local)
            approved = source / 'approved'
            approved.mkdir()
            b.atomic(approved / 'settled.json', json.dumps({'digest': expected}).encode())
            with self.assertRaisesRegex(ValueError, 'already the accepted snapshot'):
                b.cached_generation(source, stage_tool, settings)
            runtime = dict(settings, runtime=str(self.root / 'core'))
            stage_tool.atomic_record(pin_state / 'state.json', {'mode': 'blocked'})
            with patch.object(b, 'effective_source', return_value={'id': 'two'}) as live:
                self.assertEqual(b.cached_generation(source, stage_tool, runtime, apply=False), expected)
                live.return_value = {'id': 'one'}
                with self.assertRaisesRegex(ValueError, 'already the accepted snapshot'):
                    b.cached_generation(source, stage_tool, runtime, apply=False)
            self.assertEqual((source / 'current').resolve(), local)
            policy.write_text('{"changed": true}')
            with self.assertRaisesRegex(ValueError, 'does not match the active routing policy'):
                b.cached_generation(source, stage_tool, settings)
            policy.write_text('{}')
            b.atomic(source / 'registry.json', json.dumps({'id': 'one', 'subscription': {'url': 'https://fixture.example/new'}}).encode())
            with self.assertRaisesRegex(ValueError, 'source revision revoked'):
                b.cached_generation(source, stage_tool, settings)
            self.assertEqual((source / 'current').resolve(), local)

    def test_cache_status_distinguishes_missing_download_and_broken_record(self):
        self.register('one')
        source = b.selected(self.root)
        with self.assertRaises(b.CacheUnavailable) as missing:
            b.cached_generation(source, stage_tool, {}, apply=False)
        self.assertEqual(missing.exception.code, 'no-download')
        b.atomic(source / 'status.json', b'not JSON')
        with self.assertRaises(b.CacheUnavailable) as damaged:
            b.cached_generation(source, stage_tool, {}, apply=False)
        self.assertEqual(damaged.exception.code, 'damaged-cache')

    def test_catalog_preserves_individual_source_revisions(self):
        single = {'id': 'one', 'subscription': {'url': 'https://subscription.example/one'}, 'providers': {}}
        other = dict(single, id='two', subscription={'url': 'https://subscription.example/two'})
        old = b.canonical(json.dumps(single))
        catalog = json.dumps({'sources': [single, other]})
        self.assertEqual(b.definitions(json.dumps(single)), {'one': old})
        self.assertEqual(b.definitions(catalog, 'one'), {'one': old})
        self.assertEqual(b.registration(b.definitions(catalog, 'one')), old)
        with self.assertRaisesRegex(b.DefinitionError, 'register with --id'):
            b.registration(b.definitions(catalog))
        with self.assertRaisesRegex(b.DefinitionError, 'absent'):
            b.definitions(catalog, '../two')

    def test_review_catalog_never_prints_endpoints_or_credentials(self):
        self.register('one')
        entries = [{'id': name, 'subscription': {'url': 'https://private.example/' + name,
                    'headers': {'Authorization': 'Bearer private-fixture'}}} for name in ('one', 'two')]
        review = b.review_definitions(self.root, b.definitions(json.dumps({'sources': entries})))
        self.assertEqual([v['source_id'] for v in review], ['one', 'two'])
        self.assertNotEqual(review[0]['previous'], 'none')
        self.assertEqual(review[1]['previous'], 'none')
        self.assertNotIn('private', json.dumps(review))
        self.assertNotIn('https://', json.dumps(review))

    def test_registering_one_catalog_entry_preserves_the_others(self):
        first = self.register('one')
        source = self.root / 'sources/one'
        b.atomic(source / 'approval.json', b'{"fixture":true}')
        (source / 'approved').mkdir()
        b.atomic(source / 'approved/settled.json', b'{"digest":"fixture"}')
        entries = [json.loads(first), {'id': 'two', 'subscription': {'url': 'https://subscription.example/two'}}]
        values = b.definitions(json.dumps({'sources': entries}), 'two')
        data = b.registration(values)
        b.register(self.root, data, b.digest(data), 'none')
        self.assertEqual(b.selected(self.root).name, 'one')
        self.assertEqual((source / 'registry.json').read_bytes(), first)
        self.assertTrue((source / 'approval.json').exists())
        self.assertTrue((source / 'approved/settled.json').exists())
        with self.assertRaises(ValueError):
            b.register(self.root, first, b.digest(data), b.digest(first))

    def test_catalog_rejects_duplicates_empty_and_unknown_fields(self):
        entry = {'id': 'one', 'subscription': {'url': 'https://subscription.example/one'}}
        bad = [{'sources': []}, {'sources': 'one'}, {'sources': [entry, entry]},
               {'sources': [entry] * 257}, {'sources': [entry], 'selected': 'one'},
               {'sources': [dict(entry, extra=1)]}]
        for value in bad:
            with self.subTest(value=value), self.assertRaises(ValueError):
                b.definitions(json.dumps(value))
        with self.assertRaisesRegex(b.DefinitionError, 'duplicate JSON field'):
            b.definitions('{"id":"one","id":"two","subscription":{"url":"https://example.invalid/"}}')

    def test_registration_checks_approved_revision_and_selection(self):
        a = self.register('one')
        self.register('two')
        self.assertEqual(b.selected(self.root).name, 'one')
        b.select(self.root, b.source_path(self.root, 'two'))
        self.assertEqual(b.selected(self.root).name, 'two')
        for identity in ('../one', 'missing', '/one', 'ONE'):
            with self.assertRaises(ValueError):
                b.source_path(self.root, identity)
        with self.assertRaises(ValueError): self.register('one', '0' * 64)
        self.assertEqual((self.root / 'sources/one/registry.json').read_bytes(), a)

    def test_automatic_download_discards_result_after_source_selection_changes(self):
        self.register('one')
        self.register('two')
        state = self.root / 'state'
        state.mkdir()
        (state / 'boot-id').write_text('00000000-1111-2222-3333-444444444444')
        (state / 'intent').write_text('direct')
        (state / 'state.json').write_text('{"mode":"direct"}')
        policy = self.root / 'policy.json'
        policy.write_text('{}')
        stage_settings = dict(state=str(state), source_root=str(self.root), managed_policy=str(policy))
        settings = dict(root=str(self.root), worker=worker, policy=str(policy), assets={}, forced_domains=[],
                        setpriv='/fixed/setpriv', python='/fixed/python', ca='/fixed/ca')
        def download(*_, **kwargs):
            with (self.root / 'source.lock').open('a') as other:
                fcntl.flock(other, fcntl.LOCK_EX | fcntl.LOCK_NB)
                b.select(self.root, self.root / 'sources/two')
            kwargs['stdout'].write(b'{"yaml":"proxies: []","responses":[],"dropped":0}')
            return SimpleNamespace(returncode=0)
        with patch.object(b, 'refresh_context', return_value=(refresh_tool, stage_tool, stage_settings)), \
                patch.object(b.subprocess, 'run', side_effect=download), (self.root / 'source.lock').open('a') as lock:
            b.acquire(lock)
            b.automatic_refresh(settings, self.root, lock, requested=True)
        self.assertEqual(b.selected(self.root).name, 'two')
        self.assertFalse((self.root / 'sources/one/current').exists())
        self.assertEqual(stage_tool.read_record(state / 'source-refresh-attempt.json')['result'], 'discarded')

    def test_automatic_failures_publish_retrying_until_the_last_attempt(self):
        self.register('one')
        state = self.root / 'state'
        state.mkdir()
        (state / 'boot-id').write_text('00000000-1111-2222-3333-444444444444')
        (state / 'intent').write_text('direct')
        (state / 'state.json').write_text('{"mode":"direct"}')
        config = self.root / 'stage'
        stage_settings = dict(state=str(state))
        config.write_text(json.dumps(stage_settings))
        failure = b.SourceFailure('private detail', 'pin-addresses', 'node resolution failed')
        def status():
            record = stage_tool.read_record(state / 'source-fetch.json')
            self.assertNotIn('private', str(record))
            return record['result']
        def wait(seconds):
            self.assertEqual(seconds, 15)
            self.assertEqual(status(), 'retrying')
        with patch.object(b, 'refresh_generation') as fetch, (self.root / 'source.lock').open('a') as lock:
            b.acquire(lock)
            def run():
                b.run_automatic({'stageSettings': str(config)}, self.root, lock, refresh_tool, stage_tool,
                                stage_settings, True, wait)
            fetch.side_effect = [failure, self.root]
            run()
            self.assertEqual(status(), 'downloaded')
            fetch.side_effect = [failure] * 3
            with self.assertRaises(b.SourceFailure):
                run()
            self.assertEqual(status(), 'failed')
            self.assertEqual(fetch.call_count, 5)

    def test_root_scheduler_refreshes_on_fixed_interval_without_desktop(self):
        raw = self.register('one')
        state = self.root / 'state'
        state.mkdir()
        boot = '00000000-1111-2222-3333-444444444444'
        (state / 'boot-id').write_text(boot)
        settings = dict(state=str(state))
        stage_tool.atomic_record(state / 'source-refresh-attempt.json',
            dict(boot_id=boot, source='one', revision=b.digest(raw), routing={}, started=100))
        with patch.object(b.time, 'clock_gettime', return_value=1899) as clock:
            b.refresh_due({}, self.root, refresh_tool, stage_tool, settings)
            pending = state / 'source-refresh-pending'
            self.assertFalse(pending.exists())
            clock.return_value = 1900
            b.refresh_due({}, self.root, refresh_tool, stage_tool, settings)
            self.assertTrue(pending.exists())
            pending.unlink()
            attempt = state / 'source-refresh-attempt.json'
            stage_tool.atomic_record(attempt, dict(stage_tool.read_record(attempt), result='discarded'))
            clock.return_value = 159
            b.refresh_due({}, self.root, refresh_tool, stage_tool, settings)
            self.assertFalse(pending.exists())
            clock.return_value = 160
            b.refresh_due({}, self.root, refresh_tool, stage_tool, settings)
            self.assertTrue(pending.exists())

    def test_revoking_selected_source_in_a_resumes_interrupted_cleanup(self):
        data = self.register('one')
        state, runtime = self.root / 'state', self.root / 'runtime'
        state.mkdir()
        runtime.mkdir()
        (state / 'intent').write_text('direct')
        settings = dict(state=str(state), runtime=str(runtime), source_root=str(self.root), core_unit="mihomo.service")
        with patch.object(b, 'refresh_context', return_value=(refresh_tool, stage_tool, settings)), \
                patch.object(b.subprocess, 'run') as commands:
            with patch.object(b.shutil, 'rmtree', side_effect=OSError('fixture interrupted cleanup')), \
                    self.assertRaisesRegex(OSError, 'interrupted cleanup'):
                b.revoke_source({}, self.root, 'one', b.digest(data))
            self.assertEqual(b.pending_revocation(self.root)['protect'], False)
            self.assertTrue((self.root / 'sources/.revoked-one/registry.json').is_file())
            self.assertIsNone(b.requested_source(self.root))
            result = b.revoke_source({}, self.root, 'one', b.digest(data))
            self.assertEqual(result['result'], 'revoked')
            self.assertIsNone(result['active_source'])
            commands.assert_not_called()
        self.assertIsNone(b.requested_source(self.root))
        self.assertFalse((self.root / 'sources/.revoked-one').exists())
        self.assertEqual(b.pending_revocation(self.root), {})
        with self.assertRaisesRegex(ValueError, 'no selected source'):
            stage_tool.source_directory(settings)

    def test_active_revocation_protects_before_retiring_old_revision_and_is_retriable(self):
        active_registry = self.register('one')
        two = self.register('two')
        state, runtime = self.root / 'state', self.root / 'runtime'
        state.mkdir()
        (state / 'boot-id').write_text('00000000-1111-2222-3333-444444444444')
        (state / 'intent').write_text('proxy')
        snapshots = runtime / 'snapshots'
        candidate = snapshots / 'candidate'
        candidate.mkdir(parents=True)
        (candidate / 'mihomo.yaml').write_text('proxies: []\n')
        manifest = dict(source_id='one', revision=b.digest(active_registry))
        (candidate / 'source-manifest.json').write_text(json.dumps(manifest))
        snapshot = stage_tool.snapshot_digest(candidate)
        active = snapshots / snapshot
        candidate.rename(active)
        (runtime / 'effective').symlink_to(active)
        for name in ('config-digest', 'authorized-config'):
            (state / name).write_text(snapshot)
        new_registry = self.register('one', b.digest(active_registry), '-replacement')
        b.select(self.root, self.root / 'sources/two')
        (state / 'source-apply.json').write_text('{"binding":{"source_id":"one"}}')
        (state / 'profile-refresh-commit.json').write_text(json.dumps(dict(target=snapshot)))
        settings = dict(state=str(state), runtime=str(runtime), source_root=str(self.root), core_unit="mihomo.service")

        fail_stop = True
        actions = []
        def command(argv, **kwargs):
            action = argv[-2:]
            actions.append(action)
            self.assertEqual(b.pending_revocation(self.root)['revision'], b.digest(new_registry))
            self.assertTrue((self.root / 'sources/one/registry.json').is_file())
            self.assertTrue(active.is_dir())
            if action[0] == 'start':
                with (state / 'authorization.lock').open('a') as observer, self.assertRaises(BlockingIOError):
                    fcntl.flock(observer, fcntl.LOCK_EX | fcntl.LOCK_NB)
                for name in ('config-digest', 'authorized-config'):
                    (state / name).unlink(missing_ok=True)
            else:
                with (state / 'authorization.lock').open('a') as observer:
                    fcntl.flock(observer, fcntl.LOCK_EX | fcntl.LOCK_NB)
                if fail_stop:
                    raise b.subprocess.CalledProcessError(1, argv)

        with patch.object(b, 'refresh_context', return_value=(refresh_tool, stage_tool, settings)), \
                patch.object(b.subprocess, 'run', side_effect=command):
            with self.assertRaisesRegex(ValueError, 'revision changed'):
                b.revoke_source({'systemctl': '/fixed/systemctl'}, self.root, 'one', b.digest(active_registry))
            with self.assertRaises(b.subprocess.CalledProcessError):
                b.revoke_source({'systemctl': '/fixed/systemctl'}, self.root, 'one', b.digest(new_registry))
            self.assertTrue((self.root / 'revoking.json').exists())
            fail_stop = False
            result = b.revoke_source({'systemctl': '/fixed/systemctl'}, self.root, 'one', b.digest(new_registry))
        self.assertEqual(actions, [['start', 'mihomo-source-revoke.service'], ['stop', 'mihomo.service']] * 2)
        self.assertEqual(result['result'], 'revoked')
        self.assertIsNone(result['active_source'])
        self.assertFalse(active.exists())
        self.assertFalse((runtime / 'effective').is_symlink())
        self.assertFalse((state / 'source-apply.json').exists())
        self.assertFalse((state / 'profile-refresh-commit.json').exists())
        self.assertFalse((self.root / 'revoking.json').exists())
        self.assertFalse((self.root / 'sources/one').exists())
        self.assertEqual(b.selected(self.root).name, 'two')
        self.assertEqual((self.root / 'sources/two/registry.json').read_bytes(), two)


if __name__ == '__main__':
    unittest.main()
