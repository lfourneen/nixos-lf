"""Check a downloaded candidate before disrupting a trusted, healthy core."""

from contextlib import contextmanager
import fcntl
import grp
import hashlib
import http.client
import importlib.util
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time


def module(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    result = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(result)
    return result


def network_mode(settings, stage):
    state = Path(settings['state'])
    record = stage.read_record(state / 'state.json')
    try:
        intent = (state / 'intent').read_text().strip()
    except FileNotFoundError:
        intent = 'auto'
    return record.get('mode'), intent, record.get('policy_version')


def authorization_epoch(state):
    try:
        return (state / 'authorization-epoch').read_text().strip()
    except FileNotFoundError:
        return ''


@contextmanager
def queue_lock(state):
    fd = os.open(state / 'source-refresh.lock', os.O_CREAT | os.O_WRONLY | os.O_NOFOLLOW, 0o600)
    with os.fdopen(fd, 'w') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        yield


@contextmanager
def download_job(state):
    fd = os.open(state / 'source-refresh-job.lock', os.O_CREAT | os.O_WRONLY | os.O_NOFOLLOW, 0o600)
    with os.fdopen(fd, 'w') as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            yield False
            return
        yield True


def download_gate(settings, stage):
    state = Path(settings['state'])
    mode, intent, policy = network_mode(settings, stage)
    stable_path = state / 'source-refresh-stable.json'
    if mode == 'proxy' and intent == 'proxy':
        digest = healthy_runtime(settings, stage)
        if not digest:
            stable_path.unlink(missing_ok=True)
            return 'waiting for healthy proxy'
        now = time.clock_gettime(time.CLOCK_BOOTTIME)
        binding = dict(boot_id=stage.boot_id(state), digest=digest, policy_version=policy,
                       authorization_epoch=authorization_epoch(state))
        binding.update(stage.routing_binding(settings))
        stable = stage.read_record(stable_path)
        since = stable.get('since')
        if (type(since) not in (int, float) or not 0 <= since <= now
                or any(stable.get(key) != value for key, value in binding.items())):
            stage.atomic_record(stable_path, dict(binding, since=now), mode=0o600)
            since = now
        return 'waiting for stable proxy' if now - since < 90 else None
    stable_path.unlink(missing_ok=True)
    if mode == 'direct' and intent != 'proxy':
        return None
    return 'network protection active'


def schedule_download(settings, stage, *, consume=False, request=False, verified=True):
    state = Path(settings['state'])
    pending = state / 'source-refresh-pending'
    ready = state / 'source-refresh-ready'
    stable = state / 'source-refresh-stable.json'
    with queue_lock(state):
        if not verified:
            stable.unlink(missing_ok=True)
            ready.unlink(missing_ok=True)
        if request:
            pending.touch(mode=0o600)
        if consume:
            ready.unlink(missing_ok=True)
        if not pending.exists():
            if stable.exists() and network_mode(settings, stage)[0] != 'proxy':
                stable.unlink()
            return False
        if (state / 'source-apply.json').exists():
            return False
        try:
            if verified:
                reason = download_gate(settings, stage)
            else:
                reason = ('network protection active' if network_mode(settings, stage)[0] == 'blocked'
                          else 'waiting for healthy proxy')
        except (OSError, ValueError):
            reason = 'waiting for healthy proxy'
            stable.unlink(missing_ok=True)
        if reason is not None:
            ready.unlink(missing_ok=True)
            boot = stage.boot_id(state)
            previous = stage.read_record(state / 'source-fetch.json')
            status = dict(boot_id=boot, result='deferred', reason=reason)
            if any(previous.get(key) != value for key, value in status.items()):
                stage.atomic_record(state / 'source-fetch.json', dict(status, at=time.time()))
            return False
        if consume:
            pending.unlink(missing_ok=True)
        elif not ready.exists():
            ready.touch(mode=0o600)
        return True


def cancel_automatic(settings):
    state = Path(settings['state'])
    with queue_lock(state):
        for name in ('source-refresh-pending', 'source-refresh-ready', 'source-refresh-stable.json',
                     'source-apply.json', 'source-apply-status.json',
                     'source-refresh-attempt.json'):
            (state / name).unlink(missing_ok=True)


def healthy_runtime(settings, stage, *, require_probe=True):
    """Check the serving core, its current authority and optionally its latest probe."""
    binding = serving_runtime(settings, stage, require_probe=require_probe)
    return binding['digest'] if binding else None


def fresh_probe(settings, stage, serving, readiness=None):
    readiness = readiness or module('source_readiness', settings['readiness_tool'])
    health = stage.read_record(Path(settings['state']) / 'health.json')
    scope = health.get('scope')
    requests = scope.get('requests') if isinstance(scope, dict) else None
    paths = {'mixed-tcp'} | ({'fake-ip-tcp'} if settings.get('require_tun') else set())
    if serving.get('routing_requested') == 'proxy-only':
        paths.add('real-address-dns')
    return (health.get('ok') is True
            and all(health.get(key) == value for key, value in serving.items()
                    if key not in ('core_pid', 'authorization_epoch'))
            and isinstance(requests, list) and all(path in requests for path in paths)
            and readiness.fresh(health.get('monotonic_seconds'),
                time.clock_gettime(time.CLOCK_BOOTTIME), settings.get('state_max_age', 120)))


def serving_runtime(settings, stage, *, require_probe=False):
    try:
        state, runtime = Path(settings['state']), Path(settings['runtime'])
        readiness = module('source_readiness', settings['readiness_tool'])
        boot = stage.boot_id(state)
        ready = readiness.readiness(root=state.parent, target='proxy', path='core', boot_id=boot,
            maximum=settings.get('state_max_age', 120),
            verification_maximum=settings.get('verification_max_age', 420))
        if ready.get('ready') is not True:
            return None
        digest = stage.verify(runtime / 'effective', state / 'config-digest',
                              state / 'authorized-config', fast=True)
        binding = dict(boot_id=boot, digest=digest, policy_version=ready['policy_version'],
                       **stage.routing_binding(settings))
        if require_probe and not fresh_probe(settings, stage, binding, readiness):
            return None
        pid = stage.core_pid(settings)
        if type(pid) is not int or pid <= 0:
            return None
        return dict(binding, core_pid=pid, authorization_epoch=authorization_epoch(state))
    except (OSError, ValueError, KeyError, TypeError, AttributeError,
            http.client.HTTPException, subprocess.SubprocessError):
        return None


def source_binding(settings, stage):
    inputs, config = stage.source_input(settings)
    source = stage.source_directory(settings)
    baseline, baseline_id, _ = stage.persistent_source(settings)
    identity = dict(source_id=source.name, generation=str(Path(config).parent),
        candidate=stage.snapshot_digest(Path(config).parent), baseline=baseline_id or None,
        audit_context=stage.audit_context(settings),
        revision=hashlib.sha256(stage.read_input(source, 'registry.json', os.geteuid())).hexdigest(),
        policy=hashlib.sha256(Path(settings['managed_policy']).read_bytes()).hexdigest(),
        validator_policy=hashlib.sha256(Path(os.environ.get(
            'LF_MANAGED_PROXY_POLICY', settings['managed_policy'])).read_bytes()).hexdigest())
    identity.update(stage.routing_binding(settings))
    return inputs, config, baseline, identity


def selection_stamp(path):
    info = path.lstat()
    return [info.st_ino, info.st_ctime_ns]


def application_binding(settings, stage, expected):
    state = Path(settings['state'])
    root = Path(settings['source_root'])
    source = stage.source_directory(settings)
    _, config = stage.prepared_source(settings, expected)
    return dict(boot_id=stage.boot_id(state), source_id=source.name, candidate=expected,
                revision=hashlib.sha256(stage.read_input(source, 'registry.json', os.geteuid())).hexdigest(),
                authorization_epoch=authorization_epoch(state),
                selected=selection_stamp(root / 'selected'), current=selection_stamp(source / 'current'),
                generation=Path(config).parent.name, routing=stage.routing_binding(settings))


def queue_application(settings, stage, expected, at):
    state = Path(settings['state'])
    binding = application_binding(settings, stage, expected)
    with queue_lock(state):
        stage.atomic_record(state / 'source-apply-status.json',
                            dict(boot_id=binding['boot_id'], at=at, result='pending'))
        stage.atomic_record(state / 'source-apply.json', dict(binding=binding, at=at), mode=0o600)


def apply_queued(settings, stage, *, validate=None, activate=None, wait=time.sleep):
    state = Path(settings['state'])
    path = state / 'source-apply.json'

    def try_operator(lock):
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)

    while path.exists():
        request = stage.read_record(path)
        if not request:
            with queue_lock(state):
                if not stage.read_record(path):
                    path.unlink(missing_ok=True)
            continue
        details = {}
        try:
            binding = request['binding']
            at = request['at']
            boot = binding['boot_id']
            result = restart_source(settings, stage, validate, activate, expected=binding['candidate'],
                                    lock_operator=try_operator, request=request, details=details)
        except BlockingIOError:
            result = 'busy'
        except (OSError, ValueError, KeyError, TypeError, http.client.HTTPException, subprocess.SubprocessError):
            at, boot = request.get('at'), stage.boot_id(state)
            result = 'discarded'
        if result == 'busy':
            wait(2)
            continue
        with queue_lock(state):
            if stage.read_record(path) == request:
                path.unlink()
                submitted = result in ('verifying', 'decided', 'accepted', 'names-deferred', 'exit-deferred')
                stage.atomic_record(state / 'source-apply-status.json', dict(
                    at=at, boot_id=boot, decision=result if submitted else 'discarded',
                    result='submitted' if submitted else 'discarded', **details))


