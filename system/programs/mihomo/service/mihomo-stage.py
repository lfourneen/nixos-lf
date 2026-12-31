#!/usr/bin/env python3
"""Stage a root-owned, authorized core snapshot; verification needs no root.

Only config/geodata are immutable inputs. cache.db is an explicit symlink to
the service user's writable state and is excluded from the snapshot digest.
"""

import fcntl
import grp
import hashlib
import json
import os
from pathlib import Path
from contextlib import contextmanager
import re
import shutil
import socket
import stat
import struct
import subprocess
import sys
import tempfile
import time


ASSETS = {
    'Country.mmdb': ('country.mmdb', 'geoip.db', 'geoip.metadb'),
    'GeoIP.dat': ('geoip.dat',),
    'GeoSite.dat': ('geosite.dat',),
    'ASN.mmdb': ('asn.mmdb',),
    'BundleMRS.7z': ('bundlemrs.7z',),
}
FILES = ('mihomo.yaml', 'source-manifest.json', 'source-data.json', *ASSETS)
MAX_BYTES = 256 * 1024 * 1024


def private_dir(path, gid):
    path.mkdir(parents=True, exist_ok=True)
    if path.is_symlink():
        raise ValueError('snapshot directory is a symlink')
    os.chown(path, os.geteuid(), gid)
    path.chmod(0o750)


def write_private(path, data, gid, mode=0o640):
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, mode)
    with os.fdopen(fd, 'wb') as stream:
        os.fchown(stream.fileno(), os.geteuid(), gid)
        os.fchmod(stream.fileno(), mode)
        stream.write(data)


def read_input(directory, relative, uid):
    """Open one desktop-owned regular file without following symlinks/races."""
    relative = Path(relative)
    if relative.is_absolute() or '..' in relative.parts or not relative.parts:
        raise ValueError('configuration must be inside its authorized directory')
    fd = os.open(directory, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        for part in relative.parts[:-1]:
            child = os.open(part, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=fd)
            os.close(fd)
            fd = child
        source = os.open(relative.parts[-1], os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=fd)
        with os.fdopen(source, 'rb') as stream:
            before = os.fstat(stream.fileno())
            if not stat.S_ISREG(before.st_mode) or before.st_uid != uid or before.st_size > MAX_BYTES:
                raise ValueError('input must be a bounded regular file owned by the desktop user')
            data = stream.read(MAX_BYTES + 1)
            after = os.fstat(stream.fileno())
            if len(data) > MAX_BYTES or (before.st_size, before.st_mtime_ns, before.st_ctime_ns) != (
                    after.st_size, after.st_mtime_ns, after.st_ctime_ns):
                raise ValueError('input changed while being copied')
            return data
    finally:
        os.close(fd)


def config_input(settings, config, data=None):
    relative = Path(os.path.abspath(config)).relative_to(settings['gui_data'])
    if data is None:
        data = read_input(settings['gui_data'], relative, settings['desktop_uid'])
    # The parser rejects duplicate YAML keys. Requiring one canonical controller
    # field prevents a hidden second field from replacing this binding.
    text = data.decode('utf-8')
    text, count = re.subn(r'^external-controller-unix:.*$',
                         'external-controller-unix: /run/mihomo-core/core/mihomo.sock', text,
                         flags=re.MULTILINE)
    if count != 1:
        raise ValueError('profile must contain one external-controller-unix field')
    return text.encode()


def system_control_input(settings, data, effective):
    """Reuse the accepted snapshot when only system-owned controls differ.

    An unmanaged desktop profile may keep core mode and TUN preferences in its
    generated profile. A
    write to either is a silent no-op, so a later profile generation must not
    look like an unauthorized configuration change or fail strict validation.
    Other profile edits, including comment-only rewrites, keep the normal path.
    """
    if effective is None:
        return data
    try:
        accepted = (effective / 'mihomo.yaml').read_bytes()
    except OSError:
        return data
    if len(data) > 64 * 1024 * 1024 or len(accepted) > 64 * 1024 * 1024:
        return data
    yq = settings.get('yq')
    runtime = settings.get('runtime')
    if not yq or not runtime:
        return data
    def view(value):
        try:
            with tempfile.NamedTemporaryFile(prefix='.control-', dir=runtime) as source:
                source.write(value)
                source.flush()
                result = subprocess.run(
                    [yq, '-o=json', '.', source.name],
                    capture_output=True, timeout=5)
        except (OSError, subprocess.SubprocessError):
            return None
        if result.returncode != 0:
            return None
        try:
            return json.loads(result.stdout)
        except ValueError:
            return None
    candidate_view, accepted_view = view(data), view(accepted)
    if not isinstance(candidate_view, dict) or not isinstance(accepted_view, dict):
        return data
    controls = ('mode', 'tun')
    candidate_control = {key: candidate_view.get(key) for key in controls}
    accepted_control = {key: accepted_view.get(key) for key in controls}
    if candidate_control != accepted_control:
        candidate_rest = {key: value for key, value in candidate_view.items() if key not in controls}
        accepted_rest = {key: value for key, value in accepted_view.items() if key not in controls}
        if candidate_rest == accepted_rest:
            return accepted
    return data


def snapshot_digest(directory, expected_files=None):
    directory = Path(directory)
    document = {}
    for name in FILES:
        path = directory / name
        try:
            fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        except FileNotFoundError:
            if name == 'mihomo.yaml':
                raise ValueError('snapshot configuration is missing')
            if name == 'source-data.json':
                continue
            document[name] = None
            continue
        with os.fdopen(fd, 'rb') as stream:
            if not stat.S_ISREG(os.fstat(stream.fileno()).st_mode):
                raise ValueError('snapshot input is not a regular file')
            document[name] = hashlib.file_digest(stream, 'sha256').hexdigest()
    if expected_files is not None and any(document.get(name) != checksum for name, checksum in expected_files.items()):
        raise ValueError('snapshot input differs from the manifest')
    return hashlib.sha256(json.dumps(document, sort_keys=True).encode()).hexdigest()


def snapshot_metadata(directory):
    resolved = Path(directory).resolve()
    owner = resolved.stat()
    if not stat.S_ISDIR(owner.st_mode) or owner.st_uid != os.geteuid() or owner.st_mode & 0o022:
        raise ValueError('snapshot directory ownership or permissions changed')
    result = {'directory': str(resolved),
              'directory_identity': [owner.st_dev, owner.st_ino, owner.st_uid, owner.st_mode]}
    for name in FILES:
        path = Path(directory) / name
        try:
            info = path.lstat()
        except FileNotFoundError:
            result[name] = None
            continue
        if not stat.S_ISREG(info.st_mode) or info.st_uid != os.geteuid() or info.st_mode & 0o022:
            raise ValueError('snapshot permissions changed')
        result[name] = [info.st_dev, info.st_ino, info.st_uid, info.st_gid,
                        info.st_mode, info.st_size, info.st_ctime_ns, info.st_mtime_ns]
    return result


class FullVerificationRequired(ValueError):
    pass


def verify(directory, digest_file, auth_file, fast=False, cached_only=False):
    expected = Path(auth_file).read_text().strip()
    if not re.fullmatch('[0-9a-f]{64}', expected) or Path(digest_file).read_text().strip() != expected:
        raise ValueError('snapshot authorization is missing or inconsistent')
    cache = Path(auth_file).with_name('snapshot-verification.json')
    metadata = snapshot_metadata(directory)
    now = time.monotonic()
    try:
        boot = boot_id(Path(auth_file).parent)
    except (OSError, ValueError):
        # The helper's restricted /proc can omit boot_id. Full verification
        # remains available; cache reuse requires an observable boot identity.
        boot = None
    previous = {}
    try:
        info = cache.lstat()
        if stat.S_ISREG(info.st_mode) and info.st_uid == os.geteuid() and not info.st_mode & 0o022:
            previous = json.loads(cache.read_text())
    except (OSError, ValueError):
        pass
    if fast and boot and previous.get('digest') == expected and previous.get('metadata') == metadata \
            and previous.get('boot') == boot and 0 <= now - previous.get('at', -100) < 60:
        return expected
    if cached_only:
        raise FullVerificationRequired('full snapshot verification required')
    if snapshot_digest(directory) != expected or snapshot_metadata(directory) != metadata:
        raise ValueError('authorized snapshot digest mismatch')
    # Only root-owned snapshots can use the periodic full-hash cache in the
    # production health loop. Unit fixtures use their current owner as well.
    record = dict(digest=expected, metadata=metadata, at=now, boot=boot,
                  full_verifications=previous.get('full_verifications', 0) + 1,
                  hashed_bytes=previous.get('hashed_bytes', 0) +
                      sum(value[5] for value in metadata.values() if isinstance(value, list) and len(value) == 8))
    temporary = cache.with_name(cache.name + '.new.' + str(os.getpid()))
    temporary.unlink(missing_ok=True)
    write_private(temporary, json.dumps(record).encode(), os.getegid())
    temporary.replace(cache)
    return expected


def atomic_authority(path, digest):
    temporary = path.with_name(path.name + '.new')
    temporary.unlink(missing_ok=True)
    write_private(temporary, (digest + '\n').encode(), os.getegid(), mode=0o600)
    temporary.replace(path)


def provider_cache(directory, data):
    # Provider contents are mutable core state, alongside cache.db. The root
    # snapshot keeps this exact link; the service user owns only its target.
    link = Path(directory) / 'proxies'
    target = Path(data) / 'proxies'
    if link.is_symlink():
        if link.readlink() != target:
            raise ValueError('unexpected provider cache link')
    elif link.exists():
        raise ValueError('provider cache must use the managed data directory')
    else:
        link.symlink_to(target)


class RefreshError(ValueError):
    """Only these fixed reasons may cross into public refresh state."""


REASONS = {'configuration invalid', 'input unreadable', 'validation timeout',
           'snapshot mismatch', 'blocked by audit', 'audit indeterminate',
           'operator authorization required', 'recent health failure', 'unknown', 'node', 'tun', 'dns', 'obs', 'controller-unavailable', 'application'}
PIN_TTL = 3600
HISTORY = 20
AUTO_APPROVAL_CATEGORIES = frozenset(('node_identity', 'node_authentication', 'node_transport'))
AUDIT_CATEGORIES = frozenset((
    'yaml_structure', 'private_server', 'certificate', 'empty_nodes', 'group_reference',
    'hosts_override', 'provider_change', 'rule_provider_change', 'sensitive_route',
    'protected_route', 'route_unknown', 'rule_volume', 'node_volume', 'host_concentration',
    'plaintext_credentials', 'node_identity', 'node_authentication', 'node_transport', 'broad_route', 'audit_error'))


def boot_id(state=Path('/run/proxy-mode')):
    path = Path(state) / 'boot-id'
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, 'r') as stream:
        info = os.fstat(stream.fileno())
        if not stat.S_ISREG(info.st_mode) or info.st_uid != os.geteuid() or info.st_mode & 0o022:
            raise ValueError('invalid boot identity permissions')
        value = stream.read(80).strip()
    if not re.fullmatch(r'[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}', value):
        raise ValueError('invalid boot identity')
    return value


