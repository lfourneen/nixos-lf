"""Root-only source registration and publication. Secrets never enter argv/logs."""
import argparse
from contextlib import contextmanager, nullcontext
import fcntl
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import re
import resource
import shutil
import stat
import subprocess
import sys
import tempfile
import time


def digest(data):
    return hashlib.sha256(data).hexdigest()


def read_private(path, maximum=1024 * 1024):
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, 'rb') as stream:
        info = os.fstat(stream.fileno())
        if not stat.S_ISREG(info.st_mode) or info.st_uid != 0 or info.st_mode & 0o077 or info.st_size > maximum:
            raise ValueError('root-private regular file required')
        data = stream.read(maximum + 1)
        if len(data) > maximum:
            raise ValueError('input size')
        return data


def sync_directory(path):
    fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def atomic(path, data, mode=0o600):
    fd, name = tempfile.mkstemp(prefix='.new-', dir=path.parent)
    try:
        with os.fdopen(fd, 'wb') as stream:
            os.fchmod(stream.fileno(), mode)
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(name, path)
        sync_directory(path.parent)
    finally:
        Path(name).unlink(missing_ok=True)


def canonical(data):
    value = json.loads(data)
    if not isinstance(value, dict) or set(value) - {'id', 'subscription', 'providers', 'gui-profile'}:
        raise ValueError('registry fields')
    if not isinstance(value.get('id'), str) or not re.fullmatch('[a-z0-9][a-z0-9-]{0,63}', value['id']):
        raise ValueError('source id')
    if 'gui-profile' in value and (not isinstance(value['gui-profile'], str) or
            not re.fullmatch('[A-Za-z0-9_-]{1,128}', value['gui-profile'])):
        raise ValueError('GUI profile uid')
    if not isinstance(value.get('providers', {}), dict):
        raise ValueError('providers')
    specs = [value['subscription'], *value.get('providers', {}).values()]
    for spec in specs:
        if not isinstance(spec, dict) or set(spec) - {'url', 'headers', 'redirects', 'user-agent'}:
            raise ValueError('endpoint fields')
        if not isinstance(spec.get('url'), str) or not spec['url'].startswith('https://'):
            raise ValueError('https endpoint required')
        if not isinstance(spec.get('redirects', []), list) or len(spec.get('redirects', [])) > 4:
            raise ValueError('redirect registration')
        agent = spec.get('user-agent', 'clash.meta')
        if not isinstance(agent, str) or not 1 <= len(agent) <= 256 or any(not 32 <= ord(c) < 127 for c in agent):
            raise ValueError('user agent')
    return json.dumps(value, sort_keys=True, separators=(',', ':'), ensure_ascii=True).encode()


class DefinitionError(ValueError):
    pass


def definitions(data, identity=None):
    """Read a private catalog without changing any per-source revision format."""
    def unique_fields(pairs):
        value = {}
        for key, item in pairs:
            if key in value:
                raise DefinitionError('duplicate JSON field in source definition')
            value[key] = item
        return value
    value = json.loads(data, object_pairs_hook=unique_fields)
    entries = value['sources'] if isinstance(value, dict) and set(value) == {'sources'} else [value]
    if not isinstance(entries, list) or not 1 <= len(entries) <= 256:
        raise DefinitionError('source catalog requires 1 to 256 definitions')
    result, mappings = {}, set()
    for entry in entries:
        raw = canonical(json.dumps(entry))
        source_id = entry['id']
        if source_id in result:
            raise DefinitionError('duplicate source id in source catalog')
        mapping = entry.get('gui-profile')
        if mapping and mapping in mappings:
            raise DefinitionError('duplicate GUI mapping in source catalog')
        if mapping:
            mappings.add(mapping)
        result[source_id] = raw
    if identity is not None:
        if identity not in result:
            raise DefinitionError('requested source id is absent from definition')
        return {identity: result[identity]}
    return result


def review_definitions(root, values):
    result = []
    for identity, data in values.items():
        path = root / 'sources' / identity
        if path.is_symlink():
            raise ValueError('source directory')
        current = digest(read_private(path / 'registry.json')) if (path / 'registry.json').exists() else 'none'
        result.append({'source_id': identity, 'digest': digest(data), 'previous': current})
    return result


def registration(values):
    if len(values) != 1:
        raise DefinitionError('source catalog contains multiple entries; register with --id SOURCE_ID')
    return next(iter(values.values()))


def state_root(path):
    path.mkdir(mode=0o700, parents=True, exist_ok=True)
    info = path.lstat()
    if not stat.S_ISDIR(info.st_mode) or info.st_uid != 0 or info.st_mode & 0o077:
        raise ValueError('invalid source state directory')


class UnregisteredSource(ValueError):
    pass


def source_path(root, identity):
    if not isinstance(identity, str) or not re.fullmatch('[a-z0-9][a-z0-9-]{0,63}', identity):
        raise ValueError('source id')
    path = root / 'sources' / identity
    if path.is_symlink() or not path.is_dir():
        raise UnregisteredSource('unregistered source')
    if json.loads(read_private(path / 'registry.json'))['id'] != identity:
        raise ValueError('source identity')
    return path


def selected(root):
    target = (root / 'selected').resolve(strict=True)
    if target.parent != root / 'sources' or source_path(root, target.name) != target:
        raise ValueError('invalid source selection')
    return target


def requested_source(root):
    return selected(root) if (root / 'selected').is_symlink() else None


def pending_revocation(root):
    try:
        return json.loads(read_private(root / 'revoking.json'))
    except FileNotFoundError:
        return {}


def select(root, path):
    (path / 'review.json').unlink(missing_ok=True)
    temporary = root / '.selected'
    temporary.unlink(missing_ok=True)
    temporary.symlink_to(Path('sources') / path.name)
    temporary.replace(root / 'selected')
    sync_directory(root)


def migrate(root):
    """Copy the legacy single source before atomically selecting its new home."""
    (root / 'sources').mkdir(mode=0o700, exist_ok=True)
    migrated = root / 'registry-migrated'
    if migrated.exists() or not (root / 'registry.json').exists():
        return
    if (root / 'selected').is_symlink():
        atomic(migrated, b'1\n')
        return
    identity = json.loads(read_private(root / 'registry.json'))['id']
    if not isinstance(identity, str) or not re.fullmatch('[a-z0-9][a-z0-9-]{0,63}', identity):
        raise ValueError('legacy source id')
    destination = root / 'sources' / identity
    if not destination.exists():
        pending = Path(tempfile.mkdtemp(prefix='.migrate-', dir=root / 'sources'))
        try:
            for name in ('registry.json', 'generations', 'approval.json', 'status.json', 'approved'):
                old = root / name
                if old.is_dir() and not old.is_symlink():
                    shutil.copytree(old, pending / name)
                elif old.is_file() and not old.is_symlink():
                    shutil.copy2(old, pending / name)
            if (root / 'current').is_symlink():
                old = (root / 'current').resolve(strict=True)
                if old.parent != root / 'generations' or not re.fullmatch('[0-9a-f]{64}', old.name):
                    raise ValueError('legacy generation')
                (pending / 'current').symlink_to(Path('generations') / old.name)
            pending.rename(destination)
        finally:
            if pending.exists():
                shutil.rmtree(pending)
    select(root, source_path(root, identity))
    atomic(migrated, b'1\n')