def health_rejected(state, stage, digest):
    previous = stage.read_record(state / 'profile-refresh.json')
    pin = stage.read_record(state / 'profile-refresh-pin.json')
    if pin.get('digest') != digest:
        return False
    return (pin.get('health') is True or previous.get('result') in ('rolled_back', 'fallback')
            and previous.get('digest') == digest and previous.get('reason') in
            ('node', 'tun', 'dns', 'obs', 'recent health failure')) and stage.pinned(state, digest)


def serving_catalog(settings, stage, pid):
    """Read current choices from the authenticated core with a bounded timeout."""
    limit = 8 * 1024 * 1024
    try:
        with stage.core_controller(settings, pid) as peer:
            connection = http.client.HTTPConnection('localhost', timeout=1)
            connection.auto_open = False
            connection.sock = peer
            connection.request('GET', '/proxies')
            with connection.getresponse() as response:
                data = response.read(limit + 1)
                if response.status == 200 and len(data) <= limit:
                    return data
    except (OSError, ValueError, http.client.HTTPException):
        pass
    return None


def manual_choices(catalog):
    try:
        return {name: group['now'] for name, group in json.loads(catalog)['proxies'].items()
                if name != 'lf-dns' and group.get('type') == 'Selector'}
    except (TypeError, KeyError, ValueError, AttributeError):
        return None