def read_record(path):
    try:
        value = json.loads(Path(path).read_text())
        return value if isinstance(value, dict) else {}
    except (OSError, ValueError):
        return {}


def atomic_record(path, value, mode=0o644):
    temporary = path.with_name(path.name + '.new')
    temporary.unlink(missing_ok=True)
    write_private(temporary, (json.dumps(value, sort_keys=True) + '\n').encode(),
                  os.getegid(), mode=mode)
    temporary.replace(path)


def clean_findings(findings):
    """Only the fixed audit vocabulary and small counters may be published."""
    if not isinstance(findings, dict):
        return None
    result = {'verdict': findings.get('verdict')}
    if result['verdict'] not in ('pass', 'warn', 'deny', 'unknown'):
        return None
    for field in ('deny', 'warn', 'unknown'):
        counters = findings.get(field)
        if not isinstance(counters, dict):
            return None
        kept = {}
        for key, value in counters.items():
            if key not in AUDIT_CATEGORIES or type(value) is not int or not 0 <= value <= 10000:
                return None
            kept[str(key)] = value
        result[field] = kept
    nodes = findings.get('changed_nodes')
    if type(nodes) is int and 0 <= nodes <= 10000:
        result['changed_nodes'] = nodes
    automatic = clean_auto_approval(findings.get('auto_approval'))
    if automatic:
        result['auto_approval'] = automatic
    return result


def selection_issues(value, fallback='selection-unconfirmed'):
    """The audit worker must never publish a subscription name or raw error."""
    codes = ('choice-missing', 'peer-changed', 'group-unconfirmed', 'group-changed',
             'members-changed', 'default-changed', 'selection-unconfirmed')
    roles = ('lf-remote', 'MATCH')
    if isinstance(value, dict) and value and all(key in roles and code in codes for key, code in value.items()):
        return value
    return dict.fromkeys(roles, fallback)


def clean_auto_approval(value):
    if not isinstance(value, dict):
        return None
    categories, nodes, at = value.get('categories'), value.get('nodes'), value.get('at')
    if (not isinstance(categories, dict) or not categories or
            not set(categories) <= AUTO_APPROVAL_CATEGORIES or any(
                type(count) is not int or not 1 <= count <= 10000 for count in categories.values()) or
            type(nodes) is not int or not max(categories.values()) <= nodes <= min(10000, sum(categories.values())) or
            type(at) not in (int, float) or not 0 < at <= time.time()):
        return None
    return dict(categories=categories, nodes=nodes, at=at)


def audit(state, result, policy, digest='', previous_digest='', reason=None, snapshot_at=0,
          findings=None, event_at=None):
    if result not in ('accepted', 'verifying', 'restored') and reason is None:
        reason = 'unknown'
    record = dict(at=time.time() if event_at is None else event_at, boot_id=boot_id(state), result=result, policy=policy,
                  digest=digest, previous_digest=previous_digest,
                  reason=reason if reason in REASONS or reason is None else 'unknown', snapshot_at=snapshot_at)
    if reason == 'operator authorization required' and policy == 'auto':
        record['selection_issues'] = selection_issues(
            findings.get('selection_issues') if isinstance(findings, dict) else None)
    findings = clean_findings(findings)
    if findings is not None:
        record['audit'] = findings
    previous = read_record(state / 'profile-refresh.json')
    automatic = (findings or {}).get('auto_approval') or clean_auto_approval(previous.get('last_auto_approval'))
    if automatic:
        record['last_auto_approval'] = automatic
    if all(previous.get(key) == record[key] for key in ('at', 'boot_id', 'result', 'digest')):
        return previous
    last_accepted = previous.get('last_accepted_at')
    if type(last_accepted) not in (int, float) or not 0 <= last_accepted <= record['at']:
        last_accepted = 0
    if result == 'accepted':
        last_accepted = record['at']
    elif result == 'restored' and type(snapshot_at) in (int, float) and 0 < snapshot_at <= record['at']:
        last_accepted = max(last_accepted, snapshot_at)
    record['last_accepted_at'] = last_accepted
    history = previous.get('history')
    history = history if isinstance(history, list) else []
    entry = {key: record[key] for key in ('at', 'result', 'reason', 'digest', 'snapshot_at')}
    if 'selection_issues' in record:
        entry['selection_issues'] = record['selection_issues']
    entry['policy'] = record['policy']
    if findings is not None:
        entry['audit'] = findings
    history = (history + [entry])[-HISTORY:]
    record['history'] = history
    atomic_record(state / 'profile-refresh.json', record)
    # Only fixed vocabulary and hashes reach the helper journal.
    print('mihomo: profile refresh ' + result + ' · ' + (record['reason'] or 'ok') +
          ' · ' + digest[:12], file=sys.stderr)
    return record


def run_audit(settings, directory, baseline, *, catalog=None):
    """Run the offline content audit as the unprivileged core identity.

    A worker failure is never a pass: it is reported as audit_error so the
    enforce policy can refuse the candidate.
    """
    policy = settings.get('audit_policy', 'off')
    if policy == 'off':
        return None
    error = {'verdict': 'deny', 'deny': {'audit_error': 1}, 'warn': {},
             'unknown': {}}
    setpriv = settings.get('setpriv')
    prefix = [setpriv, '--reuid=mihomo-validate', '--regid=mihomo-core', '--clear-groups',
              '--bounding-set=-all', '--inh-caps=-all', '--ambient-caps=-all',
              '--no-new-privs'] if setpriv else []
    argv = prefix + [settings.get('audit_python', ''), settings.get('audit_tool', ''),
                     settings.get('audit_settings', ''),
                     str(Path(directory) / 'mihomo.yaml')]
    if not all((settings.get('audit_python'), settings.get('audit_tool'),
                settings.get('audit_settings'))):
        return error
    if baseline is not None:
        argv += ['--baseline', str(Path(baseline) / 'mihomo.yaml')]
    if catalog is not None:
        argv.append('--compare-names')
    elif settings.get('_retain_defaults'):
        argv.append('--retain-defaults')
    timeout = min(10, settings.get('_prepare_deadline', time.monotonic() + 10) - time.monotonic())
    if timeout <= 0:
        return error
    try:
        result = subprocess.run(argv, input=catalog, capture_output=True, timeout=timeout)
    except (OSError, subprocess.SubprocessError):
        return error
    if result.returncode != 0 or len(result.stdout) > 65536:
        return error
    try:
        value = json.loads(result.stdout)
    except ValueError:
        return error
    if not isinstance(value, dict) or value.get('verdict') not in (
            'pass', 'warn', 'deny', 'unknown'):
        return error
    for field in ('deny', 'warn', 'unknown'):
        counters = value.get(field)
        if not isinstance(counters, dict) or any(
                key not in AUDIT_CATEGORIES or type(count) is not int or not 0 <= count <= 10000
                for key, count in counters.items()):
            return error
    return value


