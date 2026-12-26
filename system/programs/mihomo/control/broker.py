"""One authenticated desktop request per connection to the root control socket."""

from contextlib import ExitStack, contextmanager
import ctypes
import importlib.util
import json
import os
from pathlib import Path
import re
import select
import socket
import struct
import subprocess
import sys
import syslog


MAX_REQUEST_BYTES = 64 * 1024
SOURCE_ID = re.compile(r'[a-z0-9][a-z0-9-]{0,63}')
DIGEST = re.compile(r'[0-9a-f]{64}')
SESSION_ID = re.compile(r'[a-zA-Z0-9_-]{1,40}')
POLKIT_PREFIX = 'io.github.lfourneen.mihomo.'
SO_PEERPIDFD = getattr(socket, 'SO_PEERPIDFD', 77)
CHAIN_REFUSALS = {
    b'proxy routing: ' + code.encode(): code for code in (
        'ambiguous-chain-rules', 'chain-catalog-changed', 'overlapping-chain-endpoints',
        'chain-node-unavailable', 'single-egress-required', 'incompatible-chain-transport', 'invalid-chain-backup',
    )
}


class Refused(ValueError):
    pass


def json_fields(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise Refused('invalid-request')
        result[key] = value
    return result


def request_fields(request, required=(), optional=()):
    if not set(required) <= request.keys() or request.keys() - {'action', *required, *optional}:
        raise Refused('invalid-request')


def identifier(request, key, pattern, *, required=True):
    if not required and key not in request:
        return None
    value = request.get(key)
    if not isinstance(value, str) or pattern.fullmatch(value) is None:
        raise Refused('invalid-request')
    return value


def peer_session(settings, pidfd):
    systemd = ctypes.CDLL(settings['libsystemd'])
    libc = ctypes.CDLL(None)
    session = ctypes.c_void_p()
    if systemd.sd_pidfd_get_session(pidfd, ctypes.byref(session)) < 0:
        return None
    try:
        return ctypes.string_at(session).decode('ascii')
    finally:
        libc.free(session)


def process_start(pid):
    try:
        stat = Path(f'/proc/{pid}/stat').read_text()
        return stat.rsplit(')', 1)[1].split()[19]
    except (OSError, IndexError):
        return None


def session_properties(settings, identity):
    result = subprocess.run([settings['loginctl'], 'show-session', '-p', 'Active', '-p', 'Remote',
                             '-p', 'LockedHint', '-p', 'User', '-p', 'Seat', '-p', 'Type',
                             '--', identity], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                            timeout=5, check=False, text=True)
    if result.returncode != 0:
        raise Refused('local-session-required')
    return dict(line.split('=', 1) for line in result.stdout.splitlines() if '=' in line)


def active_session(settings, pidfd, uid):
    identity = peer_session(settings, pidfd)
    if identity is not None:
        try:
            props = session_properties(settings, identity)
        except Refused:
            return None, False
        direct = True
    else:
        # Desktop applications in user units can be shared across logins. Only
        # choose a session when this verified user has a single active local
        # login. Ambiguity is not fatal: Polkit can still authorize the exact
        # caller process, with a terminal agent when there is no login session.
        try:
            result = subprocess.run([settings['loginctl'], 'list-sessions', '--no-legend', '--no-pager'],
                                    stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True,
                                    timeout=5, check=True)
        except (OSError, subprocess.SubprocessError):
            return None, False
        candidates = []
        for row in (line.split() for line in result.stdout.splitlines()):
            if len(row) < 2 or row[1] != str(uid):
                continue
            try:
                props = session_properties(settings, row[0])
            except Refused:
                continue
            if (props.get('User') == str(uid) and props.get('Seat')
                    and props.get('Remote') == 'no' and props.get('Active') == 'yes'
                    and props.get('LockedHint') == 'no'
                    and props.get('Type') in ('wayland', 'x11')):
                candidates.append((row[0], props))
        if len(candidates) != 1:
            return None, False
        identity, props = candidates[0]
        direct = False
    if (props.get('User') != str(uid) or props.get('Remote') != 'no' or props.get('Active') != 'yes'
            or props.get('LockedHint') != 'no' or not props.get('Seat')):
        return None, False
    return identity, direct


def session_process(settings, identity, uid):
    """Select a stable user process inside a bound desktop session."""
    result = subprocess.run([settings['loginctl'], 'show-session', '-p', 'Scope', '--', identity],
                            stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                            stderr=subprocess.DEVNULL, text=True, timeout=5, check=False)
    if result.returncode != 0:
        raise Refused('local-session-required')
    fields = dict(line.split('=', 1) for line in result.stdout.splitlines() if '=' in line)
    scope = fields.get('Scope')
    if not isinstance(scope, str) or re.fullmatch(r'[A-Za-z0-9_.@:-]{1,128}', scope) is None:
        raise Refused('local-session-required')
    try:
        processes = (Path('/sys/fs/cgroup/user.slice') / f'user-{uid}.slice' / scope
                     / 'cgroup.procs').read_text().split()
    except OSError:
        raise Refused('authentication-agent-unavailable') from None
    for value in processes:
        if not value.isdigit():
            continue
        pid = int(value)
        try:
            if Path(f'/proc/{pid}').stat().st_uid != uid:
                continue
        except OSError:
            continue
        start_time = process_start(pid)
        if start_time is not None:
            return f'{pid},{start_time},{uid}'
    raise Refused('authentication-agent-unavailable')


@contextmanager
def authorize(settings, peer, pid, uid, authority, expected_session=None):
    # Pin the exact kernel socket peer, including across PID reuse while polkit waits.
    try:
        pidfd = peer.getsockopt(socket.SOL_SOCKET, SO_PEERPIDFD)
    except OSError:
        raise Refused('local-session-required') from None
    try:
        start_time = process_start(pid)
        if start_time is None:
            raise Refused('local-session-required')
        session, direct = active_session(settings, pidfd, uid)
        if expected_session is not None and session != expected_session:
            raise Refused('local-session-required')
        subject = (session_process(settings, session, uid)
                   if expected_session is not None and not direct
                   else f'{pid},{start_time},{uid}')
        events = select.poll()
        events.register(pidfd, select.POLLIN)
        events.register(peer, select.POLLHUP | select.POLLERR)

        def confirm():
            if events.poll(0) or process_start(pid) != start_time or events.poll(0):
                raise Refused('authorization-cancelled')
            if session is not None:
                try:
                    same_session = active_session(settings, pidfd, uid) == (session, direct)
                except Refused:
                    same_session = False
                if not same_session:
                    raise Refused('authorization-cancelled')
            environment = {'LF_DESKTOP_AUTH_UID': str(uid)}
            if session is not None:
                environment['LF_DESKTOP_AUTH_SESSION'] = session
            return environment

        confirm()
        action = POLKIT_PREFIX + authority
        try:
            # Polkit session subjects cannot be checked by this root broker: it
            # has no login session of its own. Use the exact process for CLI and
            # a same-UID member of the bound session for the WebUI instead.
            result = subprocess.run([settings['pkcheck'], '--action-id', action, '--process', subject,
                                     '--allow-user-interaction'],
                                    stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                    stderr=subprocess.DEVNULL, timeout=90, check=False)
            if result.returncode == 2:
                raise Refused('authentication-agent-unavailable')
            if result.returncode == 3:
                raise Refused('authorization-cancelled')
            if result.returncode != 0:
                raise Refused('authorization-denied')
        except subprocess.TimeoutExpired:
            raise Refused('authorization-timeout') from None
        confirm()
        yield confirm
    finally:
        os.close(pidfd)


def run_control(settings, *args, environment=None, output=False, route_approval=None):
    command = [settings['control'], *args]
    if output:
        proc = subprocess.run(command, check=True, stdout=subprocess.PIPE,
                              stderr=subprocess.DEVNULL, timeout=230, env=environment)
        return json.loads(proc.stdout)
    chain = args[0] == 'desktop-chain'
    result = subprocess.run(command, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE if chain else subprocess.DEVNULL,
                            timeout=230, env=environment)
    if result.returncode == 78 and route_approval is not None:
        # The coordinator classified a policy change under operator.lock.
        # Re-run exactly once with the same selection and a fresh session check.
        action = 'allow-rules' if chain and args[1] == 'rules' else 'change-route'
        confirmed = route_approval(action)
        return run_control(settings, *args, environment={**(environment or os.environ), **confirmed()})
    if args[0] in ('desktop-fixed', 'desktop-egress', 'desktop-on', 'desktop-chain'):
        if result.returncode == 77:
            raise Refused('proxy-enable-required')
        if result.returncode == 65:
            if chain:
                # Only the exact preflight codes can cross the root/desktop boundary.
                code = CHAIN_REFUSALS.get(result.stderr.strip(), 'chain-preflight-failed')
                syslog.syslog(syslog.LOG_NOTICE, f'mihomo chain preflight mode={args[1]} result={code}')
                raise Refused(code)
            raise Refused('egress-selection-changed')
    result.check_returncode()
    return {'result': 'applied'}


def chain_request(settings, request, approve):
    backups = {'entry_backup', 'exit_backup', 'identity_backup', 'identity_entry_backup'}
    request_fields(request, ('mode', 'chain', 'binding'), ('entry', 'exit', 'identity', 'identity_entry', 'egress', *backups))
    mode, action = request['mode'], request['chain']
    if (mode not in ('rules', 'proxy-only') or action not in ('on', 'off', 'keep')
            or ('entry' in request) != (action == 'on') or ('exit' in request) != (action == 'on')
            or {'identity', 'identity_entry'} & request.keys() and action == 'off'
            or request.get('identity') == 'follow' and request.get('identity_entry') not in (None, 'follow')
            or 'egress' in request and (action != 'off' or mode != 'proxy-only')):
        raise Refused('invalid-request')
    value = dict(action=action, binding=identifier(request, 'binding', DIGEST))
    for key in backups & request.keys():
        choices = request[key]
        if (action == 'off' or not isinstance(choices, list)
                or any(not isinstance(item, str) or not DIGEST.fullmatch(item) for item in choices)
                or len(set(choices)) != len(choices)):
            raise Refused('invalid-request')
        value[key] = choices
    for key in ('entry', 'exit', 'identity', 'identity_entry'):
        if key in request:
            value[key] = ('follow' if key in ('identity', 'identity_entry') and request[key] == 'follow'
                          else identifier(request, key, DIGEST))
    egress = identifier(request, 'egress', DIGEST, required=False)
    env = {**os.environ, 'LF_CHAIN_REQUEST': json.dumps(value)}
    return run_control(settings, 'desktop-chain', mode, *([egress] if egress else []),
                       environment=env, route_approval=approve)


def fixed_egress(settings, request, command, key, approve=None):
    selected = identifier(request, key, DIGEST)
    binding = identifier(request, 'binding', DIGEST, required=False)
    return run_control(settings, command, selected, *([binding] if binding is not None else []), route_approval=approve)


class SourceControl:
    def __init__(self, settings):
        self.settings = json.loads(Path(settings['source_settings']).read_text())
        spec = importlib.util.spec_from_file_location('local_sources', self.settings['broker'])
        self.broker = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(self.broker)
        self.root = Path(self.settings['root'])
        self.broker.state_root(self.root)
        (self.root / 'sources').mkdir(mode=0o700, exist_ok=True)
        self.manual, self.stage, self.stage_settings = self.broker.refresh_context(self.settings)
        self.state = Path(self.stage_settings['state'])

    def registered(self, identity):
        try:
            return self.broker.source_path(self.root, identity)
        except self.broker.UnregisteredSource:
            raise Refused('source-not-found') from None

    def list(self):
        with (self.root / 'source.lock').open('a') as lock:
            self.broker.acquire(lock)
            return self.broker.list_sources(self.settings, self.root)

    def import_source(self, request, approve):
        request_fields(request, ('id',), ('url', 'definition', 'revision'))
        identity = identifier(request, 'id', SOURCE_ID)
        previous = identifier(request, 'revision', DIGEST, required=False) or 'none'
        if ('url' in request) == ('definition' in request):
            raise Refused('invalid-request')
        raw = request.get('definition', {'subscription': {'url': request.get('url')}})
        if not isinstance(raw, dict) or 'subscription' not in raw or raw.keys() - {'subscription', 'providers'}:
            raise Refused('invalid-request')
        worker = self.broker.load_module('source_definition_worker', self.settings['worker'])
        try:
            data = self.broker.canonical(json.dumps({'id': identity, **raw}))
            source = json.loads(data)
            for spec in (source['subscription'], *source.get('providers', {}).values()):
                for url in [spec['url'], *spec.get('redirects', [])]:
                    worker.endpoint(url)
                worker.request_headers(spec)
        except (KeyError, ValueError, TypeError):
            raise Refused('invalid-source') from None
        with (self.root / 'source.lock').open('a') as lock:
            self.broker.acquire(lock)
            if self.broker.review_definitions(self.root, {identity: data})[0]['previous'] != previous:
                raise Refused('source-changed')
        confirmed = approve('register-source')
        with (self.root / 'source.lock').open('a') as lock:
            self.broker.acquire(lock)
            if self.broker.review_definitions(self.root, {identity: data})[0]['previous'] != previous:
                raise Refused('source-changed')
            chain = self.broker.requested_chain(self.settings)
            revision = self.broker.digest(data)
            if previous != revision and self.broker.chain_uses(chain, identity):
                raise Refused('chain-source-in-use')
            confirmed()
            if previous != revision:
                self.broker.register(self.root, data, revision, previous, chain)
            selected = self.broker.requested_source(self.root)
            queued = selected is not None and selected.name == identity and self.queue_refresh()
        if queued:
            self.start_refresh()
        return dict(result='registered', id=identity, revision=revision, refresh_queued=queued)

    def remove(self, request, approve):
        request_fields(request, ('id',), ('revision',))
        identity = identifier(request, 'id', SOURCE_ID)
        revision = identifier(request, 'revision', DIGEST, required=False)
        with (self.root / 'source.lock').open('a') as lock:
            self.broker.acquire(lock)
            pending = self.broker.pending_revocation(self.root)
            expected = (pending['revision'] if pending.get('source_id') == identity else
                        self.broker.digest(self.broker.read_private(self.registered(identity) / 'registry.json')))
            if revision is not None and revision != expected:
                raise Refused('source-changed')
        confirmed = approve('revoke-source')
        return self.broker.revoke_source(self.settings, self.root, identity, expected, confirm=confirmed)

    def queue_refresh(self):
        if self.broker.requested_chain(self.settings):
            return False
        mode, intent, policy = self.manual.network_mode(self.stage_settings, self.stage)
        if not (mode == 'direct' and intent != 'proxy' or mode == 'proxy' and intent == 'proxy'):
            return False
        with self.manual.queue_lock(self.state):
            source = self.broker.requested_source(self.root)
            attempt = self.stage.read_record(self.state / 'source-refresh-attempt.json')
            if source is not None and attempt.get('result') == 'fetching':
                binding = self.broker.attempt_binding(source, self.manual, self.stage, self.stage_settings)
                binding.update(policy_version=policy, authorization_epoch=self.manual.authorization_epoch(self.state))
                if all(attempt.get(key) == value for key, value in binding.items()):
                    with self.manual.download_job(self.state) as idle:
                        if not idle:
                            return True
            (self.state / 'source-refresh-pending').touch(mode=0o600, exist_ok=True)
        return True

    def start_refresh(self):
        subprocess.run([self.settings['systemctl'], 'start', '--no-block', 'mihomo-source-download.service'],
                       check=True, timeout=5, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

    def use(self, request, approve):
        request_fields(request, ('id',), ('revision',))
        identity = identifier(request, 'id', SOURCE_ID)
        revision = identifier(request, 'revision', DIGEST, required=False)
        with (self.root / 'source.lock').open('a') as lock:
            self.broker.acquire(lock)
            path = self.registered(identity)
            expected = self.broker.digest(self.broker.read_private(path / 'registry.json'))
            if revision is not None and expected != revision:
                raise Refused('source-changed')
        confirmed = approve('select-source')
        with (self.root / 'source.lock').open('a') as lock:
            self.broker.acquire(lock)
            path = self.registered(identity)
            if self.broker.digest(self.broker.read_private(path / 'registry.json')) != expected:
                raise Refused('source-changed')
            mode, intent, _ = self.manual.network_mode(self.stage_settings, self.stage)
            if self.broker.requested_chain(self.settings) and (
                    mode == 'proxy' or self.broker.requested_source(self.root) is not None):
                raise Refused('chain-source-in-use')
            confirmed()
            if mode == 'proxy' and intent == 'proxy':
                manual, stage, stage_settings, candidate, initial = self.broker.prepare_manual(
                    self.settings, self.root, lock, identity, expected, protect_network=True)
            elif mode in ('direct', 'blocked'):
                result = self.broker.select_registered(self.settings, self.root, identity, expected)
                if self.queue_refresh():
                    self.start_refresh()
                return result
            else:
                raise Refused('network-state-unavailable')
        result = manual.verify_selection(stage_settings, stage, candidate, initial, self.broker.acquire)
        return dict(requested_source=identity, **result)

    def refresh(self):
        with (self.root / 'source.lock').open('a') as lock:
            self.broker.acquire(lock)
            if self.broker.requested_source(self.root) is None:
                raise Refused('source-not-selected')
            if self.broker.requested_chain(self.settings):
                raise Refused('chain-source-in-use')
            if not self.queue_refresh():
                raise Refused('recovery-required')
        self.start_refresh()
        return {'result': 'queued'}

    def recovery_target(self):
        with (self.root / 'source.lock').open('a') as lock:
            self.broker.acquire(lock)
            path = self.broker.recovery_source(self.root)
            revision = self.broker.digest(self.broker.read_private(path / 'registry.json'))
        return path.name, revision


def dispatch(settings, request, approve):
    if not isinstance(request, dict) or not isinstance(request.get('action'), str):
        raise Refused('invalid-request')
    action = request['action']
    if action == 'source.import':
        return SourceControl(settings).import_source(request, approve)
    if action == 'source.revoke':
        return SourceControl(settings).remove(request, approve)
    if action == 'source.use':
        return SourceControl(settings).use(request, approve)
    if action in ('source.list', 'source.refresh'):
        request_fields(request)
        sources = SourceControl(settings)
        return sources.list() if action == 'source.list' else sources.refresh()
    if action == 'proxy.on':
        request_fields(request)
        confirmed = approve('allow-proxy')
        return run_control(settings, 'desktop-on', environment={**os.environ, **confirmed()})
    if action == 'proxy.off':
        request_fields(request)
        confirmed = approve('allow-direct')
        return run_control(settings, 'off', environment={**os.environ, **confirmed()})
    if action == 'chain.list':
        request_fields(request)
        return run_control(settings, 'chain-list', output=True)
    if action == 'proxy.routing':
        if 'chain' in request:
            return chain_request(settings, request, approve)
        request_fields(request, ('mode',), ('egress', 'binding'))
        if request['mode'] == 'rules' and 'egress' not in request and 'binding' not in request:
            confirmed = approve('allow-rules')
            return run_control(settings, 'routing', 'rules', environment={**os.environ, **confirmed()})
        if request['mode'] == 'proxy-only':
            return fixed_egress(settings, request, 'desktop-fixed', 'egress', approve)
        raise Refused('invalid-request')
    if action == 'proxy.recover':
        request_fields(request, ('cached',))
        if type(request['cached']) is not bool:
            raise Refused('invalid-request')
        if request['cached']:
            return run_control(settings, 'recover', '--cached')
        sources = SourceControl(settings)
        identity, revision = sources.recovery_target()
        confirmed = approve('download-recovery')
        if sources.recovery_target() != (identity, revision):
            raise Refused('source-changed')
        return run_control(settings, 'recover', environment={
            **os.environ, **confirmed(), 'LF_DESKTOP_RECOVERY_SOURCE': identity, 'LF_DESKTOP_RECOVERY_REVISION': revision})
    if action == 'egress.list':
        request_fields(request)
        return run_control(settings, 'egress', 'desktop-list', output=True)
    if action == 'egress.use':
        request_fields(request, ('id',), ('binding',))
        return fixed_egress(settings, request, 'desktop-egress', 'id')
    if action == 'egress.delay':
        request_fields(request, ('binding',), ('id',))
        binding = identifier(request, 'binding', DIGEST)
        identity = identifier(request, 'id', DIGEST, required=False)
        if settings.get('routing') is None:
            raise Refused('unknown-action')
        command = [settings['routing'], 'probe-egress', binding]
        if identity is not None:
            command.append(identity)
        proc = subprocess.run(command, check=True, capture_output=True, timeout=55)
        result = json.loads(proc.stdout)
        if 'error' in result:
            raise Refused(result['error'])
        return result
    raise Refused('unknown-action')


def speed_request(settings, peer, pid, uid, session, request):
    # Call back the paired console, not a URL or a socket supplied by the request.
    if not session or not settings.get('routing'):
        raise Refused('local-session-required')
    fixed, path = 'id' in request, 'entry' in request
    selector = ('entry', 'binding') if path else ('id', 'binding') if fixed else ('name',)
    optional = ('exit', 'more') if path else ('more',) if fixed else ()
    request_fields(request, ('ticket', 'generation', 'direction', 'sample', *selector), optional)
    ticket = identifier(request, 'ticket', DIGEST)
    identifier(request, 'generation', DIGEST)
    if path:
        identifier(request, 'entry', DIGEST)
        identifier(request, 'binding', DIGEST)
        identifier(request, 'exit', DIGEST, required=False)
        if request['sample'] != 'batch':
            raise Refused('invalid-request')
    elif fixed:
        identifier(request, 'id', DIGEST)
        identifier(request, 'binding', DIGEST)
    elif (not isinstance(request['name'], str) or not 0 < len(request['name']) <= 256
          or any(ord(c) < 32 or ord(c) == 127 for c in request['name'])):
        raise Refused('invalid-request')
    if 'more' in request:
        extra = request['more']
        if (request['direction'] != 'delay' or request['sample'] != 'batch'
                or not isinstance(extra, list) or not 1 <= len(extra) <= 11
                or not all(isinstance(i, str) and DIGEST.fullmatch(i) for i in extra)):
            raise Refused('invalid-request')
    if (request['direction'] not in ('upload', 'download') and not ((path or fixed) and request['direction'] == 'delay')
            and not (path and request['direction'] == 'web-delay')
            or request['sample'] not in ('single', 'batch')):
        raise Refused('invalid-request')
    props = session_properties(settings, session)
    if (props.get('User') != str(uid) or props.get('Remote') != 'no' or not props.get('Seat')
            or props.get('Active') != 'yes' or props.get('LockedHint') != 'no'
            or props.get('Type') not in ('wayland', 'x11')):
        raise Refused('local-session-required')
    with socket.socket(socket.AF_UNIX) as callback:
        callback.settimeout(2)
        # ProtectHome hides /run/user. Keep that boundary intact.
        callback.connect(f'\0lf-mihomo-speed-{uid}-{pid}')
        owner = struct.unpack('3i', callback.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, 12))
        if owner[:2] != (pid, uid):
            raise Refused('session-required')
        callback.sendall(b'speed ' + ticket.encode() + b'\n')
        if callback.recv(4) != b'ok\n':
            raise Refused('session-required')
    payload = {key: value for key, value in request.items() if key not in ('ticket', 'action')}
    if path or fixed:
        with socket.socket(socket.AF_UNIX) as worker:
            worker.settimeout(40)
            worker.connect('/run/mihomo-chain-measure.sock')
            worker.sendall(json.dumps(payload).encode() + b'\n')
            ready, _, _ = select.select([worker, peer], [], [], 40)
            if peer in ready or worker not in ready:
                raise Refused('speed-cancelled')
            with worker.makefile('rb') as reader:
                result = json.loads(reader.readline(4096))
    else:
        fd = peer.fileno()
        proc = subprocess.run([settings['routing'], 'probe-speed', str(fd)], pass_fds=(fd,),
                              input=json.dumps(payload).encode(), check=True, capture_output=True, timeout=50)
        result = json.loads(proc.stdout)
    if 'error' in result:
        raise Refused(result['error'])
    return result


def serve(settings, peer):
    pid, uid, _ = struct.unpack('3i', peer.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, 12))
    if pid <= 0 or uid != settings['desktop_uid']:
        return
    try:
        peer.settimeout(5)
        with peer.makefile('rb') as reader:
            data = reader.readline(MAX_REQUEST_BYTES + 1)
        if not data.endswith(b'\n') or len(data) > MAX_REQUEST_BYTES:
            raise Refused('invalid-request')
        try:
            request = json.loads(data, object_pairs_hook=json_fields)
        except (UnicodeError, ValueError, RecursionError):
            raise Refused('invalid-request') from None

        expected_session = request.pop('_session', None) if isinstance(request, dict) else None
        if expected_session is not None and (not isinstance(expected_session, str)
                                            or SESSION_ID.fullmatch(expected_session) is None):
            raise Refused('invalid-request')
        with ExitStack() as approvals:
            def approve(authority):
                return approvals.enter_context(authorize(settings, peer, pid, uid, authority, expected_session))

            if isinstance(request, dict) and request.get('action') == 'speed.measure':
                result = speed_request(settings, peer, pid, uid, expected_session, request)
            else:
                result = dispatch(settings, request, approve)
        reply = dict(ok=True, result=result)
    except Refused as error:
        reply = dict(ok=False, error=str(error))
    except (OSError, ValueError, TypeError, KeyError, IndexError, subprocess.SubprocessError):
        # Never echo input, output, argument vectors or diagnostics containing credentials.
        reply = dict(ok=False, error='operation-failed')
    try:
        peer.sendall(json.dumps(reply, ensure_ascii=True).encode() + b'\n')
    except OSError:
        pass


if __name__ == '__main__':
    with socket.socket(fileno=os.dup(0)) as connection:
        serve(json.loads(Path(sys.argv[1]).read_text()), connection)