def retain_choices(settings, stage, pid, choices):
    # The controller serializes this comparison and cache readback with
    # operator writes. It never changes a running selector.
    try:
        with stage.core_controller(settings, pid) as peer:
            connection = http.client.HTTPConnection('localhost', timeout=1)
            connection.auto_open = False
            connection.sock = peer
            body = json.dumps(dict(action='retain', choices=choices))
            connection.request('PUT', '/proxies/lf-remote/selection', body, {'Content-Type': 'application/json'})
            with connection.getresponse() as response:
                return response.status == 200 and json.loads(response.read(128)) == {'retained': True}
    except (OSError, ValueError, http.client.HTTPException):
        return False


def check_candidate(settings, stage, validate, *, serving=None):
    """Return a decision without switching authority or sharing the live cache."""
    if settings.get('routing_state') and stage.read_record(settings['routing_state']).get('chain'):
        raise stage.RefreshError('network protection active')
    state = Path(settings['state'])
    findings, identity, digest = None, None, ''
    phase = 'input unreadable'
    try:
        with tempfile.TemporaryDirectory(prefix='.source-check-',
                                         dir=settings.get('check_directory', state)) as temporary:
            root = Path(temporary)
            stage.private_dir(root, settings['core_gid'])
            candidate = root / 'candidate'
            stage.private_dir(candidate, settings['core_gid'])
            with stage.source_lock(settings, blocking=False) as acquired:
                if not acquired:
                    return None
                inputs, config, baseline, identity = source_binding(settings, stage)
                relative = Path(config).relative_to(inputs['gui_data'])
                raw = stage.read_input(inputs['gui_data'], relative, inputs['desktop_uid'])
                digest = hashlib.sha256(raw).hexdigest()
                phase = 'configuration invalid'
                normalized = stage.config_input(inputs, config, raw)
                phase = 'input unreadable'
                stage.copy_candidate_inputs(inputs, normalized, candidate, settings['core_gid'])
                digest = stage.snapshot_digest(candidate)
                copied_baseline = None
                if baseline is not None:
                    copied_baseline = root / 'baseline'
                    stage.private_dir(copied_baseline, settings['core_gid'])
                    previous = stage.read_input(baseline, 'mihomo.yaml', os.geteuid())
                    stage.write_private(copied_baseline / 'mihomo.yaml', previous, settings['core_gid'])
                comparison = None
                if baseline is not None:
                    comparison = stage.forwarding_comparison(settings, baseline, candidate,
                        compare_names=(serving is not None and identity['baseline'] == serving['digest']
                                       and digest == identity['candidate']))
                if comparison == 'compare-names':
                    data = stage.read_input(baseline, 'source-data.json', os.geteuid())
                    manifest = stage.read_record(baseline / 'source-manifest.json')
                    if (hashlib.sha256(data).hexdigest() != manifest['source_data']
                            or hashlib.sha256(previous).hexdigest() != manifest['yaml']):
                        raise stage.RefreshError('snapshot mismatch')
                    stage.write_private(copied_baseline / 'source-data.json', data, settings['core_gid'])
            phase = 'configuration invalid'
            validate(candidate)
            phase = 'snapshot mismatch'
            if stage.snapshot_digest(candidate) != digest:
                raise stage.RefreshError('snapshot mismatch')
            protect = (serving is not None and settings.get('preserve_exits')
                       and digest != serving['digest']
                       and (comparison != 'identical' or identity['baseline'] != serving['digest']))
            catalog = (serving_catalog(settings, stage, serving['core_pid'])
                       if comparison == 'compare-names' or protect else None)
            if catalog is None:
                findings = stage.run_audit(settings, candidate, copied_baseline)
            else:
                findings = stage.run_audit(settings, candidate, copied_baseline, catalog=catalog)
            retained = findings is not None and findings.pop('exits_preserved', False) is True
            choices = manual_choices(catalog) if protect and retained and identity['baseline'] == serving['digest'] else None
            names_only = (comparison == 'compare-names' and catalog is not None and findings is not None
                          and findings.pop('names_only', False) is True
                          and findings['verdict'] in ('pass', 'warn') and not findings['deny'] and not findings['unknown'])
            if stage.snapshot_digest(candidate) != digest:
                raise stage.RefreshError('snapshot mismatch')
        return dict(accepted=True, digest=digest, binding=identity, findings=findings,
                    equivalent=comparison == 'identical', names_only=names_only,
                    protect=protect, choices=choices)
    except (OSError, ValueError, KeyError, TypeError, AttributeError, subprocess.SubprocessError) as error:
        reason = ('validation timeout' if isinstance(error, subprocess.TimeoutExpired) else
                  str(error) if isinstance(error, stage.RefreshError) and str(error) in stage.REASONS else
                  'input unreadable' if isinstance(error, OSError) else phase)
        return dict(accepted=False, digest=digest, binding=identity, findings=findings, reason=reason)