def source_revocation(settings):
    root = settings.get('source_root')
    return read_record(Path(root) / 'revoking.json') if root else {}


class NoSelectedSource(ValueError):
    pass


def source_directory(settings, identity=None):
    root = Path(settings['source_root'])
    if identity is not None:
        if not isinstance(identity, str) or not re.fullmatch('[a-z0-9][a-z0-9-]{0,63}', identity):
            raise ValueError('source identity')
        target = root / 'sources' / identity
    elif (root / 'selected').is_symlink():
        target = (root / 'selected').resolve(strict=True)
    else:
        if (root / 'selected').exists():
            raise ValueError('source selection')
        raise NoSelectedSource('no selected source')
    if target.parent != root / 'sources' or not re.fullmatch('[a-z0-9][a-z0-9-]{0,63}', target.name) or target.is_symlink():
        raise ValueError('source selection')
    if source_revocation(settings).get('source_id') == target.name:
        raise ValueError('source revocation is in progress')
    info = target.stat()
    if not stat.S_ISDIR(info.st_mode) or info.st_uid != 0 or info.st_mode & 0o077:
        raise ValueError('source directory permissions')
    if json.loads(read_input(target, 'registry.json', 0)).get('id') != target.name:
        raise ValueError('source identity')
    return target


def routing_binding(settings):
    path = settings.get('routing_state')
    if not path:
        return {}
    record = read_record(path)
    if record.get('routing_requested') not in ('rules', 'proxy-only') \
            or type(record.get('routing_epoch')) is not int \
            or record.get('boot_id') != boot_id(Path(settings['state'])) \
            or record.get('routing_policy_digest') != validator_policy_digest(settings):
        raise RefreshError('snapshot mismatch')
    keys = ['routing_requested', 'routing_epoch', 'routing_policy_digest']
    if record['routing_requested'] == 'proxy-only' and 'egress_epoch' in record:
        keys += ['egress_requested', 'egress_epoch']
    return {key: record[key] for key in keys}


def approved_root(settings, source=None):
    root = (source or source_directory(settings)) / 'approved'
    binding = routing_binding(settings)
    if binding:
        return root / binding['routing_requested']
    return root


def apply_semantic_approval(settings, findings, candidate, baseline):
    if not settings.get('source_root') or not findings:
        return findings, False
    root = source_directory(settings)
    try:
        path = root / 'approval.json'
        info = path.lstat()
        if not stat.S_ISREG(info.st_mode) or info.st_uid != 0 or info.st_mode & 0o077:
            return findings, False
        value = json.loads(read_input(root, 'approval.json', 0))
        if (not isinstance(value, dict) or value.get('candidate') != candidate or value.get('baseline') != baseline or
                value.get('revision') != hashlib.sha256(read_input(root, 'registry.json', 0)).hexdigest() or
                value.get('policy') != hashlib.sha256(Path(settings['managed_policy']).read_bytes()).hexdigest() or
                not 0 <= value.get('expires', 0) - time.time() <= 3600):
            return findings, False
        allowed = {'node_identity', 'node_authentication', 'node_transport', 'sensitive_route'}
        categories = set(value['categories'])
        if not categories or not categories <= allowed:
            return findings, False
        automatic = value.get('origin') == 'automatic'
        if automatic:
            configured = set(settings.get('audit_auto_approve', [])) & AUTO_APPROVAL_CATEGORIES
            summary = clean_auto_approval(value)
            # Automatic records never waive another finding, even if the
            # worker's result or the configured audit policy has changed.
            if (settings.get('refresh_policy') != 'auto' or settings.get('audit_policy') != 'enforce' or
                    not baseline or not summary or not categories <= configured or
                    findings.get('unknown') or findings.get('deny') != value['categories'] or
                    findings.get('changed_nodes') != value['nodes'] or
                    value.get('audit_policy') != hashlib.sha256(Path(settings['audit_settings']).read_bytes()).hexdigest() or
                    value.get('validator_policy') != validator_policy_digest(settings)):
                return findings, False
        approved = json.loads(json.dumps(findings))
        for category in categories:
            count = approved['deny'].pop(category, 0)
            if count:
                approved['warn'][category] = count
        approved['verdict'] = ('deny' if approved['deny'] else 'unknown' if approved['unknown']
                               else 'warn' if approved['warn'] else 'pass')
        if automatic:
            approved['auto_approval'] = summary
        return approved, True
    except (OSError, ValueError, TypeError, KeyError):
        return findings, False


def validator_policy_digest(settings):
    return hashlib.sha256(Path(os.environ.get(
        'LF_MANAGED_PROXY_POLICY', settings['managed_policy'])).read_bytes()).hexdigest()


def auto_approve_semantics(settings, findings, candidate, baseline):
    """Publish a short-lived exact approval; only the existing reader grants it."""
    if (not settings.get('source_root') or not baseline or
            settings.get('refresh_policy') != 'auto' or settings.get('audit_policy') != 'enforce'):
        return
    checked = clean_findings(findings)
    configured = set(settings.get('audit_auto_approve', [])) & AUTO_APPROVAL_CATEGORIES
    if (not checked or not checked['deny'] or checked['unknown'] or
            not set(checked['deny']) <= configured):
        return
    # Preserve a still-valid manual or automatic record, including its expiry.
    _, used = apply_semantic_approval(settings, findings, candidate, baseline)
    if used:
        return
    root = source_directory(settings)
    at = time.time()
    value = dict(candidate=candidate, baseline=baseline,
        revision=hashlib.sha256(read_input(root, 'registry.json', 0)).hexdigest(),
        policy=hashlib.sha256(Path(settings['managed_policy']).read_bytes()).hexdigest(),
        validator_policy=validator_policy_digest(settings),
        audit_policy=hashlib.sha256(Path(settings['audit_settings']).read_bytes()).hexdigest(),
        categories=checked['deny'], nodes=checked.get('changed_nodes'),
        origin='automatic', at=at, expires=at + 300)
    if clean_auto_approval(value):
        atomic_record(root / 'approval.json', value, mode=0o600)


def atomic_text(path, text, mode=0o644):
    temporary = path.with_name(path.name + '.new')
    temporary.unlink(missing_ok=True)
    write_private(temporary, text.encode(), os.getegid(), mode=mode)
    temporary.replace(path)


def publish_effective(runtime, state):
    """Publish the content digest of the running normalized YAML."""
    try:
        data = (Path(runtime) / 'effective' / 'mihomo.yaml').read_bytes()
    except OSError:
        return
    atomic_text(Path(state) / 'effective-config-sha256', hashlib.sha256(data).hexdigest() + '\n')
    source = read_record(Path(runtime) / 'effective/source-manifest.json')
    # Schema 2 marks a locally re-rendered routing snapshot; it still comes from
    # a registered controlled source, so it must not read as a legacy profile.
    atomic_record(Path(state) / 'source.json', dict(boot_id=boot_id(state),
        provenance='controlled-fetch' if source.get('schema') in (1, 2) else 'legacy-unverified',
        source_id=source.get('source_id', ''),
        revision=source.get('revision', ''), response_count=len(source.get('responses', {})),
        dropped=source.get('dropped') if type(source.get('dropped')) is int else 0,
        drop_counts=source.get('drop_counts', {}),
        snapshot=snapshot_digest(Path(runtime) / 'effective'),
        upstream_signature='not-verified'))
    atomic_record(Path(state) / 'effective-config.json',
                  dict(boot_id=boot_id(state), yaml_digest=hashlib.sha256(data).hexdigest()))


def pin_candidate(state, digest, health=False, *, selection=False):
    pin = dict(digest=digest, at=time.time(), ttl=PIN_TTL, health=health)
    if selection and not health:
        pin['selection'] = True
    atomic_record(state / 'profile-refresh-pin.json', pin)


def pinned(state, digest, *, prune=True):
    path = state / 'profile-refresh-pin.json'
    pin = read_record(path)
    if pin.get('digest') == digest and pin.get('ttl') == PIN_TTL \
            and isinstance(pin.get('at'), (int, float)) and 0 <= time.time() - pin['at'] < PIN_TTL:
        return True
    if prune:
        path.unlink(missing_ok=True)
    return False


def recheck_pin(settings, pin, retained):
    """Decide whether new evidence warrants repeating validation of a pinned candidate."""
    if not settings.get('source_root') or pin.get('health') is True:
        return False
    if pin.get('selection') is True:
        # Only the serving core can establish the live choices that were
        # unavailable at cold start. An audit approval alone cannot do so.
        return retained and settings.get('preserve_exits') and pin.get('health') is False
    if (source_directory(settings) / 'approval.json').exists():
        return True
    return bool(settings.get('audit_auto_approve') and
                read_record(Path(settings['state']) / 'profile-refresh.json').get('reason')
                in ('blocked by audit', 'audit indeterminate'))