def copy_source_state(source, destination, root):
    info = source.lstat()
    if info.st_uid != os.geteuid() or (not stat.S_ISLNK(info.st_mode) and info.st_mode & 0o022):
        raise ValueError('invalid legacy source ownership')
    if stat.S_ISLNK(info.st_mode):
        target = Path(os.readlink(source))
        allowed = ('sources' if source.name == 'selected' and source.parent == root else
                   'generations' if source.name == 'current' else None)
        if allowed is None or target.parent not in (Path(allowed), source.parent / allowed):
            raise ValueError('invalid legacy source link')
        checked = source.resolve(strict=True)
        if checked.parent != source.parent / allowed or not checked.is_dir():
            raise ValueError('invalid legacy source link target')
        pattern = r'[a-z0-9][a-z0-9-]{0,63}' if allowed == 'sources' else r'[0-9a-f]{64}'
        if not re.fullmatch(pattern, target.name):
            raise ValueError('invalid legacy source link identity')
        destination.symlink_to(Path(allowed) / target.name)
    elif stat.S_ISDIR(info.st_mode):
        destination.mkdir(mode=0o700)
        for item in source.iterdir():
            if not item.name.startswith(('.new-', '.pending-', '.migrate-')):
                copy_source_state(item, destination / item.name, root)
        sync_directory(destination)
    elif stat.S_ISREG(info.st_mode):
        with source.open('rb') as stream, destination.open('xb') as output:
            os.fchmod(output.fileno(), 0o600)
            shutil.copyfileobj(stream, output)
            output.flush()
            os.fsync(output.fileno())
    else:
        raise ValueError('invalid legacy source state type')