def selection_status(settings, stage, expected, request):
    state = Path(settings['state'])
    if stage.source_revocation(settings).get('protect'):
        return 'source revocation in progress'
    if (state / 'intent').read_text().strip() != 'proxy':
        return 'proxy intent changed'
    if (state.parent / 'dns-policy/sleeping').exists():
        return 'busy'
    if request is None and expected is not None:
        stage.prepared_source(settings, expected)
    if request is not None and (stage.read_record(state / 'source-apply.json') != request
                                or application_binding(settings, stage, expected) != request['binding']):
        return 'snapshot mismatch'
    if any((state / name).exists() for name in ('profile-refresh-verifying.json',
            'profile-refresh-restart.json', 'profile-refresh-commit.json')):
        pending = stage.read_record(state / 'profile-refresh-verifying.json')
        return 'verifying' if expected is not None and pending.get('digest') == expected else 'busy'
    return None


def finalize_candidate(settings, stage, decision):
    if decision['accepted']:
        baseline = decision['binding']['baseline']
        digest, findings = decision['digest'], decision['findings']
        if health_rejected(Path(settings['state']), stage, digest):
            decision.update(accepted=False, reason='recent health failure')
            return
        stage.auto_approve_semantics(settings, findings, digest, baseline)
        findings, _ = stage.apply_semantic_approval(settings, findings, digest, baseline)
        decision['findings'] = findings
        try:
            stage.enforce_audit(settings, findings)
        except stage.RefreshError as error:
            decision.update(accepted=False, reason=str(error))