def clear_refresh(state, runtime=None, keep_health_pin=False, settings=None, discard_commit=False):
    state = Path(state)
    commit = state / 'profile-refresh-commit.json'
    if commit.exists():
        if not discard_commit and (state / 'intent').read_text().strip() == 'proxy':
            if runtime is None:
                raise ValueError('snapshot recovery is required before reset')
            complete_commit(Path(runtime), state, settings)
        else:
            commit.unlink()
    (state / 'profile-refresh-restart.json').unlink(missing_ok=True)
    if not keep_health_pin or not (read_record(state / 'profile-refresh-pin.json').get('health') is True or
                                   read_record(state / 'profile-refresh.json').get('result') == 'rolled_back'):
        (state / 'profile-refresh-pin.json').unlink(missing_ok=True)
    for name in ('profile-refresh-verifying.json',):
        (Path(state) / name).unlink(missing_ok=True)
    # Do not leave a public verifying verdict with no pending transaction.
    path = Path(state) / 'profile-refresh.json'
    if read_record(path).get('result') == 'verifying':
        path.unlink(missing_ok=True)


def switch_snapshot(runtime, state, destination, digest):
    link = runtime / '.effective.new'
    link.unlink(missing_ok=True)
    link.symlink_to(destination)
    effective = runtime / 'effective'
    # Publish under the policy lock so transport enforcement reads exactly
    # one snapshot and can bind the next health observation to its digest.
    with (state / 'lock').open('a') as policy_lock:
        fcntl.flock(policy_lock, fcntl.LOCK_EX)
        link.replace(effective)
        atomic_authority(state / 'authorized-config', digest)
        atomic_authority(state / 'config-digest', digest)
    verify(effective, state / 'config-digest', state / 'authorized-config')
    publish_effective(runtime, state)


def prune_snapshots(snapshots, keep):
    for old in snapshots.iterdir():
        if old not in keep:
            shutil.rmtree(old)


def checked_snapshot(runtime, value):
    if not isinstance(value, str) or not re.fullmatch('[0-9a-f]{64}', value):
        raise ValueError('invalid snapshot identity')
    directory = runtime / 'snapshots' / value
    if directory.is_symlink():
        raise ValueError('snapshot directory is a symlink')
    snapshot_metadata(directory)
    if snapshot_digest(directory) != value:
        raise ValueError('snapshot mismatch')
    return directory


def remember_settled(runtime, state, value, snapshot_at, settings=None):
    directory = checked_snapshot(runtime, value)
    # Separate root-owned authority for an older settled snapshot; the main
    # authority always describes the currently selected effective snapshot.
    authority = directory / 'settled-authorization'
    atomic_authority(authority, value)
    verify(directory, authority, authority)
    atomic_record(state / 'profile-refresh-settled.json',
                  dict(boot_id=boot_id(state), digest=value, snapshot_at=snapshot_at), mode=0o600)
    if settings and settings.get('source_root'):
        manifest = read_record(directory / 'source-manifest.json')
        # A health observation can finish after the desktop selected another
        # source. Persist against the snapshot identity, never the selection.
        base = source_directory(settings)
        if base.name != manifest.get('source_id') and base != Path(settings['source_root']):
            base = source_directory(settings, manifest.get('source_id'))
        if manifest.get('revision') != hashlib.sha256(read_input(base, 'registry.json', 0)).hexdigest():
            return  # Registration revoked this candidate while it was observed.
        root = approved_root(settings, base)
        root.mkdir(mode=0o700, parents=True, exist_ok=True)
        destination = root / value
        if not destination.exists():
            pending = Path(tempfile.mkdtemp(prefix='.pending-', dir=root))
            try:
                for name in FILES:
                    if (directory / name).exists():
                        write_private(pending / name, read_input(directory, name, 0), 0, mode=0o600)
                if snapshot_digest(pending) != value:
                    raise ValueError('persistent snapshot mismatch')
                pending.rename(destination)
            finally:
                if pending.exists():
                    shutil.rmtree(pending)
        atomic_record(root / 'settled.json', dict(digest=value, snapshot_at=snapshot_at), mode=0o600)
        for old in root.iterdir():
            if old.is_dir() and old != destination:
                shutil.rmtree(old)


def persistent_source(settings):
    root = approved_root(settings)
    try:
        record = json.loads(read_input(root, 'settled.json', os.geteuid()))
    except FileNotFoundError:
        return None, '', 0
    if not isinstance(record, dict):
        raise ValueError('invalid persistent snapshot identity')
    value = record.get('digest')
    if not isinstance(value, str) or not re.fullmatch('[0-9a-f]{64}', value):
        raise ValueError('invalid persistent snapshot identity')
    source = root / value
    snapshot_metadata(source)
    if source.is_symlink() or snapshot_digest(source) != value:
        raise ValueError('persistent snapshot mismatch')
    manifest = read_record(source / 'source-manifest.json')
    registry = json.loads(read_input(source_directory(settings), 'registry.json', os.geteuid()))
    if manifest.get('source_id') != registry['id']:
        raise ValueError('persistent source identity')
    routing = routing_binding(settings)
    if routing.get('egress_requested') and manifest.get('egress_id') != routing['egress_requested']:
        return None, '', 0
    return source, value, record.get('snapshot_at', 0)


def source_baseline(settings, runtime, gid):
    source, value, stamp = persistent_source(settings)
    if source is None:
        return None, '', 0
    destination = runtime / 'snapshots' / value
    private_dir(destination, gid)
    for name in FILES:
        if (source / name).exists() and not (destination / name).exists():
            write_private(destination / name, read_input(source, name, 0), gid)
    provider_cache(destination, settings['data'])
    if not (destination / 'cache.db').exists():
        (destination / 'cache.db').symlink_to(Path(settings['data']) / 'cache.db')
    if snapshot_digest(destination) != value:
        raise ValueError('restored snapshot mismatch')
    return destination, value, stamp


def restore_persistent(settings, runtime, state, gid, validate):
    """Restore a settled source only after proof under the current policy."""
    directory, value, stamp = source_baseline(settings, runtime, gid)
    if directory is None or not restart_eligible(settings, directory):
        return '', 0
    validate(directory)
    if snapshot_digest(directory) != value:
        raise RefreshError('snapshot mismatch')
    switch_snapshot(runtime, state, directory, value)
    remember_settled(runtime, state, value, stamp)
    return value, stamp


def settled_snapshot(runtime, state):
    path = state / 'profile-refresh-settled.json'
    try:
        info = path.lstat()
    except FileNotFoundError:
        info = None
    if info is not None and (not stat.S_ISREG(info.st_mode) or info.st_uid != os.geteuid()
                             or info.st_mode & 0o077):
        raise ValueError('invalid settled authority permissions')
    record = read_record(path)
    if info is not None and not record:
        raise ValueError('invalid settled authority')
    if not record:
        return None, '', 0
    if record.get('boot_id') != boot_id(state):
        raise ValueError('settled authority belongs to a different boot')
    directory = checked_snapshot(runtime, record.get('digest'))
    authority = directory / 'settled-authorization'
    verify(directory, authority, authority)
    return directory, record['digest'], record['snapshot_at']


def complete_commit(runtime, state, settings=None):
    """Replay an intent journal after interruption between atomic replacements."""
    path = state / 'profile-refresh-commit.json'
    if not path.exists():
        return
    info = path.lstat()
    if not stat.S_ISREG(info.st_mode) or info.st_uid != os.geteuid() or info.st_mode & 0o077:
        raise ValueError('invalid snapshot transaction permissions')
    commit = read_record(path)
    if commit.get('boot_id') != boot_id(state) or commit.get('kind') not in ('import', 'rollback', 'refuse'):
        raise ValueError('invalid snapshot transaction')
    if (state / 'intent').read_text().strip() != 'proxy':
        raise ValueError('proxy intent was revoked during commit')
    directory = checked_snapshot(runtime, commit.get('target'))
    record = commit['record']
    if record.get('routing_epoch') is not None:
        selected = read_record(state / 'routing.json')
        keys = ('routing_requested', 'routing_epoch', 'routing_policy_digest')
        if 'egress_epoch' in record:
            keys += ('egress_requested', 'egress_epoch')
        if any(record.get(key) != selected.get(key) for key in
               keys):
            raise ValueError('snapshot transaction belongs to another routing epoch')
    if commit['kind'] == 'refuse':
        with (state / 'lock').open('a') as policy_lock:
            fcntl.flock(policy_lock, fcntl.LOCK_EX)
            effective = runtime / 'effective'
            if effective.is_symlink() and effective.resolve() != directory:
                raise ValueError('refused snapshot is no longer effective')
            for name in ('authorized-config', 'config-digest', 'authorization.json', 'source.json',
                         'effective-config-sha256', 'effective-config.json', 'snapshot-verification.json'):
                (state / name).unlink(missing_ok=True)
            effective.unlink(missing_ok=True)
        audit(state, 'refused', record['policy'], record['digest'], reason=record['rollback_reason'],
              snapshot_at=record['snapshot_at'], event_at=commit['at'])
        (state / 'profile-refresh-verifying.json').unlink(missing_ok=True)
        path.unlink()
        return True
    if settings and settings.get('source_root'):
        if commit['kind'] == 'import':
            compatible = source_snapshot_current(settings, directory, selected=True) and (
                record.get('audit_context') == audit_context(settings))
        else:
            compatible = restart_eligible(settings, directory)
        if not compatible:
            path.unlink()
            return False
    switch_snapshot(runtime, state, directory, commit['target'])
    pending = state / 'profile-refresh-verifying.json'
    if commit['kind'] == 'import':
        atomic_record(pending, record, mode=0o600)
        audit(state, 'verifying', record['policy'], record['digest'], record['previous_digest'],
              snapshot_at=record['snapshot_at'], findings=record.get('audit'), event_at=record['at'])
    else:
        if not pinned(state, record['digest']):
            pin_candidate(state, record['digest'], health=True)
        audit(state, 'rolled_back', record['policy'], record['digest'], record['previous_digest'],
              record['rollback_reason'], record['previous_snapshot_at'], record.get('audit'),
              event_at=commit['at'])
        atomic_record(state / 'profile-refresh-restart.json',
                      dict(boot_id=boot_id(state), digest=commit['target']), mode=0o600)
        pending.unlink(missing_ok=True)
    path.unlink()
    return True