def migrate_store(root, legacy):
    """Publish a private, restartable copy without changing the rollback registry."""
    marker = root / '.store-imported'
    staged = root / '.store-import'
    entries = ('sources', 'registry.json', 'registry-migrated', 'generations', 'approved',
               'approval.json', 'status.json', 'current', 'revoking.json', 'selected')
    state_root(root)
    with (root / 'source.lock').open('a') as lock:
        acquire(lock)
        if marker.exists():
            return
        if legacy == root:
            atomic(marker, b'1\n')
            return
        if not staged.exists():
            if any(os.path.lexists(root / name) for name in entries):
                raise ValueError('new source store already initialized')
            if not legacy.exists():
                atomic(marker, b'1\n')
                return
            info = legacy.lstat()
            if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.geteuid() or info.st_mode & 0o077:
                raise ValueError('legacy source directory is not private')
            old_lock = legacy / 'source.lock'
            try:
                fd = os.open(old_lock, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
            except FileNotFoundError:
                fd = None
            with (os.fdopen(fd, 'r') if fd is not None else nullcontext()) as previous:
                if previous is not None:
                    old_info = os.fstat(previous.fileno())
                    if not stat.S_ISREG(old_info.st_mode) or old_info.st_uid != os.geteuid() or old_info.st_mode & 0o022:
                        raise ValueError('legacy source lock is not trusted')
                    acquire(previous, fcntl.LOCK_SH)
                with tempfile.TemporaryDirectory(prefix='.store-copy-', dir=root) as directory:
                    pending = Path(directory)
                    for name in entries:
                        old = legacy / name
                        if os.path.lexists(old):
                            copy_source_state(old, pending / name, legacy)
                    sync_directory(pending)
                    pending.rename(staged)
                    sync_directory(root)
        state_root(staged)
        for name in entries:
            pending = staged / name
            if os.path.lexists(pending):
                if os.path.lexists(root / name):
                    raise ValueError('source store import conflicts with existing state')
                pending.rename(root / name)
                sync_directory(root)
                sync_directory(staged)
        atomic(marker, b'1\n')
        staged.rmdir()
        sync_directory(root)


def register(root, data, expected, previous):
    identity = json.loads(data)['id']
    if pending_revocation(root).get('source_id') == identity:
        raise ValueError('finish revoking this source before registering it again')
    path = root / 'sources' / identity
    if path.is_symlink():
        raise ValueError('source directory')
    current = digest(read_private(path / 'registry.json')) if (path / 'registry.json').exists() else 'none'
    if expected != digest(data) or previous != current:
        raise ValueError('source approval does not match current revision and reviewed candidate')
    mapping = json.loads(data).get('gui-profile')
    for other in (root / 'sources').iterdir():
        if other != path and not other.is_symlink() and re.fullmatch('[a-z0-9][a-z0-9-]{0,63}', other.name):
            if mapping and json.loads(read_private(other / 'registry.json')).get('gui-profile') == mapping:
                raise ValueError('GUI mapping already registered')
    state_root(path)
    atomic(path / 'registry.json', data)
    # A crash after registration cannot authorize the old download: stage also
    # binds its manifest to this exact registry revision.
    for name in ('current', 'approval.json', 'review.json', 'status.json'):
        (path / name).unlink(missing_ok=True)
    if not (root / 'selected').is_symlink():
        select(root, path)


def publish_fetch(settings, result, phase=None, reason=None, http_status=None, *, at=None):
    try:
        _publish_fetch(settings, result, phase, reason, http_status, at)
    except (OSError, ValueError, KeyError, TypeError):
        pass  # A missing diagnostic directory must not block the downloader.


def _publish_fetch(settings, result, phase, reason, http_status, at):
    """Separate download outcome from the runtime's import/health decision."""
    if not settings.get('stageSettings'):
        return
    state = Path(json.loads(Path(settings['stageSettings']).read_text())['state'])
    if not state.is_dir():
        return
    value = dict(at=time.time() if at is None else at, boot_id=(state / 'boot-id').read_text().strip(), result=result)
    if phase in ('fetch', 'parse', 'render', 'pin-addresses', 'worker'):
        value['phase'] = phase
    if reason in FETCH_REASONS:
        value['reason'] = reason
    if type(http_status) is int and 100 <= http_status <= 599:
        value['http_status'] = http_status
    atomic(state / 'source-fetch.json', (json.dumps(value) + '\n').encode(), mode=0o644)


def refresh(settings, root, *, downloaded=None):
    publish_fetch(settings, 'fetching')
    try:
        generation = refresh_generation(settings, root)
        at = time.time()
        if downloaded is not None:
            downloaded(generation, at)
    except SourceFailure as error:
        publish_fetch(settings, 'failed', error.phase, error.reason, error.http_status)
        raise
    except RequestChanged:
        publish_fetch(settings, 'discarded')
        raise
    except Exception:
        publish_fetch(settings, 'failed', 'worker', 'worker failure')
        raise
    publish_fetch(settings, 'downloaded', at=at)
    return generation


@contextmanager
def download_window(settings):
    lock = settings.get('_fetch_lock')
    if lock is None:
        yield
        return
    # Never queue another download while holding the publication lock: the
    # first worker must reacquire that lock before it can finish.
    with (Path(settings['root']) / 'download.lock').open('a') as download:
        try:
            fcntl.flock(download, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise TimeoutError('another source download is in progress') from None
        # Keep the selected registration fixed throughout a direct recovery.
        if settings.get('_recover'):
            yield
            return
        fcntl.flock(lock, fcntl.LOCK_UN)
        try:
            yield
        finally:
            acquire(lock)


def authorized_sources(settings):
    """Registered sources allowed to drop unlisted insecure leaves on import.

    Missing, unreadable or invalid input authorizes nothing, so the import
    stays strict rather than silently sanitizing.
    """
    path = settings.get('insecure_sources')
    if not path:
        return set()
    try:
        lines = Path(path).read_text(encoding='utf-8').split('\n')
    except (OSError, UnicodeError):
        return set()
    values = {line.strip() for line in lines} - {''}
    return values if all(re.fullmatch('[a-z0-9][a-z0-9-]{0,63}', value) for value in values) else set()


def renderer_settings(settings):
    return dict(forced_domains=settings['forced_domains'], probe_domains=settings.get('probe_domains', []),
                remote_only_catchall=settings.get('remote_only_catchall', False))


def select_generation(root, directory):
    temporary = root / '.current'
    temporary.unlink(missing_ok=True)
    temporary.symlink_to(directory.relative_to(root))
    temporary.replace(root / 'current')


CACHE_REFUSALS = {
    'no-download': 'no cached download for the selected source',
    'already-accepted': 'cached download is already the accepted snapshot',
    'registration-changed': 'source revision revoked or selection changed',
    'policy-mismatch': 'cached download does not match the active routing policy',
    'damaged-cache': 'cached download is missing or damaged',
}


class CacheUnavailable(DefinitionError):
    def __init__(self, code):
        self.code = code
        super().__init__(CACHE_REFUSALS[code])


def cached_generation(root, stage, stage_settings, *, apply=True):
    """Check the actual downloaded generation independently of the current symlink."""
    try:
        status = json.loads(stage.read_input(root, 'status.json', 0))
    except FileNotFoundError:
        raise CacheUnavailable('no-download') from None
    except (OSError, ValueError):
        raise CacheUnavailable('damaged-cache') from None
    identity = status.get('generation') if isinstance(status, dict) else None
    if not isinstance(identity, str) or not re.fullmatch('[a-f0-9]{64}', identity) or status.get('state') != 'fetched':
        raise CacheUnavailable('damaged-cache')
    try:
        directory, manifest = stage.registered_generation(root, root / 'generations' / identity)
        assets = manifest.get('assets', {})
        if not isinstance(assets, dict) or assets.keys() - stage.ASSETS.keys():
            raise ValueError('invalid cached assets')
        expected = stage.snapshot_digest(directory, assets | {'source-data.json': manifest.get('source_data')})
    except stage.SourceRevisionChanged:
        raise CacheUnavailable('registration-changed') from None
    except (OSError, ValueError, TypeError, AttributeError):
        raise CacheUnavailable('damaged-cache') from None
    try:
        if (manifest.get('local_routing') or manifest.get('policy') != stage.validator_policy_digest(stage_settings)
                or not stage.matches_source_policy(stage_settings, directory, manifest)):
            raise CacheUnavailable('policy-mismatch')
        approved = stage.approved_root(stage_settings, root)
        accepted = stage.read_record(approved / 'settled.json').get('digest')
    except stage.RefreshError:
        raise CacheUnavailable('policy-mismatch') from None
    if accepted == expected:
        raise CacheUnavailable('already-accepted')
    if isinstance(accepted, str) and re.fullmatch('[a-f0-9]{64}', accepted):
        baseline = approved / accepted
        previous = stage.read_record(baseline / 'source-manifest.json')
        # Local routing renders can have different provenance with identical inputs.
        if previous and all(previous.get(key) == manifest.get(key)
                            for key in ('source_id', 'revision', 'yaml', 'source_data', 'assets')):
            try:
                same = not baseline.is_symlink() and stage.snapshot_digest(baseline) == accepted
            except (OSError, ValueError):
                same = False
            if same:
                raise CacheUnavailable('already-accepted')
    if apply:
        select_generation(root, directory)
    return expected


def recovery_source(root, revision=None, identity=None):
    try:
        source = selected(root)
        if (identity is not None and identity != source.name
                or pending_revocation(root).get('source_id') == source.name
                or revision is not None and digest(read_private(source / 'registry.json')) != revision):
            raise ValueError('registration changed')
        return source
    except (OSError, ValueError, KeyError):
        raise CacheUnavailable('registration-changed') from None


def check_recovery_cache(settings, root, revision=None, *, apply=False):
    _, stage, stage_settings = refresh_context(settings)
    state = Path(stage_settings['state'])
    routing = stage.read_record(state / 'routing.json')
    outcome = None
    try:
        candidate = cached_generation(recovery_source(root, revision, os.environ.get('LF_DESKTOP_RECOVERY_SOURCE')),
                                      stage, stage_settings, apply=apply)
        outcome = 'eligible'
        return candidate
    except CacheUnavailable as error:
        outcome = error.code
        raise
    finally:
        if outcome is not None:
            stage.atomic_record(state / 'source-recovery-cache.json', dict(result=outcome,
                **{key: routing.get(key) for key in ('boot_id', 'routing_epoch', 'routing_policy_digest')}))


def refresh_generation(settings, root):
    source_store = Path(settings.get('root', root))
    selection_path = source_store / 'selected' if settings.get('_fetch_lock') is not None else None
    registration = root / 'registry.json'
    raw = read_private(registration)
    revision = file_stamp(registration)
    selection = file_stamp(selection_path) if selection_path is not None else None
    registry = json.loads(raw)
    if pending_revocation(source_store).get('source_id') == registry['id']:
        raise RequestChanged('source revocation is in progress')
    policy_bytes = Path(settings['policy']).read_bytes()
    routing = Path(settings['routing_state']).read_bytes() if settings.get('routing_state') else None
    request = dict(registry=registry, policy=json.loads(policy_bytes),
                              egress_id=json.loads(routing).get('egress_requested') if routing else None,
                              resolver=settings.get('resolver'),
                              sanitize_insecure=registry['id'] in authorized_sources(settings),
                              **renderer_settings(settings))
    argv = [settings['setpriv'], '--reuid=clash-fetch', '--regid=clash-fetch', '--clear-groups',
            '--bounding-set=-all', '--inh-caps=-all', '--ambient-caps=-all', '--no-new-privs',
            settings['python'], '-I', settings['worker']]
    def limits():
        resource.setrlimit(resource.RLIMIT_FSIZE, (48 * 1024 * 1024,) * 2)
        resource.setrlimit(resource.RLIMIT_NOFILE, (64, 64))
    with download_window(settings):
        recovery = nullcontext()
        if settings.get('_recover'):
            options = settings['recovery']
            worker = load_module('source_recovery_worker', settings['worker'])
            nat64 = request['policy'].get('lf-private-targets', {}).get('nat64-prefixes', ())
            recovery = load_module('source_recovery', options['module']).open_recovery(options, worker, registry, nat64)
            request['resolver'] = options['resolver']
        with recovery as pinned, tempfile.TemporaryFile() as output:
            if pinned is not None:
                request['pinned_downloads'] = pinned
            process = subprocess.run(argv, input=json.dumps(request).encode(), stdout=output, stderr=subprocess.DEVNULL,
                                    timeout=50, env={'PATH': '', 'SSL_CERT_FILE': settings['ca']}, preexec_fn=limits)
            output.seek(0)
            data = output.read(48 * 1024 * 1024 + 1)
    check = settings.get('_before_publish')
    if check is not None:
        check()
    # Downloading grants no authority. Registration and selection can change
    # while the worker runs, so reject its result before touching generations.
    if (file_stamp(registration) != revision or read_private(registration) != raw or
            selection_path is not None and (file_stamp(selection_path) != selection or
                requested_source(source_store) != settings.get('_expected_selection', root)) or
            pending_revocation(source_store).get('source_id') == registry['id']):
        raise RequestChanged('source registration or selection changed during download')
    if Path(settings['policy']).read_bytes() != policy_bytes or (routing is not None
            and Path(settings['routing_state']).read_bytes() != routing):
        raise ValueError('routing changed during download')
    if len(data) > 48 * 1024 * 1024:
        raise ValueError('source worker refused')
    result = json.loads(data)
    if isinstance(result, dict) and result.get('error') in ('fetch', 'parse', 'render', 'pin-addresses', 'worker'):
        reason = result.get('reason') if result.get('reason') in FETCH_REASONS else 'worker failure'
        raise SourceFailure('source ' + result['error'] + ' refused (' + reason + ')',
                            result['error'], reason, result.get('http_status'))
    if process.returncode or not isinstance(result, dict) or 'yaml' not in result:
        raise ValueError('source worker refused')
    config = result['yaml'].encode()
    if len(config) > 32 * 1024 * 1024:
        raise ValueError('rendered configuration size')
    dropped = result.get('dropped')
    if type(dropped) is not int or not 0 <= dropped <= 10000:
        raise ValueError('renderer metadata')
    manifest = dict(schema=1, source_id=registry['id'], revision=digest(raw),
                    egress_id=result.get('egress_id'),
                    responses=result['responses'], worker=digest(Path(settings['worker']).read_bytes()),
                    policy=digest(policy_bytes),
                    renderer_settings=digest(json.dumps(renderer_settings(settings), sort_keys=True).encode()),
                    yaml=digest(config), dropped=dropped, assets={})
    if 'drop_counts' in result:
        counts = result['drop_counts']
        if (not isinstance(counts, dict) or set(counts) != {'unresolved', 'loopback', 'unapproved_tls', 'unapproved_transport'}
                or any(type(count) is not int or count < 0 for count in counts.values())
                or sum(counts.values()) != dropped):
            raise ValueError('renderer drop counts')
        manifest['drop_counts'] = counts
    generations = root / 'generations'
    generations.mkdir(mode=0o700, exist_ok=True)
    # Bound retained downloaded data. Stage takes source.lock while copying.
    candidate = Path(tempfile.mkdtemp(prefix='.pending-', dir=generations))
    try:
        atomic(candidate / 'clash-verge.yaml', config)
        if 'source_data' in result:
            source_data = result['source_data'].encode()
            if len(source_data) > 32 * 1024 * 1024:
                raise ValueError('source data size')
            atomic(candidate / 'source-data.json', source_data)
            manifest['source_data'] = digest(source_data)
        for name, path in settings['assets'].items():
            content = Path(path).read_bytes()
            if len(content) > 256 * 1024 * 1024:
                raise ValueError('asset size')
            atomic(candidate / name, content)
            manifest['assets'][name] = digest(content)
        identity = digest(json.dumps(manifest, sort_keys=True).encode())
        atomic(candidate / 'source-manifest.json', json.dumps(manifest, sort_keys=True).encode())
        if check is not None:
            check()
        destination = generations / identity
        if destination.exists():
            shutil.rmtree(candidate)
        else:
            candidate.rename(destination)
        select_generation(root, destination)
        # Crash-safe publication precedes cleanup; retain one previous source.
        old = sorted((p for p in generations.iterdir() if p != destination and not p.is_symlink()),
                     key=lambda p: p.stat().st_mtime, reverse=True)
        for path in old[1:]:
            shutil.rmtree(path)
        atomic(root / 'status.json', json.dumps(dict(source_id=registry['id'], revision=digest(raw),
               generation=identity, at=time.time(), state='fetched')).encode(), 0o644)
        return destination
    finally:
        if candidate.exists():
            shutil.rmtree(candidate)


def local_source(settings, root, target):
    """Verify accepted source content before using its nodes or original rules."""
    stage_settings = json.loads(Path(settings['stageSettings']).read_text())
    spec = importlib.util.spec_from_file_location('source_stage', stage_settings['snapshot_tool'])
    stage = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(stage)
    worker_spec = importlib.util.spec_from_file_location('local_source_worker', settings['worker'])
    worker = importlib.util.module_from_spec(worker_spec)
    worker_spec.loader.exec_module(worker)
    registry = read_private(root / 'registry.json')
    source_id = json.loads(registry)['id']
    revision = digest(registry)
    candidates = []
    for folder in (root / 'approved', root / 'approved/rules', root / 'approved/proxy-only'):
        try:
            record = json.loads(read_private(folder / 'settled.json'))
        except FileNotFoundError:
            continue
        identity = record.get('digest')
        if not isinstance(identity, str) or not re.fullmatch('[a-f0-9]{64}', identity):
            raise ValueError('invalid accepted source identity')
        source = folder / identity
        stage.snapshot_metadata(source)
        if source.is_symlink() or stage.snapshot_digest(source) != identity:
            raise ValueError('accepted source was modified')
        manifest = json.loads(read_private(source / 'source-manifest.json'))
        if manifest.get('source_id') != source_id:
            raise ValueError('accepted source identity differs')
        if manifest.get('revision') != revision:
            continue
        candidates.append((record['snapshot_at'], source, manifest))
    chosen = max(candidates, key=lambda item: ('source_data' in item[2], item[0]), default=None)
    if target == 'rules' and (chosen is None or 'source_data' not in chosen[2]):
        try:
            directory, manifest = stage.current_generation(root)
        except (OSError, ValueError):
            if chosen is None:
                raise
        else:
            if chosen is None or 'source_data' in manifest:
                chosen = (0, directory, manifest)
    if chosen is None:
        raise ValueError('proxy-only requires an accepted pinned local source')
    _, source, old_manifest = chosen
    if 'source_data' in old_manifest or (source / 'source-data.json').exists():
        source_data = read_private(source / 'source-data.json', 32 * 1024 * 1024)
        if old_manifest.get('source_data') != digest(source_data):
            raise ValueError('source content baseline differs')
        base = json.loads(source_data)
    else:
        # Recover original rules only when the injected prefix is unambiguous.
        document = worker.load(read_private(source / 'clash-verge.yaml', 32 * 1024 * 1024))
        render = renderer_settings(settings)
        if (document.get('lf-private-targets', {}).get('proxy-only') or render['remote_only_catchall']
                or old_manifest.get('renderer_settings') != digest(json.dumps(render, sort_keys=True).encode())):
            raise ValueError('original Rule data is unavailable')
        base = {key: document[key] for key in ('proxies', 'proxy-groups', 'rules', 'hosts') if key in document}
        base['proxy-groups'] = [group for group in base['proxy-groups'] if group.get('name') not in ('lf-remote', 'lf-dns')]
        prefix = ['IN-NAME,lf-strict,lf-remote'] + ['DOMAIN,' + name + ',lf-remote' for name in settings['forced_domains']]
        rules = base['rules']
        if rules[:len(prefix)] != prefix or len(rules) <= len(prefix):
            raise ValueError('unrecognized managed rule prefix')
        target = rules[-1].split(',')[-1]
        if rules[len(prefix)] in {'DOMAIN-SUFFIX,' + name + ',' + target for name in render['probe_domains']}:
            raise ValueError('ambiguous probe rule prefix')
        base['rules'] = rules[len(prefix):]
        source_data = json.dumps(base, sort_keys=True, ensure_ascii=False).encode()
    policy = json.loads(Path(settings['policy']).read_bytes())
    translation = worker.translation_prefixes(policy.get('lf-private-targets', {}).get('nat64-prefixes', ()))
    if not base.get('proxies') or any(not worker.public_address(address, translation)
            for node in base['proxies'] for address in [node.get('server'), *node.get('lf-node-alternates', [])]):
        raise ValueError('source requires pinned public endpoints')
    return worker, base, source_data, source, old_manifest


def render_local(settings, root, target, previous):
    """Render a fixed policy from accepted local nodes without network access."""
    worker, base, source_data, source, old_manifest = local_source(settings, root, target)
    policy = Path(settings['policy']).read_bytes()
    routing = json.loads(Path(settings['routing_state']).read_text()) if settings.get('routing_state') else {}
    config = worker.render(base, {}, json.loads(policy), **renderer_settings(settings),
                           egress_id=routing.get('egress_requested'))
    egress_id = worker.selected_egress(worker.load(config))
    manifest = dict(old_manifest, schema=2, policy=digest(policy),
                    egress_id=egress_id,
                    yaml=digest(config), source_data=digest(source_data), worker=digest(Path(settings['worker']).read_bytes()),
                    renderer_settings=digest(json.dumps(renderer_settings(settings), sort_keys=True).encode()),
                    routing=target, local_routing=True, assets={})
    generations = root / 'generations'
    generations.mkdir(mode=0o700, exist_ok=True)
    candidate = Path(tempfile.mkdtemp(prefix='.routing-', dir=generations))
    try:
        atomic(candidate / 'clash-verge.yaml', config)
        atomic(candidate / 'source-data.json', source_data)
        for name in settings['assets']:
            data = read_private(source / name, 256 * 1024 * 1024)
            if old_manifest.get('assets', {}).get(name) != digest(data):
                raise ValueError('source asset mismatch')
            atomic(candidate / name, data)
            manifest['assets'][name] = digest(data)
        atomic(candidate / 'source-manifest.json', json.dumps(manifest, sort_keys=True).encode())
        identity = digest(json.dumps(manifest, sort_keys=True).encode())
        destination = generations / identity
        if destination.exists():
            if destination.is_symlink() or any(
                    read_private(destination / path.name, 256 * 1024 * 1024) != path.read_bytes()
                    for path in candidate.iterdir()):
                raise ValueError('local source generation mismatch')
        else:
            candidate.rename(destination)
        select_generation(root, destination)
    finally:
        if candidate.exists():
            shutil.rmtree(candidate)
    return egress_id


FETCH_REASONS = frozenset(('dns lookup failed', 'certificate rejected', 'tls failed',
    'connection timeout', 'connection refused', 'connection reset', 'network unreachable',
    'http rejected', 'encoding unsupported', 'redirect refused', 'destination refused',
    'response limit', 'yaml invalid', 'configuration unsupported', 'node resolution failed',
    'selected egress unavailable', 'worker failure'))


class SourceFailure(ValueError):
    def __init__(self, message, phase='worker', reason='worker failure', http_status=None):
        super().__init__(message)
        self.phase, self.reason, self.http_status = phase, reason, http_status


class RequestChanged(ValueError):
    pass


def review_module(settings):
    spec = importlib.util.spec_from_file_location('source_review', settings['review'])
    result = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(result)
    return result


def acquire(stream, operation=fcntl.LOCK_EX):
    deadline = time.monotonic() + 30
    while True:
        try:
            fcntl.flock(stream, operation | fcntl.LOCK_NB)
            return
        except BlockingIOError:
            if time.monotonic() >= deadline:
                raise TimeoutError('source operation is busy') from None
            time.sleep(.05)


def file_stamp(path):
    try:
        info = path.lstat()
    except FileNotFoundError:
        return None
    return info.st_ino, info.st_ctime_ns


def prepare_manual(settings, root, lock, identity, revision, *, protect_network=False):
    manual, stage, stage_settings = refresh_context(settings)
    stage_settings.update(launcher=settings['launcher'], guard_service='clash-source-guard.service')
    state = Path(stage_settings['state'])
    network = manual.network_mode(stage_settings, stage)
    mode, intent, _ = network
    if mode not in ('direct', 'proxy'):
        raise DefinitionError('source download requires Mode A or B')
    path = source_path(root, identity)
    if revision is not None and digest(read_private(path / 'registry.json')) != revision:
        raise DefinitionError('source revision changed')
    fetch_settings = dict(settings, _fetch_lock=lock, _expected_selection=requested_source(root))
    if protect_network:
        epoch = manual.authorization_epoch(state)

        def check():
            if (mode != 'proxy' or intent != 'proxy'
                    or manual.network_mode(stage_settings, stage) != network
                    or manual.authorization_epoch(state) != epoch):
                raise RequestChanged('network protection changed during download')

        check()
        fetch_settings['_before_publish'] = check
    refresh(fetch_settings, path)
    candidate = stage.snapshot_digest((path / 'current').resolve(strict=True))
    select(root, path)
    return manual, stage, stage_settings, candidate, mode


def refresh_context(settings):
    stage_settings = json.loads(Path(settings['stageSettings']).read_text())
    manual = load_module('source_manual_refresh', settings['manual_refresh'])
    return manual, manual.module('source_stage', stage_settings['snapshot_tool']), stage_settings


def effective_source(settings, stage):
    state, runtime = Path(settings['state']), Path(settings['runtime'])
    digest_file, authority = state / 'config-digest', state / 'authorized-config'
    if not digest_file.exists() and not authority.exists():
        return None
    effective = runtime / 'effective'
    snapshot = stage.verify(effective, digest_file, authority, fast=True)
    manifest = stage.read_record(effective / 'source-manifest.json')
    identity, revision = manifest.get('source_id'), manifest.get('revision')
    if (not isinstance(identity, str) or not re.fullmatch('[a-z0-9][a-z0-9-]{0,63}', identity)
            or not isinstance(revision, str) or not re.fullmatch('[a-f0-9]{64}', revision)):
        raise ValueError('effective source identity is unavailable')
    return dict(id=identity, revision=revision, snapshot=snapshot)


def list_sources(settings, root):
    requested = requested_source(root)
    _, stage, stage_settings = refresh_context(settings)
    try:
        active = effective_source(stage_settings, stage)
    except (OSError, ValueError):
        active = None
    verification = stage.read_record(Path(stage_settings['state']) / 'profile-refresh.json')
    mode = None
    if stage_settings.get('routing_state'):
        selection = stage.read_record(Path(stage_settings['routing_state']))
        mode = selection.get('routing_requested', 'rules')
        if mode not in ('rules', 'proxy-only'):
            raise ValueError('unknown routing selection')

    def describe(path):
        folder = path / 'approved' / mode if mode else path / 'approved'
        marker = folder / 'settled.json'
        return dict(id=path.name, revision=digest(read_private(path / 'registry.json')),
                    settled_digest=json.loads(read_private(marker))['digest'] if marker.exists() else None)

    return dict(selected=requested.name if requested else None,
                active_source=active['id'] if active else None,
                active_revision=active['revision'] if active else None,
                verification=verification.get('result'), upstream_signature='not-verified',
                sources=[describe(path) for path in sorted((root / 'sources').iterdir())
                         if re.fullmatch('[a-z0-9][a-z0-9-]{0,63}', path.name) and not path.is_symlink()])


def select_registered(settings, root, identity, revision):
    if pending_revocation(root).get('source_id') == identity:
        raise DefinitionError('source revocation is in progress')
    path = source_path(root, identity)
    if revision is not None and digest(read_private(path / 'registry.json')) != revision:
        raise ValueError('source revision changed')
    select(root, path)
    _, stage, stage_settings = refresh_context(settings)
    state = Path(stage_settings['state'])
    (state / 'source-recovery-cache.json').unlink(missing_ok=True)
    if stage.read_record(state / 'state.json').get('mode') == 'blocked':
        try:
            check_recovery_cache(settings, root, revision)
        except CacheUnavailable:
            pass
    return dict(requested_source=path.name, result='selected')


def cancel_revoked_requests(state, manual, stage, identity, reset):
    with manual.queue_lock(state):
        application = state / 'source-apply.json'
        if reset or stage.read_record(application).get('binding', {}).get('source_id') == identity:
            application.unlink(missing_ok=True)
            (state / 'source-apply-status.json').unlink(missing_ok=True)
        if reset:
            for name in ('source-refresh-pending', 'source-refresh-ready', 'source-refresh-stable.json',
                         'source-fetch.json'):
                (state / name).unlink(missing_ok=True)


def purge_revoked_snapshots(settings, stage, identity, stopped):
    state, runtime = Path(settings['state']), Path(settings['runtime'])
    effective = runtime / 'effective'
    if stopped:
        stage.clear_refresh(state, runtime, discard_commit=True)
        for name in ('source.json', 'profile-refresh.json', 'snapshot-verification.json'):
            (state / name).unlink(missing_ok=True)
    elif stage.read_record(state / 'source.json').get('source_id') == identity:
        (state / 'source.json').unlink()

    def belongs(directory):
        return stage.read_record(directory / 'source-manifest.json').get('source_id') == identity

    snapshots = runtime / 'snapshots'
    stale = {path for path in snapshots.iterdir()
             if path.is_dir() and not path.is_symlink() and belongs(path)} if snapshots.is_dir() else set()
    digests = {path.name for path in stale}
    if stopped or belongs(effective):
        if effective.is_symlink():
            effective.unlink()
        elif effective.is_dir():
            stale.add(effective)
            if belongs(effective):
                digests.add(stage.snapshot_digest(effective))

    for name in ('profile-refresh-settled.json', 'profile-refresh-pin.json', 'profile-refresh-restart.json'):
        path = state / name
        if stage.read_record(path).get('digest') in digests:
            path.unlink()

    # An unrelated candidate may finish its observation, but can no longer
    # roll back to the revoked source.
    for name in ('profile-refresh-verifying.json', 'profile-refresh-commit.json'):
        path = state / name
        document = stage.read_record(path)
        commit = name == 'profile-refresh-commit.json'
        record = document.get('record', {}) if commit else document
        if (document.get('target') if commit else record.get('digest')) in digests:
            path.unlink()
        elif record.get('previous_digest') in digests:
            record.update(previous=None, previous_digest='', previous_snapshot_at=0)
            stage.atomic_record(path, document, mode=0o600)
    report = state / 'profile-refresh.json'
    verdict = stage.read_record(report)
    if verdict.get('result') == 'verifying' and verdict.get('digest') in digests:
        report.unlink()
    for path in stale:
        shutil.rmtree(path)


def revoke_source(settings, root, identity, expected, *, confirm=None):
    manual, stage, stage_settings = refresh_context(settings)
    state = Path(stage_settings['state'])
    with (state / 'operator.lock').open('a') as operator, (root / 'source.lock').open('a') as source:
        acquire(operator)
        acquire(source)
        migrate(root)
        with (state / 'authorization.lock').open('a') as authority:
            acquire(authority)
            if confirm is not None:
                confirm()
            return revoke_locked(settings, root, manual, stage, stage_settings, authority, identity, expected)


def revoke_locked(settings, root, manual, stage, stage_settings, authority, identity, expected):
    if not re.fullmatch('[a-z0-9][a-z0-9-]{0,63}', identity):
        raise DefinitionError('invalid source id')
    pending = pending_revocation(root)
    if pending and pending['source_id'] != identity:
        raise DefinitionError('finish the pending source revocation first')
    state, retired = Path(stage_settings['state']), root / 'sources' / ('.revoked-' + identity)
    path = root / 'sources' / identity
    if path.exists() or not pending:
        path = source_path(root, identity)
        revision = digest(read_private(path / 'registry.json'))
    else:
        revision = pending['revision']
    if (expected is not None and revision != expected or pending and revision != pending['revision']):
        raise DefinitionError('source revision changed')
    unsafe_authority = False
    try:
        active = effective_source(stage_settings, stage)
    except (OSError, ValueError):
        active, unsafe_authority = None, True
    same_boot = (pending.get('protect') and pending.get('boot_id') == stage.boot_id(state)
                 and (state / 'intent').read_text().strip() == 'proxy')
    stop = bool(unsafe_authority or active is not None and active['id'] == identity or same_boot)
    # Keep a durable record through the directory rename and cleanup, even
    # when the source had no runtime authority.
    atomic(root / 'revoking.json', json.dumps(dict(source_id=identity, revision=revision, protect=stop,
        boot_id=stage.boot_id(state) if stop else None)).encode())
    if stop:
        # A restarted core cannot stage a source while protection is active.
        subprocess.run([settings['systemctl'], 'start', 'clash-source-revoke.service'], check=True, timeout=25)
        fcntl.flock(authority, fcntl.LOCK_UN)
        subprocess.run([settings['systemctl'], 'stop', stage_settings['core_unit']], check=True, timeout=45)
        acquire(authority)
        active = None

    was_selected = requested_source(root) == path
    cancel_revoked_requests(state, manual, stage, identity, stop or was_selected)
    purge_revoked_snapshots(stage_settings, stage, identity, stop)
    legacy = root / 'registry.json'
    if legacy.exists() and json.loads(read_private(legacy))['id'] == identity:
        for name in ('current', 'generations', 'approved', 'approval.json', 'review.json', 'status.json'):
            old = root / name
            if old.is_dir() and not old.is_symlink():
                shutil.rmtree(old)
            else:
                old.unlink(missing_ok=True)
        legacy.unlink()
        sync_directory(root)
    if was_selected:
        # When a rejected selection fell back to another registered source,
        # keep that selection only if it still matches the active revision.
        active_path = root / 'sources' / active['id'] if active else None
        if active_path and (active_path / 'registry.json').exists() and digest(
                read_private(active_path / 'registry.json')) == active['revision']:
            select(root, active_path)
        else:
            (root / 'selected').unlink()
            sync_directory(root)
    if path.exists():
        if retired.is_dir():
            shutil.rmtree(retired)
        path.rename(retired)
        sync_directory(path.parent)
    if retired.is_dir():
        shutil.rmtree(retired)
    (root / 'revoking.json').unlink(missing_ok=True)
    sync_directory(root)
    return dict(requested_source=identity, revision=revision, result='revoked',
                active_source=active['id'] if active else None, upstream_signature='not-verified')


def automatic_refresh(settings, root, lock, *, requested=False, wait=time.sleep):
    manual, stage, stage_settings = refresh_context(settings)
    state = Path(stage_settings['state'])
    with manual.download_job(state) as acquired:
        if acquired:
            run_automatic(settings, root, lock, manual, stage, stage_settings, requested, wait)


def attempt_binding(path, manual, stage, stage_settings):
    _, intent, _ = manual.network_mode(stage_settings, stage)
    return dict(boot_id=stage.boot_id(Path(stage_settings['state'])), source=path.name,
                revision=digest(read_private(path / 'registry.json')),
                routing=stage.routing_binding(stage_settings) if intent == 'proxy' else {})


def refresh_due(settings, root, manual, stage, stage_settings):
    source = requested_source(root)
    if source is None:
        return
    state = Path(stage_settings['state'])
    record = stage.read_record(state / 'source-refresh-attempt.json')
    binding = attempt_binding(source, manual, stage, stage_settings)
    now = time.clock_gettime(time.CLOCK_BOOTTIME)
    started = record.get('started')
    with manual.queue_lock(state):
        if (not all(record.get(key) == value for key, value in binding.items())
                or type(started) not in (float, int) or not 0 <= now - started < 1800):
            (state / 'source-refresh-pending').touch(mode=0o600)


def run_automatic(settings, root, lock, manual, stage, stage_settings, requested, wait):
    state = Path(stage_settings['state'])
    if not manual.schedule_download(stage_settings, stage, consume=True, request=requested):
        return
    path = selected(root)
    selection = manual.selection_stamp(root / 'selected')
    registration = read_private(path / 'registry.json')
    network = manual.network_mode(stage_settings, stage)
    epoch = manual.authorization_epoch(state)
    stable = stage.read_record(state / 'source-refresh-stable.json')
    attempt_path = state / 'source-refresh-attempt.json'
    attempt = dict(attempt_binding(path, manual, stage, stage_settings),
                   policy_version=network[2], authorization_epoch=epoch,
                   started=time.clock_gettime(time.CLOCK_BOOTTIME))
    stage.atomic_record(attempt_path, dict(attempt, result='fetching'), mode=0o600)

    def check():
        try:
            unchanged = (manual.network_mode(stage_settings, stage) == network
                and manual.authorization_epoch(state) == epoch
                and stage.read_record(state / 'source-refresh-stable.json') == stable
                and manual.selection_stamp(root / 'selected') == selection
                and read_private(path / 'registry.json') == registration
                and pending_revocation(root).get('source_id') != path.name)
        except (OSError, ValueError, KeyError):
            unchanged = False
        if not unchanged:
            raise RequestChanged('automatic download request changed')

    def downloaded(generation, at):
        if network[0] == 'proxy':
            candidate = stage.snapshot_digest(generation)
            manual.queue_application(stage_settings, stage, candidate, at)
            stage.atomic_record(attempt_path, dict(attempt, result='downloaded',
                                candidate=candidate, download_at=at), mode=0o600)
        else:
            stage.atomic_record(attempt_path, dict(attempt, result='prepared'), mode=0o600)

    for retry in range(3):
        try:
            check()
            with manual.queue_lock(state):
                if manual.download_gate(stage_settings, stage) is not None:
                    raise RequestChanged('download protection changed')
            refresh(dict(settings, _fetch_lock=lock, _expected_selection=path,
                         _before_publish=check), path, downloaded=downloaded)
            return
        except RequestChanged:
            stage.atomic_record(attempt_path, dict(attempt, result='discarded'), mode=0o600)
            return
        except (OSError, ValueError, subprocess.SubprocessError):
            if retry == 2:
                stage.atomic_record(attempt_path, dict(attempt, result='failed'), mode=0o600)
                raise
            fcntl.flock(lock, fcntl.LOCK_UN)
            wait(15)
            acquire(lock)


def load_module(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('settings')
    sub = parser.add_subparsers(dest='action', required=True)
    for action in ('review', 'register'):
        p = sub.add_parser(action)
        p.add_argument('file')
        p.add_argument('--id', dest='source_id', help='select one entry from a private source catalog')
        if action == 'register':
            p.add_argument('--digest', required=True)
            p.add_argument('--previous', required=True, help='current digest, or none for first registration')
    sub.add_parser('refresh').add_argument('--generation', action='store_true')
    for action in ('recover', 'recover-cached', 'check-recovery-cache'):
        sub.add_parser(action).add_argument('--revision', help=argparse.SUPPRESS)
    automatic = sub.add_parser('automatic')
    automatic.add_argument('--request', action='store_true')
    sub.add_parser('diff', help='read-only comparison of local source snapshots')
    choose = sub.add_parser('use')
    choose.add_argument('id')
    choose.add_argument('--revision')
    choose.add_argument('--select-only', action='store_true', help='select a registered source without starting a core')
    sub.add_parser('migrate-store').add_argument('legacy')
    sub.add_parser('list')
    sub.add_parser('refresh-due')
    revoke = sub.add_parser('revoke')
    revoke.add_argument('id')
    revoke.add_argument('--revision', help='require this registered revision')
    args = parser.parse_args()
    if os.geteuid() != 0:
        raise ValueError('root required')
    settings = json.loads(Path(args.settings).read_text())
    root = Path(settings['root'])
    state_root(root)
    if args.action == 'migrate-store':
        migrate_store(root, Path(args.legacy))
        return
    if args.action == 'revoke':
        try:
            outcome = revoke_source(settings, root, args.id, args.revision)
        except subprocess.SubprocessError:
            raise DefinitionError('source revocation did not finish; check clash-source-revoke.service and retry') from None
        print(json.dumps(outcome))
        return
    review = review_module(settings) if args.action == 'diff' else None
    with (root / 'source.lock').open('a') as lock:
        if args.action in ('diff', 'use', 'recover', 'recover-cached', 'check-recovery-cache'):
            acquire(lock)
        else:
            fcntl.flock(lock, fcntl.LOCK_EX)
        if args.action == 'diff':
            state = Path(json.loads(Path(settings['stageSettings']).read_text())['state'])
            with (state / 'authorization.lock').open('a') as authorization:
                acquire(authorization)
                try:
                    source = requested_source(root)
                    if source is None and ((root / 'registry-migrated').exists() or not (root / 'registry.json').exists()):
                        raise DefinitionError('no selected source')
                    report = review.compare(settings, source or root, read_private)
                except review.ReviewError as error:
                    print(str(error), file=sys.stderr)
                    raise SystemExit(1)
            print(json.dumps(report, ensure_ascii=False))
            return
        migrate(root)
        if args.action == 'list':
            print(json.dumps(list_sources(settings, root)))
            return
        if args.action == 'refresh-due':
            manual, stage, stage_settings = refresh_context(settings)
            refresh_due(settings, root, manual, stage, stage_settings)
            return
        if args.action == 'use' and args.select_only:
            print(json.dumps(select_registered(settings, root, args.id, args.revision)))
            return
        if args.action in ('recover-cached', 'check-recovery-cache'):
            print(check_recovery_cache(settings, root, args.revision, apply=args.action == 'recover-cached'))
            return
        if args.action in ('refresh', 'recover'):
            settings['_fetch_lock'] = lock
            settings['_recover'] = args.action == 'recover'
            source = (recovery_source(root, args.revision, os.environ.get('LF_DESKTOP_RECOVERY_SOURCE'))
                      if settings['_recover'] else selected(root))
            generation = refresh(settings, source)
            if args.action == 'recover' or args.generation:
                if settings['_recover'] and args.revision is not None:
                    print(check_recovery_cache(settings, root, args.revision))
                else:
                    _, stage, _ = refresh_context(settings)
                    print(stage.snapshot_digest(generation))
            else:
                print('source candidate prepared; runtime validation remains required')
            return
        if args.action == 'automatic':
            requested = requested_source(root)
            pending = pending_revocation(root)
            if requested is None or pending.get('protect') or pending.get('source_id') == requested.name:
                manual, _, stage_settings = refresh_context(settings)
                manual.cancel_automatic(stage_settings)
                return
            automatic_refresh(settings, root, lock, requested=args.request)
            return
        if args.action in ('review', 'register'):
            values = definitions(read_private(args.file), args.source_id)
            if args.action == 'review':
                reviews = review_definitions(root, values)
                print(json.dumps(reviews[0] if len(reviews) == 1 else {'sources': reviews}))
            else:
                register(root, registration(values), args.digest, args.previous)
                print('source registered; run mihomo-source refresh before mihomo-on')
            return
        manual, stage, stage_settings, candidate, mode = prepare_manual(settings, root, lock, args.id, args.revision)
    result = manual.verify_selection(stage_settings, stage, candidate, mode, acquire)
    print(json.dumps(dict(requested_source=args.id, **result)))
    if result['result'] != 'accepted':
        raise SystemExit(1)


if __name__ == '__main__':
    try:
        main()
    except KeyboardInterrupt:
        print('Source operation interrupted.', file=sys.stderr)
        raise SystemExit(130)
    except TimeoutError:
        print('Source operation is busy. Wait for the current operation, then retry.', file=sys.stderr)
        raise SystemExit(1)
    except SourceFailure as error:
        print(str(error) + '; prior selection and runtime retained', file=sys.stderr)
        raise SystemExit(1)
    except CacheUnavailable as error:
        print(str(error), file=sys.stderr)
        raise SystemExit(4)
    except DefinitionError as error:
        print(str(error), file=sys.stderr)
        raise SystemExit(1)
    except Exception:
        print('source operation refused; check private source definition and registration', file=sys.stderr)
        raise SystemExit(1)