def restart_source(settings, stage, validate=None, activate=None, expected=None, lock_operator=None,
                   request=None, details=None):
    state = Path(settings['state'])
    if validate is None:
        def validate(directory):
            log = state / f'{directory.parent.name}.log'
            try:
                stage.validate_snapshot(settings, settings['managed_core'], directory, log)
            finally:
                if log.exists():
                    log.replace(state / 'source-validator.log')
    if activate is None:
        def activate():
            subprocess.run([settings['systemctl'], 'start', settings['guard_service']],
                           check=True, timeout=25)
            stage.restart_core(settings)
    # Capture the service state before looking at the candidate. The parser
    # and content audit run later on private copies with no service locks.
    decision = None
    retained_baseline = None
    with stage.source_lock(settings, blocking=False) as acquired:
        if not acquired:
            return 'busy'
        with (state / 'authorization.lock').open('a') as authorization:
            fcntl.flock(authorization, fcntl.LOCK_EX)
            status = selection_status(settings, stage, expected, request)
            if status:
                return status
            serving = serving_runtime(settings, stage, require_probe=request is not None)
            if request is not None and serving is None:
                # A queued refresh is maintenance, never an implicit C recovery.
                # Wait without locks and revalidate the request on every retry.
                return 'busy'
    if serving is not None:
        settings = dict(settings, _prepare_deadline=time.monotonic() + 11)
        compare_names = (request is not None and settings.get('refresh_policy') == 'auto'
                         and (settings.get('audit_policy') == 'enforce' or settings.get('preserve_exits'))
                         and serving.get('routing_requested', 'rules') == 'rules')
        decision = check_candidate(settings, stage, validate, serving=serving if compare_names else None)
        if decision is None:
            return 'busy'
    with stage.activation_lock(settings):
        with (state / 'operator.lock').open('a') as operator:
            if lock_operator is None:
                fcntl.flock(operator, fcntl.LOCK_EX)
            else:
                lock_operator(operator)
            # A competing network fetch must not hold up mihomo-off behind this lock.
            with stage.source_lock(settings, blocking=False) as acquired:
                if not acquired:
                    return 'busy'
                with (state / 'authorization.lock').open('a') as authorization:
                    fcntl.flock(authorization, fcntl.LOCK_EX)
                    status = selection_status(settings, stage, expected, request)
                    if status:
                        return status
                    if serving_runtime(settings, stage, require_probe=request is not None) != serving:
                        return 'busy'
                    if decision is not None:
                        if decision['binding'] is not None:
                            try:
                                unchanged = source_binding(settings, stage)[3] == decision['binding']
                            except (OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError):
                                unchanged = False
                            if not unchanged:
                                return 'source changed during validation'
                        finalize_candidate(settings, stage, decision)
                        current = serving['digest']
                        if decision['accepted'] and decision['names_only']:
                            # The candidate remains downloaded. Only a real activation
                            # can change the settled snapshot, authority or visible names.
                            return 'names-deferred'
                        equivalent = decision['accepted'] and (decision['digest'] == current or (
                            decision['equivalent'] and current == decision['binding']['baseline']))
                        if equivalent:
                            previous = stage.read_record(state / 'profile-refresh.json')
                            if previous.get('digest') != current or previous.get('result') != 'accepted':
                                stage.audit(state, 'accepted', settings.get('refresh_policy', 'strict'),
                                    current, current, snapshot_at=previous.get('snapshot_at', 0),
                                    findings=decision['findings'])
                            return 'accepted'
                        if decision['accepted'] and decision.get('protect'):
                            if not decision['choices'] or not retain_choices(
                                    settings, stage, serving['core_pid'], decision['choices']):
                                if details is not None:
                                    details['selection_issues'] = stage.selection_issues(
                                        (decision['findings'] or {}).get('selection_issues'),
                                        'cache-unconfirmed' if decision['choices'] else 'selection-unconfirmed')
                                return 'exit-deferred'
                            retained_baseline = serving['digest']
                        if (decision['accepted'] and not equivalent
                                and settings.get('refresh_policy', 'strict') == 'strict'):
                            decision.update(accepted=False, reason='operator authorization required')
                        if not decision['accepted']:
                            previous = stage.read_record(state / 'profile-refresh.json')
                            if decision['digest'] and not stage.pinned(state, decision['digest']):
                                stage.pin_candidate(state, decision['digest'])
                            stage.audit(state, 'fallback' if settings.get('refresh_policy') == 'auto' else 'refused',
                                settings.get('refresh_policy', 'strict'),
                                decision['digest'], current, decision['reason'],
                                previous.get('snapshot_at', 0), decision['findings'])
                            return 'decided'
                # Keep the same source read lock through the unit's revalidation.
                # Release both control locks so off can interrupt a slow restart.
                fcntl.flock(operator, fcntl.LOCK_UN)
                if (state / 'intent').read_text().strip() != 'proxy':
                    return 'proxy intent changed'
                if stage.source_revocation(settings).get('protect'):
                    return 'source revocation is in progress'
                # Only this activation may consume the approved generation. An
                # unrelated restart must not pick up a deferred download.
                permit = state / 'source-activation.json'
                if expected and settings.get('preserve_exits'):
                    stage.atomic_record(permit, dict(candidate=expected, boot_id=stage.boot_id(state),
                        retained_baseline=retained_baseline, manual=request is None, at=time.monotonic()), mode=0o600)
                try:
                    activate()
                finally:
                    if expected and settings.get('preserve_exits'):
                        permit.unlink(missing_ok=True)
                if (state / 'intent').read_text().strip() != 'proxy':
                    return 'proxy intent changed'
        return 'verifying'