def commit_snapshot(runtime, state, target, record, kind='import', settings=None):
    checked_snapshot(runtime, target)
    atomic_record(state / 'profile-refresh-commit.json',
                  dict(boot_id=boot_id(state), kind=kind, target=target, record=record, at=time.time()), mode=0o600)
    if complete_commit(runtime, state, settings) is False:
        raise RefreshError('snapshot mismatch')


@contextmanager
def source_lock(settings, blocking=True):
    root = settings.get('source_root')
    if root:
        with (Path(root) / 'source.lock').open('a') as lock:
            try:
                fcntl.flock(lock, fcntl.LOCK_SH | (0 if blocking else fcntl.LOCK_NB))
            except BlockingIOError:
                if blocking:
                    raise
                yield False
                return
            yield True
    else:
        yield True


@contextmanager
def activation_lock(settings):
    """Serialize core restarts without blocking an explicit direct-mode off."""
    with (Path(settings['state']) / 'source-activation.lock').open('a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        yield


def matches_registration(root, manifest):
    registry = read_input(root, 'registry.json', os.geteuid())
    return (manifest.get('source_id') == json.loads(registry)['id']
            and manifest.get('revision') == hashlib.sha256(registry).hexdigest())


def current_generation(root):
    return registered_generation(root, (root / 'current').resolve(strict=True))


class SourceRevisionChanged(ValueError):
    pass


def registered_generation(root, directory):
    if directory.parent != root / 'generations' or not re.fullmatch('[0-9a-f]{64}', directory.name):
        raise ValueError('unregistered source generation')
    info = directory.lstat()
    if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.geteuid() or info.st_mode & 0o077:
        raise ValueError('source generation permissions')
    raw = read_input(directory, 'source-manifest.json', os.geteuid())
    manifest = json.loads(raw)
    if not matches_registration(root, manifest):
        raise SourceRevisionChanged('source revision revoked')
    if (hashlib.sha256(json.dumps(manifest, sort_keys=True).encode()).hexdigest() != directory.name
            or hashlib.sha256(read_input(directory, 'mihomo.yaml', os.geteuid())).hexdigest() != manifest.get('yaml')):
        raise RefreshError('snapshot mismatch')
    return directory, manifest


def source_input(settings):
    directory, manifest = current_generation(source_directory(settings))
    if not matches_source_policy(settings, manifest):
        raise RefreshError('snapshot mismatch')
    return dict(settings, gui_data=str(directory), desktop_uid=0), str(directory / 'mihomo.yaml')


def prepared_source(settings, expected):
    inputs, config = source_input(settings)
    directory = Path(config).parent
    routing = routing_binding(settings)
    if (routing.get('routing_requested') == 'proxy-only' and not routing.get('egress_requested')
            or snapshot_digest(directory) != expected):
        raise RefreshError('snapshot mismatch')
    return inputs, config


def matches_source_policy(settings, manifest):
    renderer = settings.get('renderer_settings')
    if renderer is not None and manifest.get('renderer_settings') != hashlib.sha256(
            json.dumps(renderer, sort_keys=True).encode()).hexdigest():
        return False
    routing = routing_binding(settings)
    return ((not routing or manifest.get('routing', routing['routing_requested']) == routing['routing_requested'])
            and (not routing.get('egress_requested') or manifest.get('egress_id') == routing['egress_requested'])
            and manifest.get('policy') == validator_policy_digest(settings))


def chain_sources_current(settings, chain):
    # Check each role against a current registration and health-accepted
    # snapshot. No URL, registry contents or full node list enters the core.
    for origin in (chain or {}).get('origins', {}).values():
        root = source_directory(settings, origin['source_id'])
        identity = origin['accepted']
        if (not re.fullmatch('[a-f0-9]{64}', identity) or not matches_registration(root, origin)):
            return False
        for folder in (root / 'approved', root / 'approved/rules', root / 'approved/proxy-only'):
            if read_record(folder / 'settled.json').get('digest') != identity:
                continue
            directory = folder / identity
            if directory.is_symlink() or snapshot_digest(directory) != identity:
                return False
            if not matches_registration(root, read_record(directory / 'source-manifest.json')):
                return False
            break
        else:
            return False
    return True


def source_snapshot_current(settings, directory, selected=False):
    try:
        manifest = json.loads(read_input(directory, 'source-manifest.json', os.geteuid()))
        root = source_directory(settings, None if selected else manifest.get('source_id'))
        return (matches_registration(root, manifest) and matches_source_policy(settings, manifest)
                and chain_sources_current(settings, manifest.get('chain')))
    except (OSError, ValueError, subprocess.SubprocessError):
        return False


def forwarding_comparison(settings, baseline, candidate, *, compare_names=False):
    """Only the unprivileged audit can complete a potential rename comparison."""
    if not all(source_snapshot_current(settings, path, selected=True) for path in (baseline, candidate)):
        return None
    manifests = [read_record(path / 'source-manifest.json') for path in (baseline, candidate)]
    for manifest in manifests:
        if manifest.get('schema') not in (1, 2) or not isinstance(manifest.get('assets'), dict) \
                or not re.fullmatch('[0-9a-f]{64}', manifest.get('yaml', '')):
            return None
    # Both accepted snapshots and the staged candidate have been checked against
    # their complete asset manifest. Source-data also binds future local renders.
    informational = {'responses', 'dropped', 'drop_counts', 'worker', 'local_routing', 'schema', 'routing'}
    left, right = ({k: v for k, v in manifest.items() if k not in informational} for manifest in manifests)
    if left == right and (baseline / 'mihomo.yaml').read_bytes() == (candidate / 'mihomo.yaml').read_bytes():
        return 'identical'
    if not compare_names:
        return None
    for manifest in manifests:
        if (manifest.get('routing', 'rules') != 'rules' or manifest.get('egress_id') is not None
                or not all(re.fullmatch('[0-9a-f]{64}', manifest.get(key) or '')
                           for key in ('worker', 'renderer_settings', 'source_data'))):
            return None
    if (manifests[0]['worker'] != manifests[1]['worker']
            or {k: v for k, v in left.items() if k not in ('yaml', 'source_data')} !=
               {k: v for k, v in right.items() if k not in ('yaml', 'source_data')}):
        return None
    return 'compare-names'


def audit_context(settings):
    mode = settings.get('audit_policy', 'off')
    path = settings.get('audit_settings')
    if mode == 'off':
        return [mode]
    return [mode, settings.get('audit_tool'), hashlib.sha256(Path(path).read_bytes()).hexdigest() if path else None]


def restart_eligible(settings, directory, selected=False):
    """Check an already authorized snapshot against its own registration and today's policy."""
    if not settings.get('source_root'):
        return True
    try:
        if not source_snapshot_current(settings, directory, selected=selected):
            return False
        enforce_audit(settings, run_audit(settings, directory, None))
        return True
    except (OSError, ValueError, subprocess.SubprocessError):
        return False


def startup_input(settings):
    """Prefer an intact accepted source under the current managed policy."""
    source = source_directory(settings)
    try:
        approved = approved_root(settings, source)
        record = json.loads(read_input(approved, 'settled.json', 0))
    except FileNotFoundError:
        return source_input(settings)
    value = record.get('digest') if isinstance(record, dict) else None
    if not isinstance(value, str) or not re.fullmatch('[0-9a-f]{64}', value):
        raise RefreshError('snapshot mismatch')
    directory = approved / value
    snapshot_metadata(directory)
    if directory.is_symlink() or snapshot_digest(directory) != value:
        raise RefreshError('snapshot mismatch')
    manifest = json.loads(read_input(directory, 'source-manifest.json', 0))
    if manifest.get('source_id') != json.loads(read_input(source, 'registry.json', 0))['id']:
        raise RefreshError('snapshot mismatch')
    if not matches_registration(source, manifest) or not matches_source_policy(settings, manifest):
        return source_input(settings)
    if settings.get('routing_state'):
        try:
            _, current = current_generation(source)
        except (OSError, ValueError):
            current = {}
        if (current.get('local_routing') and any(current.get(key) != manifest.get(key) for key in ('source_data', 'worker'))
                and matches_source_policy(settings, current)):
            return source_input(settings)
    return dict(settings, gui_data=str(directory), desktop_uid=0, _accepted_startup=True), str(directory / 'mihomo.yaml')


def copy_candidate_inputs(settings, candidate_config, candidate, gid):
    """Copy immutable inputs without touching live cache or snapshot authority."""
    write_private(candidate / 'mihomo.yaml', candidate_config, gid)
    if settings.get('source_root'):
        write_private(candidate / 'source-manifest.json',
                      read_input(settings['gui_data'], 'source-manifest.json', settings['desktop_uid']), gid)
        manifest = read_record(Path(settings['gui_data']) / 'source-manifest.json')
        if 'source_data' in manifest or (Path(settings['gui_data']) / 'source-data.json').exists():
            data = read_input(settings['gui_data'], 'source-data.json', settings['desktop_uid'])
            if manifest.get('source_data') != hashlib.sha256(data).hexdigest():
                raise ValueError('source content baseline mismatch')
            write_private(candidate / 'source-data.json', data, gid)
    names = os.listdir(settings['gui_data'])
    for target, aliases in ASSETS.items():
        matches = [name for name in names if name.lower() in aliases]
        if len(matches) > 1:
            raise ValueError('ambiguous database names: ' + target)
        if matches:
            write_private(candidate / target,
                          read_input(settings['gui_data'], matches[0], settings['desktop_uid']), gid)
    if settings.get('source_root'):
        for name, expected in manifest.get('assets', {}).items():
            if name not in ASSETS or hashlib.sha256(read_input(candidate, name, 0)).hexdigest() != expected:
                raise ValueError('source asset mismatch')
        if 'assets' in manifest and any((candidate / name).exists() and name not in manifest['assets'] for name in ASSETS):
            raise ValueError('unregistered source asset')


def enforce_audit(settings, findings):
    if findings is not None and settings.get('audit_policy') == 'enforce':
        deny, unknown = findings.get('deny') or {}, findings.get('unknown') or {}
        if 'audit_error' in deny or unknown:
            raise RefreshError('audit indeterminate')
        if deny:
            raise RefreshError('blocked by audit')


def validate_snapshot(settings, real, directory, log):
    """Run the same unprivileged managed parser for prechecks and imports."""
    log = Path(log)
    log.unlink(missing_ok=True)
    remaining = settings['_prepare_deadline'] - time.monotonic()
    if remaining <= 0:
        raise subprocess.TimeoutExpired('managed validation', 11)
    with log.open('wb') as stream:
        log.chmod(0o600)
        result = subprocess.run([
            settings['setpriv'], '--reuid=mihomo-validate', '--regid=mihomo-core', '--clear-groups',
            '--bounding-set=-all', '--inh-caps=-all', '--ambient-caps=-all', '--no-new-privs',
            real, '-t', '-d', str(directory), '-f', str(directory / 'mihomo.yaml')],
            env=dict(os.environ, LF_MANAGED_PROXY_POLICY=os.environ.get(
                'LF_MANAGED_PROXY_POLICY', settings['managed_policy'])),
            stdout=stream, stderr=stream, timeout=remaining)
    if result.returncode:
        raise RefreshError('configuration invalid')


def stage(settings, config, validate):
    with source_lock(settings):
        return stage_locked(settings, config, validate)


def stage_chain(settings, record, validate):
    runtime, state = Path(settings['runtime']), Path(settings['state'])
    directory = runtime / 'chain'
    if (record.get('routing_phase') not in ('verifying', 'ready') or directory.is_symlink()
            or not source_snapshot_current(settings, directory, selected=True)):
        raise RefreshError('snapshot mismatch')
    routing_binding(settings)
    expected = record.get('chain_snapshot')
    manifest = read_record(directory / 'source-manifest.json')
    if (manifest.get('chain') != record['chain'] or (directory / 'source-data.json').exists()
            or snapshot_digest(directory, {'mihomo.yaml': record['chain']['exit_digest']}) != expected):
        raise RefreshError('snapshot mismatch')
    window = state / 'authorize-window'
    if not (window.exists() and 0 <= time.time() - window.stat().st_mtime <= 300):
        if verify(runtime / 'effective', state / 'config-digest', state / 'authorized-config') != expected:
            raise RefreshError('snapshot mismatch')
    window.unlink(missing_ok=True)
    cache = directory / 'cache.db'
    if not cache.is_symlink():
        cache.symlink_to(Path(settings['data']) / 'cache.db')
    validate(directory)
    enforce_audit(settings, run_audit(settings, directory, None))
    if (state / 'intent').read_text().strip() != 'proxy' or snapshot_digest(directory) != expected:
        raise RefreshError('snapshot mismatch')
    switch_snapshot(runtime, state, directory, expected)


def stage_locked(settings, config, validate):
    runtime, state = Path(settings['runtime']), Path(settings['state'])
    gid = settings['core_gid']
    policy = settings.get('refresh_policy', 'strict')
    if policy not in ('strict', 'auto'):
        raise ValueError('unknown refresh policy')
    snapshots, effective = runtime / 'snapshots', runtime / 'effective'
    auth, digest = state / 'authorized-config', state / 'config-digest'
    pending_path = state / 'profile-refresh-verifying.json'
    with (state / 'authorization.lock').open('a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        if (state / 'intent').read_text().strip() != 'proxy':
            raise ValueError('proxy intent is required')
        if source_revocation(settings).get('protect'):
            raise ValueError('source revocation is in progress')
        record = read_record(settings['routing_state']) if settings.get('routing_state') else {}
        if record.get('chain'):
            return stage_chain(settings, record, validate)
        if settings.get('routing_state') and not record:
            raise RefreshError('snapshot mismatch')
        private_dir(snapshots, gid)
        complete_commit(runtime, state, settings)
        window = state / 'authorize-window'
        authorized = False
        prepared = ''
        try:
            age = time.time() - window.stat().st_mtime
            authorized = 0 <= age <= 300
            if authorized and settings.get('source_root'):
                prepared = window.read_text().strip()
        except FileNotFoundError:
            pass
        window.unlink(missing_ok=True)
        automatic_recovery = prepared.startswith('automatic:')
        if automatic_recovery:
            prepared = prepared.removeprefix('automatic:')
        activation = state / 'source-activation.json'
        permit = read_record(activation)
        activation.unlink(missing_ok=True)
        if authorized:
            clear_refresh(state, runtime, keep_health_pin=bool(settings.get('source_root')), settings=settings)

        previous, previous_digest, previous_at = None, '', 0
        # Never fall back to an unverified/tampered snapshot. Explicit grants
        # can repair an absent authority, just as in strict mode before auto.
        if not authorized or (auth.exists() and digest.exists()):
            if auth.exists() or digest.exists() or (effective.exists() and not settings.get('source_root')):
                previous_digest = verify(effective, digest, auth)
                previous = effective.resolve()
                previous_at = read_record(state / 'profile-refresh.json').get('snapshot_at') or previous.stat().st_mtime
        settled, settled_digest, settled_at = settled_snapshot(runtime, state)
        if previous is None and settled is not None and not restart_eligible(settings, settled):
            settled, settled_digest, settled_at = None, '', 0
        candidate = None
        candidate_digest = ''
        validated = False
        restarting = False
        findings = None
        audit_policy = None
        used_approval = False
        phase = 'input unreadable'
        try:
            if settings.get('source_root'):
                if prepared:
                    settings, config = prepared_source(settings, prepared)
                else:
                    settings, config = (startup_input(settings) if (authorized or previous is None) and policy == 'auto'
                                        else source_input(settings))
            # Keep a fingerprint even when UTF-8/controller normalization fails.
            relative = Path(os.path.abspath(config)).relative_to(settings['gui_data'])
            raw = read_input(settings['gui_data'], relative, settings['desktop_uid'])
            candidate_digest = hashlib.sha256(raw).hexdigest()
            if not authorized and policy == 'auto' and previous is not None \
                    and read_record(state / 'profile-refresh-pin.json').get('digest') == candidate_digest \
                    and pinned(state, candidate_digest) and restart_eligible(settings, previous):
                provider_cache(effective, settings['data'])
                publish_effective(runtime, state)
                return
            phase = 'configuration invalid'
            candidate_config = config_input(settings, config, raw)
            candidate_config = system_control_input(settings, candidate_config, previous)
            if not authorized and previous is not None:
                if candidate_config == (effective / 'mihomo.yaml').read_bytes() and (
                        not settings.get('source_root') or
                        read_input(settings['gui_data'], 'source-manifest.json', 0) ==
                        (effective / 'source-manifest.json').read_bytes()) and restart_eligible(settings, previous):
                    restarting = True
                    provider_cache(effective, settings['data'])
                    validate(effective)
                    verify(effective, digest, auth)
                    publish_effective(runtime, state)
                    return
                if policy == 'strict':
                    audit(state, 'refused', policy, candidate_digest, previous_digest,
                          reason='operator authorization required', snapshot_at=previous_at)
                    raise RefreshError('configuration changed; run mihomo-on to authorize it')
            if not authorized and policy == 'strict':
                raise RefreshError('snapshot authorization is missing')

            candidate = Path(tempfile.mkdtemp(prefix='.candidate-', dir=snapshots))
            private_dir(candidate, gid)
            phase = 'input unreadable'
            copy_candidate_inputs(settings, candidate_config, candidate, gid)
            (candidate / 'cache.db').symlink_to(Path(settings['data']) / 'cache.db')
            provider_cache(candidate, settings['data'])
            candidate_digest = snapshot_digest(candidate)
            pin = read_record(state / 'profile-refresh-pin.json')
            if ((prepared or previous is None and not authorized) and pinned(state, candidate_digest)
                    and pin.get('health') is True):
                raise RefreshError('recent health failure')
            activation_current = (not authorized and permit.get('candidate') == candidate_digest
                                  and permit.get('boot_id') == boot_id(state)
                                  and type(permit.get('at')) in (int, float)
                                  and 0 <= time.monotonic() - permit['at'] <= 90)
            retained = (activation_current and bool(previous_digest)
                        and permit.get('retained_baseline') == previous_digest)
            if (not authorized and policy == 'auto' and previous is not None and pinned(state, candidate_digest)
                    and not recheck_pin(settings, pin, retained) and restart_eligible(settings, previous)):
                # Preserve rolled_back and the original sanitized rejection on
                # service restarts; do not extend the pin's TTL.
                verify(effective, digest, auth)
                provider_cache(effective, settings['data'])
                publish_effective(runtime, state)
                return
            phase = 'configuration invalid'
            validate(candidate)
            phase = 'snapshot mismatch'
            if snapshot_digest(candidate) != candidate_digest:
                raise RefreshError('snapshot mismatch')
            destination = snapshots / candidate_digest
            if destination.exists() and snapshot_digest(destination) != candidate_digest:
                raise RefreshError('snapshot mismatch')
            baseline, baseline_digest = settled, settled_digest
            if settings.get('source_root'):
                baseline, baseline_digest, baseline_at = source_baseline(settings, runtime, gid)
                audit_policy = audit_context(settings)
            # A warm queued activation has already checked the live choices.
            # At cold recovery or an unrelated restart no catalog is available.
            # Account for every possible cached choice on the same source.
            if (settings.get('preserve_exits') and policy == 'auto' and baseline is not None
                    and candidate_digest != baseline_digest and (not prepared or automatic_recovery)
                    and routing_binding(settings).get('routing_requested') == 'rules'
                    and not retained and not (activation_current and permit.get('manual') is True)):
                settings = dict(settings, _retain_defaults=True)
            findings = run_audit(settings, candidate, baseline)
            if settings.get('_retain_defaults') and not (findings and findings.pop('exits_preserved', False) is True):
                if findings and (findings.get('unknown') or
                        set(findings.get('deny', {})) - AUTO_APPROVAL_CATEGORIES):
                    enforce_audit(settings, findings)
                raise RefreshError('operator authorization required')
            auto_approve_semantics(settings, findings, candidate_digest, baseline_digest)
            findings, used_approval = apply_semantic_approval(settings, findings, candidate_digest, baseline_digest)
            enforce_audit(settings, findings)
            if settings.get('source_root') and audit_policy != audit_context(settings):
                raise RefreshError('snapshot mismatch')
            if snapshot_digest(candidate) != candidate_digest:
                raise RefreshError('snapshot mismatch')
            if settings.get('_accepted_startup') and candidate_digest == baseline_digest:
                # Static policy and audit are repeated. Live health still gates
                # B, but an already accepted snapshot needs no new probation.
                switch_snapshot(runtime, state, baseline, baseline_digest)
                remember_settled(runtime, state, baseline_digest, baseline_at)
                audit(state, 'restored', policy, baseline_digest, baseline_digest,
                      snapshot_at=baseline_at, findings=findings)
                return
            if settings.get('source_root') and settled is None and baseline is not None \
                    and source_snapshot_current(settings, baseline, selected=True):
                remember_settled(runtime, state, baseline_digest, baseline_at)
                settled, settled_digest, settled_at = baseline, baseline_digest, baseline_at
            validated = True
        except (OSError, ValueError, subprocess.SubprocessError) as error:
            reason = ('validation timeout' if isinstance(error, subprocess.TimeoutExpired) else
                      str(error) if isinstance(error, RefreshError) and str(error) in REASONS else
                      'input unreadable' if isinstance(error, OSError) else phase)
            if policy == 'strict' or restarting:
                if read_record(state / 'profile-refresh.json').get('result') != 'refused':
                    audit(state, 'refused', policy, candidate_digest, previous_digest,
                          reason, previous_at, findings)
                raise
            if previous is not None and restart_eligible(settings, previous):
                verify(effective, digest, auth)
                provider_cache(effective, settings['data'])
            elif settings.get('source_root') and not settings.get('_accepted_startup'):
                try:
                    previous_digest, previous_at = restore_persistent(settings, runtime, state, gid, validate)
                except (OSError, ValueError, subprocess.SubprocessError):
                    previous_digest = ''
            else:
                previous_digest = ''
            if not previous_digest:
                audit(state, 'refused', policy, candidate_digest, reason=reason, findings=findings)
                raise RefreshError(reason) from None
            if candidate_digest:
                pin_candidate(state, candidate_digest, selection=reason == 'operator authorization required')
            audit(state, 'fallback', policy, candidate_digest, previous_digest, reason, previous_at,
                  findings)
            return
        finally:
            # Successful candidates are retained below; failed/unchanged ones
            # are removed even when parsing timed out or a pin short-circuited.
            if candidate is not None and not validated:
                shutil.rmtree(candidate)
                candidate = None

        try:
            if (state / 'intent').read_text().strip() != 'proxy':
                raise ValueError('proxy intent was revoked during validation')
            destination = snapshots / candidate_digest
            if destination.exists():
                if snapshot_digest(destination) != candidate_digest:
                    raise ValueError('stored snapshot was modified')
                provider_cache(destination, settings['data'])
            else:
                candidate.rename(destination)
            stamp = time.time()
            transaction = dict(at=stamp, boot_id=boot_id(state), policy=policy, digest=candidate_digest,
                               startup=authorized,
                               previous_digest=settled_digest, snapshot_at=stamp, audit=findings,
                               previous=str(settled) if settled else None,
                               previous_snapshot_at=settled_at, monotonic_seconds=time.monotonic())
            transaction.update(routing_binding(settings))
            if settings.get('source_root'):
                transaction['audit_context'] = audit_policy
            commit_snapshot(runtime, state, candidate_digest, transaction, settings=settings)
            if used_approval:
                (source_directory(settings) / 'approval.json').unlink(missing_ok=True)
            prune_snapshots(snapshots, {destination, settled})
        finally:
            if candidate is not None and candidate.exists():
                shutil.rmtree(candidate)


def verify_refresh(settings, restart=None):
    """Settle or roll back one boot-scoped transaction, under operator + auth locks."""
    runtime, state = Path(settings['runtime']), Path(settings['state'])
    pending_path = state / 'profile-refresh-verifying.json'
    recovery = state / 'profile-refresh-restart.json'
    with activation_lock(settings):
        with (state / 'operator.lock').open('a') as operator:
            fcntl.flock(operator, fcntl.LOCK_EX)
            # Never hold the operator lock waiting for a network fetch: off must
            # remain available. The next timer round retries a busy source store.
            with source_lock(settings, blocking=False) as acquired:
                if not acquired:
                    return
                with (state / 'authorization.lock').open('a') as lock:
                    fcntl.flock(lock, fcntl.LOCK_EX)
                    if source_revocation(settings).get('protect'):
                        return
                    complete_commit(runtime, state, settings)
                    record = read_record(pending_path)
                    if recovery.exists():
                        record = None
                    elif not record or record.get('boot_id') != boot_id(state):
                        return
                    if record and time.monotonic() - record['monotonic_seconds'] < 60 and not early_health_failure(settings, record):
                        return
                    if (state / 'intent').read_text().strip() != 'proxy':
                        clear_refresh(state, runtime, settings=settings)
                        return
                    if not record:
                        # The authority restore committed, but a previous restart was
                        # interrupted or failed. Retain this marker until recovery.
                        recovery_record = read_record(recovery)
                        if recovery_record.get('boot_id') != boot_id(state):
                            raise ValueError('invalid core recovery record')
                        if verify(runtime / 'effective', state / 'config-digest', state / 'authorized-config') != recovery_record.get('digest'):
                            raise ValueError('core recovery authority changed')
                    else:
                        verify_pending_refresh(settings, record)
                        if not recovery.exists():
                            return
                # Keep the selected source stable across rollback. Off owns
                # cleanup if it takes over after we release the control locks.
                fcntl.flock(operator, fcntl.LOCK_UN)
                if (state / 'intent').read_text().strip() != 'proxy':
                    return
                if source_revocation(settings).get('protect'):
                    return
                try:
                    if restart is None:
                        restart_core(settings)
                    else:
                        restart()
                except (OSError, ValueError, subprocess.SubprocessError):
                    if (state / 'intent').read_text().strip() != 'proxy':
                        return
                    raise
        with (state / 'authorization.lock').open('a') as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            recovery.unlink(missing_ok=True)


def early_health_failure(settings, record):
    state = Path(settings['state'])
    if record.get('startup') or not record.get('previous') or time.monotonic() - record['monotonic_seconds'] < settings.get('refresh_failure_grace_seconds', 20):
        return False
    health = read_record(state / 'health.json')
    mode = read_record(state / 'state.json')
    at, streak = health.get('at'), health.get('failure_streak')
    requests = {'mixed-tcp'} | ({'fake-ip-tcp'} if settings.get('require_tun') else set())
    return (health.get('ok') is False and health.get('reason') != 'observer-unavailable'
        and health.get('boot_id') == record['boot_id']
        and health.get('digest') == record['digest'] and type(streak) is int and streak >= 2
        and type(health.get('policy_version')) is int and health['policy_version'] == mode.get('policy_version')
        and type(at) in (int, float) and record['at'] <= at <= time.time() and time.time() - at <= 15
        and requests <= set(health.get('scope', {}).get('requests', [])))


def verify_pending_refresh(settings, record):
    runtime, state = Path(settings['runtime']), Path(settings['state'])
    pending_path = state / 'profile-refresh-verifying.json'
    current = verify(runtime / 'effective', state / 'config-digest', state / 'authorized-config')
    if current != record['digest']:
        raise ValueError('pending snapshot authority changed')
    health = read_record(state / 'health.json')
    mode = read_record(state / 'state.json')
    binding = routing_binding(settings)
    if any(record.get(key) != value for key, value in binding.items()):
        raise ValueError('pending routing transaction differs')
    now = time.time()
    fresh = (health.get('boot_id') == record['boot_id'] and health.get('digest') == current
             and max(record['at'], now - 60) <= health.get('at', 0) <= now
             and all(health.get(key) == value for key, value in binding.items()))
    healthy = fresh and mode.get('mode') == 'proxy' and health.get('ok') is True
    previous = Path(record['previous']) if record.get('previous') else None
    current_authority = not settings.get('source_root') or (
        source_snapshot_current(settings, (runtime / 'effective').resolve()) and record.get('audit_context') == audit_context(settings))
    if current_authority and mode.get('reason') == 'observer-unavailable':
        return
    # A single soft miss at the observation boundary, or a degraded Rules
    # lease, is not enough evidence to reject a serving candidate. Leave it
    # pending for another full round without extending the network lease.
    if (current_authority and fresh and mode.get('mode') == 'proxy' and health.get('ok') is False
            and type(health.get('policy_version')) is int and health['policy_version'] == mode.get('policy_version')
            and time.monotonic() - record['monotonic_seconds'] < 90
            and (health.get('reason') == 'rules-degraded'
                 or health.get('failure_streak') == 1 and health.get('reason') in ('obs', 'dns', 'application', 'node'))):
        return
    if healthy and current_authority:
        remember_settled(runtime, state, current, record['snapshot_at'], settings)
        audit(state, 'accepted', record['policy'], current, record['previous_digest'],
              snapshot_at=record['snapshot_at'], findings=record.get('audit'))
        pending_path.unlink()
        (state / 'profile-refresh-pin.json').unlink(missing_ok=True)
        prune_snapshots(runtime / 'snapshots', {(runtime / 'effective').resolve(), previous})
        return
    reason = mode.get('reason', '').split(':')[0]
    if fresh and health.get('ok') is False:
        reason = health.get('reason') or reason
    reason = ('tun' if reason in ('tun', 'no-tun', 'route', 'direct-mode', 'core-gone', 'config') else
              reason if reason in ('dns', 'obs', 'node', 'controller-unavailable', 'application') else 'obs')
    if not current_authority:
        reason = 'snapshot mismatch'
    if previous is None and reason in ('dns', 'obs', 'controller-unavailable', 'application'):
        # Keep the first audited candidate on probation in C. The verifier
        # can settle it when the resolver or controller becomes available.
        return
    pin_candidate(state, current, health=True)
    if previous is None:
        commit_snapshot(runtime, state, current, dict(record, rollback_reason=reason), kind='refuse', settings=settings)
        return
    snapshots = runtime / 'snapshots'
    if previous.parent != snapshots or previous.name != record['previous_digest']:
        raise ValueError('invalid rollback snapshot location')
    if snapshot_digest(previous) != record['previous_digest']:
        raise ValueError('rollback snapshot digest mismatch')
    snapshot_metadata(previous)
    authority = previous / 'settled-authorization'
    verify(previous, authority, authority)
    transaction = dict(record, rollback_reason=reason)
    try:
        commit_snapshot(runtime, state, record['previous_digest'], transaction, kind='rollback', settings=settings)
    except RefreshError:
        commit_snapshot(runtime, state, current, transaction, kind='refuse', settings=settings)


@contextmanager
def core_controller(settings, pid):
    if type(pid) is not int or pid <= 0:
        raise ValueError('managed core is not running')
    with socket.socket(socket.AF_UNIX) as probe:
        probe.settimeout(1)
        probe.connect(str(Path(settings['runtime']) / 'core/mihomo.sock'))
        peer_pid, peer_uid, _ = struct.unpack('3i',
            probe.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, struct.calcsize('3i')))
        if peer_pid != pid or peer_uid != settings['core_uid']:
            raise ValueError('managed core controller identity differs')
        yield probe


def confirm_core_controller(settings, pid):
    with core_controller(settings, pid):
        pass


def core_pid(settings):
    output = subprocess.check_output(
        [settings['systemctl'], 'show', '-p', 'MainPID', '--value', settings['core_unit']],
        text=True, timeout=3)
    pid = int(output)
    confirm_core_controller(settings, pid)
    return pid


def wait_controller(settings):
    pid = int(os.environ['MAINPID'])
    deadline = time.monotonic() + 28
    while True:
        try:
            confirm_core_controller(settings, pid)
            return
        except (OSError, ValueError):
            if time.monotonic() >= deadline:
                raise ValueError('managed core controller readiness timed out') from None
            time.sleep(0.1)


def restart_core(settings):
    if (Path(settings['state']) / 'intent').read_text().strip() != 'proxy':
        raise ValueError('proxy intent is required')
    subprocess.run([settings['systemctl'], 'restart', settings['core_unit']], check=True, timeout=47)
    core_pid(settings)


def main():
    if sys.argv[1] == 'verify':
        verify(*sys.argv[2:5], fast='--fast' in sys.argv[5:])
        return
    if os.geteuid() != 0:
        raise ValueError('staging requires the root coordinator')
    if sys.argv[1] == 'initialize-boot':
        state = Path(sys.argv[2])
        state.mkdir(parents=True, exist_ok=True)
        info = state.lstat()
        if not stat.S_ISDIR(info.st_mode) or info.st_uid != 0 or info.st_mode & 0o022:
            raise ValueError('invalid boot identity directory')
        value = Path('/proc/sys/kernel/random/boot_id').read_text().strip()
        if not re.fullmatch(r'[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}', value):
            raise ValueError('invalid kernel boot identity')
        atomic_text(state / 'boot-id', value + '\n')
        boot_id(state)
        return
    settings = json.loads(Path(sys.argv[2]).read_text())
    settings['core_gid'] = grp.getgrnam('mihomo-core').gr_gid
    if sys.argv[1] == 'wait-controller':
        wait_controller(settings)
        return
    if sys.argv[1] == 'verify-refresh':
        verify_refresh(settings)
        return
    if sys.argv[1] == 'clear-refresh':
        with source_lock(settings):
            with (Path(settings['state']) / 'authorization.lock').open('a') as lock:
                fcntl.flock(lock, fcntl.LOCK_EX)
                clear_refresh(settings['state'], settings['runtime'], keep_health_pin='--keep-health-pin' in sys.argv[3:],
                              settings=settings)
        return
    if sys.argv[1] != 'stage' or len(sys.argv) != 3:
        raise ValueError('invalid managed staging command')
    real = settings['managed_core']
    config = None if settings.get('source_root') else str(Path(settings['gui_data']) / 'mihomo.yaml')
    # Bound parser time so readiness can still restore a usable snapshot.
    settings['_prepare_deadline'] = time.monotonic() + 11
    log = Path(settings['runtime']) / 'validator.log'
    def validate(directory):
        validate_snapshot(settings, real, directory, log)
    stage(settings, config, validate)


if __name__ == '__main__':
    try:
        main()
    except (OSError, ValueError, KeyError, subprocess.SubprocessError) as error:
        print('mihomo: ' + str(error), file=sys.stderr)
        sys.exit(78)