def verify_selection(settings, stage, candidate, initial_mode, lock_operator):
    """Wait outside the operator/source locks for this candidate's verdict."""
    state = Path(settings['state'])
    boot, started = stage.boot_id(state), time.time()

    def result(outcome, reason=None):
        source = stage.read_record(state / 'source.json')
        mode = stage.read_record(state / 'state.json').get('mode')
        try:
            authorized = (state / 'authorized-config').read_text().strip()
        except FileNotFoundError:
            authorized = None
        active = source.get('source_id') if (source.get('boot_id') == boot and mode != 'direct'
            and authorized and source.get('snapshot') == authorized) else None
        return dict(result=outcome, reason=reason, active_source=active or None)

    activation_failed = False
    try:
        if initial_mode == 'direct':
            # Use the same protected startup and routing transaction as mihomo-on.
            subprocess.run(['/run/current-system/sw/bin/proxy-control', 'on'], check=True, timeout=120,
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                env=dict(os.environ, LF_SOURCE_GENERATION=candidate))
        else:
            settings = dict(settings, core_gid=grp.getgrnam('mihomo-core').gr_gid)
            deadline = time.monotonic() + 90
            while True:
                decision = restart_source(settings, stage, expected=candidate, lock_operator=lock_operator)
                if decision != 'busy' or time.monotonic() >= deadline:
                    break
                time.sleep(1)
            if decision == 'accepted':
                return result('accepted')
            if decision not in ('verifying', 'decided'):
                return result('refused', decision)
    except stage.RefreshError as error:
        return result('refused', str(error) if str(error) in stage.REASONS else 'snapshot mismatch')
    except (OSError, ValueError, http.client.HTTPException, subprocess.SubprocessError):
        activation_failed = True

    if not activation_failed:
        try:
            subprocess.run([settings['systemctl'], 'start', '--no-block', 'profile-refresh-verify.service'],
                           check=False, timeout=5, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        except (OSError, subprocess.TimeoutExpired):
            pass  # The periodic verifier also owns this transaction.
    deadline = time.monotonic() + 100
    while True:
        audit = stage.read_record(state / 'profile-refresh.json')
        if audit.get('boot_id') == boot:
            for entry in reversed(audit.get('history', [])):
                if entry.get('digest') != candidate or entry.get('at', 0) < started:
                    continue
                verdict = entry.get('result')
                if verdict in ('accepted', 'refused', 'fallback', 'rolled_back'):
                    return result(verdict, entry.get('reason'))
                break
        if activation_failed or (state / 'intent').read_text().strip() != 'proxy':
            return result('refused', 'candidate activation failed' if activation_failed else 'proxy intent changed')
        if time.monotonic() >= deadline:
            return result('pending', 'verification timed out')
        time.sleep(1)


def main():
    if os.geteuid() != 0:
        raise ValueError('source refresh requires root')
    action, path, *arguments = sys.argv[1:]
    settings = json.loads(Path(path).read_text())
    stage = module('source_stage', settings['snapshot_tool'])
    if action == 'schedule':
        state = Path(settings['state'])
        with download_job(state) as idle:
            if idle:
                schedule_download(settings, stage, verified=not arguments)
            elif arguments:
                with queue_lock(state):
                    (state / 'source-refresh-stable.json').unlink(missing_ok=True)
    elif action == 'request':
        state = Path(settings['state'])
        with queue_lock(state):
            (state / 'source-refresh-pending').touch(mode=0o600)
    elif action == 'cancel':
        cancel_automatic(settings)
    elif action == 'apply':
        guard_service, check_directory = arguments
        settings.update(guard_service=guard_service, check_directory=check_directory,
                        core_gid=grp.getgrnam('mihomo-core').gr_gid)
        apply_queued(settings, stage)
    else:
        raise ValueError('unknown source refresh action')


if __name__ == '__main__':
    main()
