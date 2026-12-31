"""Shared enforcement and readiness contracts for the configured network paths."""
import argparse
import hashlib
import json
import math
import os
from pathlib import Path
import re
import stat
import time


def read(path):
    try:
        value = json.loads(Path(path).read_text())
        return value if isinstance(value, dict) else {}
    except (OSError, ValueError):
        return {}


def finite_number(value):
    if type(value) not in (int, float):
        return False
    try:
        return math.isfinite(value)
    except OverflowError:
        return False


def fresh(stamp, now, maximum):
    return finite_number(stamp) and stamp >= 0 and 0 <= now - stamp <= maximum


REFRESH_RESULTS = ('accepted', 'fallback', 'rolled_back', 'refused', 'verifying', 'restored')
REFRESH_REASONS = ('configuration invalid', 'input unreadable', 'validation timeout',
                   'snapshot mismatch', 'blocked by audit', 'audit indeterminate',
                   'operator authorization required', 'recent health failure', 'unknown', 'node', 'tun', 'dns', 'obs', 'controller-unavailable', 'application')
FETCH_REASONS = frozenset(('dns lookup failed', 'certificate rejected', 'tls failed',
    'connection timeout', 'connection refused', 'connection reset', 'network unreachable',
    'http rejected', 'encoding unsupported', 'redirect refused', 'destination refused',
    'response limit', 'yaml invalid', 'configuration unsupported', 'node resolution failed', 'worker failure',
    'selected egress unavailable', 'network protection active', 'waiting for healthy proxy', 'waiting for stable proxy'))
CACHE_RESULTS = ('eligible', 'no-download', 'already-accepted', 'registration-changed', 'policy-mismatch', 'damaged-cache', 'rejected-cache')
AUDIT_CATEGORIES = frozenset((
    'yaml_structure', 'private_server', 'certificate', 'empty_nodes', 'group_reference',
    'hosts_override', 'provider_change', 'rule_provider_change', 'sensitive_route',
    'protected_route', 'route_unknown', 'rule_volume', 'node_volume', 'host_concentration',
    'plaintext_credentials', 'node_identity', 'node_authentication', 'node_transport', 'broad_route', 'audit_error'))


def boot_identity(root=Path('/run')):
    try:
        fd = os.open(Path(root) / 'proxy-mode/boot-id', os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        with os.fdopen(fd) as stream:
            info = os.fstat(stream.fileno())
            owner = 0 if Path(root) == Path('/run') else os.geteuid()
            if not stat.S_ISREG(info.st_mode) or info.st_uid != owner or info.st_mode & 0o022:
                return ''
            value = stream.read(80).strip()
        if re.fullmatch(r'[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}', value):
            return value
    except (OSError, ValueError):
        pass
    return ''


APPLICATION_PROBE_STAGES = ('system-dns', 'rules-https', 'strict-connect', 'strict-https')


def application_probe_binding(root=Path('/run')):
    directory = Path(root) / 'proxy-mode'
    policy = read(directory / 'state.json')
    source = read(directory / 'source.json')
    boot = boot_identity(root)
    snapshot = source.get('snapshot')
    version = policy.get('policy_version')
    if (policy.get('mode') != 'proxy' or type(version) is not int or not boot
            or source.get('boot_id') != boot or not isinstance(snapshot, str)
            or not re.fullmatch(r'[0-9a-f]{64}', snapshot)):
        return None
    return dict(boot_id=boot, snapshot=snapshot, policy_version=version,
                routing_epoch=policy.get('routing_epoch'), routing_policy_digest=policy.get('routing_policy_digest'))


def application_health(root=Path('/run')):
    record = read(Path(root) / 'proxy-application-health/status.json')
    binding = application_probe_binding(root) if record else None
    if binding is None or record.get('binding') != binding:
        return {}
    checks, at = record.get('checks'), record.get('at')
    age = record.get('monotonic_seconds')
    if not isinstance(checks, dict) or not fresh(age, time.clock_gettime(time.CLOCK_BOOTTIME), 86400) \
            or type(at) not in (int, float) or not 0 < at < 4102444800:
        return {}
    checks = {key: checks[key] for key in APPLICATION_PROBE_STAGES
              if checks.get(key) in ('passed', 'failed', 'not-probed')}
    result = dict(checks=checks, at=at)
    if record.get('exit_check') in ('ready', 'ready-ipv4', 'matched', 'different', 'unobserved', 'unavailable',
                                    'ipv4-unavailable', 'ipv6-unavailable', 'unknown-city'):
        result['exit_check'] = record['exit_check']
    if type(record.get('alternatives_ok')) is int and 0 <= record['alternatives_ok'] <= 5:
        result['alternatives_ok'] = record['alternatives_ok']
    if type(record.get('remote_leaf_ok')) is bool:
        result['remote_leaf_ok'] = record['remote_leaf_ok']
    recovered = record.get('recovered_at')
    if fresh(recovered, time.time(), 600) and recovered <= at:
        result['recovered_at'] = recovered
    return result if checks else {}


def observation_reasons(name, record, version, now, maximum):
    reasons = []
    if not fresh(record.get('monotonic_seconds'), now, maximum):
        reasons.append(name + ' observation stale')
    if record.get('policy_version') != version:
        reasons.append(name + ' policy generation differs')
    return reasons


def enforcement_reasons(root, mode, version, heartbeat, verification, boot, now, maximum,
                        verification_maximum):
    reasons = observation_reasons('heartbeat', heartbeat, version, now, maximum)
    if heartbeat.get('mode') != mode:
        reasons.append('heartbeat belongs to a different mode')
    verified_boot = verification.get('boot_id')
    if (type(version) is not int or version < 1 or verification.get('result') not in ('ok', 'degraded')
            or verification.get('version') != version or not boot or not verified_boot):
        reasons.append('rules not verified for this generation')
    if not fresh(verification.get('monotonic_seconds'), now, verification_maximum):
        reasons.append('rules verification stale')
    if boot and verified_boot and verified_boot != boot:
        reasons.append('rules verification belongs to a different boot')
    if (root / 'netsec/failed').exists():
        reasons.append('enforcement alarm active')
    return reasons


def portal_authority(root=Path('/run'), maximum=120, verification_maximum=420):
    """Bind portal access to verified Mode A, even before DNS is usable."""
    root = Path(root)
    now = time.clock_gettime(time.CLOCK_BOOTTIME)
    boot = boot_identity(root)
    directory = root / 'proxy-mode'
    policy = read(directory / 'state.json')
    heartbeat = read(directory / 'heartbeat.json')
    verification = read(root / 'netsec/state.json')
    version = policy.get('policy_version', policy.get('version'))
    if (policy.get('mode') != 'direct' or (root / 'dns-policy/sleeping').exists()
            or enforcement_reasons(root, 'direct', version, heartbeat, verification, boot, now,
                                   maximum, verification_maximum)):
        return None
    try:
        intent = (directory / 'intent').read_text().strip()
    except FileNotFoundError:
        # Like the coordinator's safety_mode, default to direct only on a
        # fresh boot. Once the core has run, only explicit off permits A.
        if (directory / 'core-seen').exists():
            return None
        intent = 'direct'
    except (OSError, ValueError):
        return None
    return (boot, version) if intent == 'direct' else None


def clean_audit(value):
    if not isinstance(value, dict) or value.get('verdict') not in (
            'pass', 'warn', 'deny', 'unknown'):
        return None
    result = {'verdict': value['verdict']}
    for field in ('deny', 'warn', 'unknown'):
        counters = value.get(field)
        if not isinstance(counters, dict):
            return None
        kept = {}
        for key, count in counters.items():
            if key not in AUDIT_CATEGORIES or type(count) is not int or not 0 <= count <= 10000:
                return None
            kept[str(key)] = count
        result[field] = kept
    automatic = clean_auto_approval(value.get('auto_approval'))
    if automatic:
        result['auto_approval'] = automatic
    return result


def clean_auto_approval(value, now=None):
    if not isinstance(value, dict):
        return None
    categories, nodes = value.get('categories'), value.get('nodes')
    if (not isinstance(categories, dict) or not categories or not set(categories) <= {
            'node_identity', 'node_authentication', 'node_transport'} or any(
            type(count) is not int or not 1 <= count <= 10000 for count in categories.values()) or
            type(nodes) is not int or not max(categories.values()) <= nodes <= min(10000, sum(categories.values())) or
            not fresh(value.get('at'), time.time() if now is None else now, 365 * 86400)):
        return None
    return dict(categories=categories, nodes=nodes, at=value['at'])


def source_trust(root, boot):
    value = read(Path(root) / 'proxy-mode/source.json')
    if value.get('boot_id') != boot or value.get('provenance') not in ('controlled-fetch', 'legacy-unverified'):
        return {'provenance': 'unknown', 'upstream_signature': 'not-verified'}
    revision = value.get('revision', '')
    source_id = value.get('source_id', '')
    dropped = value.get('dropped')
    counts = value.get('drop_counts', {})
    if (not isinstance(counts, dict) or set(counts) - {'unresolved', 'loopback', 'unapproved_tls', 'unapproved_transport'}
            or any(type(count) is not int or not 0 <= count <= 10000 for count in counts.values())
            or sum(counts.values()) != dropped):
        counts = {}
    return {'provenance': value['provenance'],
            'source_id': source_id if isinstance(source_id, str) and re.fullmatch('[a-z0-9][a-z0-9-]{0,63}', source_id) else '',
            'revision': revision[:12] if isinstance(revision, str) and re.fullmatch('[0-9a-f]{64}', revision) else '',
            'dropped': dropped if type(dropped) is int and 0 <= dropped <= 10000 else 0,
            'drop_counts': counts,
            'upstream_signature': 'not-verified'}


def copy_selection_issues(record, result):
    issues = record.get('selection_issues')
    codes = ('choice-missing', 'peer-changed', 'group-unconfirmed', 'group-changed',
             'members-changed', 'default-changed', 'selection-unconfirmed', 'cache-unconfirmed')
    if isinstance(issues, dict) and issues and all(role in ('lf-remote', 'MATCH') and code in codes
                                                   for role, code in issues.items()):
        result['selection_issues'] = issues


def source_fetch(root=Path('/run'), boot=None, now=None):
    directory = Path(root) / 'proxy-mode'
    value = read(directory / 'source-fetch.json')
    boot = boot_identity(root) if boot is None else boot
    if (not boot or value.get('boot_id') != boot or
            value.get('result') not in ('fetching', 'retrying', 'downloaded', 'failed', 'deferred', 'discarded') or
            not fresh(value.get('at'), time.time() if now is None else now, 7 * 86400)):
        return None
    result = {key: value[key] for key in ('at', 'result')}
    if value.get('phase') in ('fetch', 'parse', 'render', 'pin-addresses', 'worker'):
        result['phase'] = value['phase']
    if value.get('reason') in FETCH_REASONS:
        result['reason'] = value['reason']
    status = value.get('http_status')
    if type(status) is int and 100 <= status <= 599:
        result['http_status'] = status
    if result['result'] == 'downloaded':
        application = read(directory / 'source-apply-status.json')
        if application.get('boot_id') == boot and application.get('at') == result['at']:
            if application.get('result') in ('pending', 'discarded'):
                result['application'] = application['result']
            elif application.get('result') == 'submitted' and application.get('decision') in ('names-deferred', 'exit-deferred'):
                result['application'] = application['decision']
                if result['application'] == 'exit-deferred':
                    copy_selection_issues(application, result)
    return result


def controlled_schedule(view, root=Path('/run')):
    """A deferred fetch can outlive the queue that was waiting for the network."""
    if view.get('chain'):
        return 'paused-chain'
    directory = Path(root) / 'proxy-mode'
    if not (directory / 'source-refresh-pending').is_file():
        return 'scheduled'
    fetch = view.get('source_fetch') or {}
    if fetch.get('result') == 'deferred' and not (directory / 'source-refresh-ready').exists():
        if view.get('mode') == 'blocked':
            return 'waiting-protection'
        if view.get('mode') == 'proxy':
            if (directory / 'source-refresh-stable.json').is_file():
                return 'waiting-stable'
            if fetch.get('reason') == 'waiting for healthy proxy':
                return 'waiting-health'
    return 'queued'


def clean_refresh(value, now, maximum, full_digests=False):
    if not isinstance(value, dict) or not fresh(value.get('at'), now, maximum):
        return None
    if value.get('policy') not in ('strict', 'auto') or value.get('result') not in REFRESH_RESULTS:
        return None
    if value.get('reason') is not None and value.get('reason') not in REFRESH_REASONS:
        return None
    result = {key: value[key] for key in ('at', 'result', 'policy', 'reason')}
    if result['reason'] == 'operator authorization required':
        copy_selection_issues(value, result)
    for key in ('digest', 'previous_digest'):
        digest = value.get(key, '')
        if not isinstance(digest, str) or not re.fullmatch(r'(?:[0-9a-f]{64})?', digest):
            return None
        result[key] = digest if full_digests else digest[:12]
    result['snapshot_at'] = value.get('snapshot_at') if fresh(
        value.get('snapshot_at'), now, 365 * 86400) else 0
    accepted = value.get('last_accepted_at')
    result['last_accepted_at'] = accepted if fresh(accepted, now, 365 * 86400) else 0
    audit = clean_audit(value.get('audit'))
    if audit is not None:
        result['audit'] = audit
    automatic = clean_auto_approval(value.get('last_auto_approval'), now)
    if automatic:
        result['last_auto_approval'] = automatic
    return result


def profile_refresh(root=Path('/run'), now=None, boot=None, maximum=7 * 86400, history=False,
                    full_digests=False):
    """Public allowlist: never forward arbitrary strings or private paths."""
    now = time.time() if now is None else now
    boot = boot_identity(root) if boot is None else boot
    if not boot:
        return None
    value = read(Path(root) / 'proxy-mode/profile-refresh.json')
    if value.get('boot_id') != boot:
        return None
    result = clean_refresh(value, now, maximum, full_digests)
    if result is None:
        return None
    if history:
        entries = value.get('history')
        cleaned = []
        for entry in entries if isinstance(entries, list) else []:
            if isinstance(entry, dict) and 'policy' not in entry:
                entry = dict(entry, policy=value.get('policy'))
            item = clean_refresh(entry, now, maximum)
            if item is not None:
                cleaned.append(item)
        result['history'] = cleaned[-20:]
    return result


def effective_digest(root=Path('/run')):
    value = read(Path(root) / 'proxy-mode/effective-config.json')
    boot = boot_identity(root)
    digest = value.get('yaml_digest')
    if boot and value.get('boot_id') == boot and isinstance(digest, str) \
            and re.fullmatch(r'[0-9a-f]{64}', digest):
        return digest
    return ''


def profile_config_digest(profiles):
    """Digest the desktop profile with the same controller normalization as stage."""
    path = Path(profiles).parent / 'mihomo.yaml'
    try:
        text = path.read_bytes().decode('utf-8')
    except (OSError, UnicodeError):
        return ''
    normalized, count = re.subn(
        r'^external-controller-unix:.*$',
        'external-controller-unix: /run/mihomo-core/core/mihomo.sock',
        text, flags=re.MULTILINE)
    if count != 1:
        return ''
    return hashlib.sha256(normalized.encode()).hexdigest()


def profile_vs_runtime(profiles, root=Path('/run')):
    profile = profile_config_digest(profiles)
    runtime = effective_digest(root)
    if not profile or not runtime:
        return {'state': 'unknown', 'profile': profile[:12], 'runtime': runtime[:12]}
    return {'state': 'in sync' if profile == runtime else 'differs',
            'profile': profile[:12], 'runtime': runtime[:12]}


def profile_index(profiles):
    try:
        import yaml
    except ImportError:
        return None
    try:
        value = yaml.safe_load(Path(profiles).read_text())
        return value if isinstance(value, dict) else None
    except (OSError, ValueError, yaml.YAMLError):
        return None


def auto_update(profiles, now=None, running=False):
    document = profile_index(profiles)
    if document is None:
        return {'state': 'unknown'}
    current = document.get('current')
    items = document.get('items')
    item = None
    for candidate in items if isinstance(items, list) else []:
        if isinstance(candidate, dict) and candidate.get('uid') == current \
                and candidate.get('type') == 'remote':
            item = candidate
            break
    if item is None:
        return {'state': 'unknown'}
    option = item.get('option') if isinstance(item.get('option'), dict) else {}
    interval = option.get('update_interval')
    allow = option.get('allow_auto_update')
    updated = item.get('updated')
    now = time.time() if now is None else now
    running = bool(running)
    result = {'interval': interval if type(interval) is int and interval > 0 else None,
              'allow_auto_update': allow is not False,
              'updated': updated if fresh(updated, now, 3650 * 86400) and updated > 0 else None,
              'profile_running': running}
    if not result['allow_auto_update']:
        result['state'] = 'timer-off'
        result['reason'] = 'allow_auto_update=false'
        return result
    if result['interval'] is None:
        result['state'] = 'timer-off'
        result['reason'] = 'no interval'
        return result
    if result['updated'] is None:
        result['state'] = 'unknown'
        return result
    result['next_due'] = int(result['updated'] + result['interval'] * 60)
    if now > result['next_due'] + 600:
        result['state'] = 'overdue'
    elif running is False:
        result['state'] = 'profile-closed'
    elif running is None:
        result['state'] = 'unknown'
    else:
        result['state'] = 'ok'
    return result


def subscription_health(profiles, refresh=None, now=None, fetch=None):
    """Read only local update timestamps; subscriptions are never fetched here."""
    now = time.time() if now is None else now
    document = profile_index(profiles)
    last_update = None
    if isinstance(document, dict):
        current = document.get('current')
        for item in document.get('items') if isinstance(document.get('items'), list) else []:
            if isinstance(item, dict) and item.get('uid') == current \
                    and item.get('type') == 'remote':
                stamp = item.get('updated')
                if fresh(stamp, now, 3650 * 86400):
                    last_update = stamp
                break
    accepted = refresh.get('last_accepted_at') if refresh else 0
    reference = max([value for value in (last_update, accepted) if value] or [0]) or None
    deferred = bool(refresh and refresh.get('result') == 'fallback'
                    and refresh.get('reason') == 'operator authorization required')
    failed = bool(refresh and not deferred and refresh['result'] in ('fallback', 'rolled_back', 'refused'))
    failed |= bool(fetch and fetch['result'] == 'failed' and fetch['at'] >= (refresh or {}).get('at', 0))
    return dict(stale=reference is not None and now - reference > 3 * 86400, update_failed=failed,
                last_update=last_update, last_accepted=accepted or None,
                age_days=int((now - reference) // 86400) if reference is not None else None)


def routing_view(root=Path('/run'), policy=None, boot_id=None):
    root = Path(root)
    policy = read(root / 'proxy-mode/state.json') if policy is None else policy
    path = root / 'proxy-mode/routing.json'
    required = 'routing_schema' in policy or path.exists()
    if not required:
        return {}
    result = dict(routing_schema=1, routing_requested='unknown', routing_applied='unknown',
                  routing_epoch=None, routing_policy_digest=None, routing_phase='unknown', routing_consistent=False)
    try:
        info = path.lstat()
        value = read(path)
        if not stat.S_ISREG(info.st_mode) or info.st_uid != 0 or info.st_mode & 0o022 \
                or value.get('schema') != 1 or value.get('boot_id') != (boot_id or boot_identity(root)) \
                or value.get('isolation_backend') != 'microvm' \
                or value.get('routing_requested') not in ('rules', 'proxy-only') \
                or value.get('routing_applied') not in ('rules', 'proxy-only', None) \
                or value.get('routing_phase') not in ('preparing', 'verifying', 'ready', 'failed', 'inactive') \
                or type(value.get('routing_epoch')) is not int or value['routing_epoch'] < 1 \
                or not isinstance(value.get('routing_policy_digest'), str) \
                or not re.fullmatch('[a-f0-9]{64}', value['routing_policy_digest']):
            return result
        managed = (root / 'proxy-mode/routing-active/policy.json').read_bytes()
        if hashlib.sha256(managed).hexdigest() != value['routing_policy_digest']:
            return result
        tunnel = bool(json.loads(managed).get('lf-ip-tunnel'))
    except (OSError, ValueError, AttributeError):
        return result
    keys = ('isolation_backend', 'routing_requested', 'routing_applied', 'routing_epoch',
            'routing_policy_digest', 'routing_phase')
    if 'egress_epoch' in value:
        if (type(value['egress_epoch']) is not int or value['egress_epoch'] < 0
                or value.get('egress_requested') is not None and not re.fullmatch('[a-f0-9]{64}', str(value['egress_requested']))):
            return result
        keys += ('egress_requested', 'egress_epoch')
    if value.get('chain'):
        chain = value['chain']
        origins = chain.get('origins', {}) if isinstance(chain, dict) else None
        def valid_choices(key, multiple):
            choices = chain.get(key, {})
            return isinstance(choices, dict) and all(
                role in ('entry', 'exit', 'identity', 'identity_entry') and chain.get(role)
                and (not multiple or isinstance(ids, list) and ids)
                and all(isinstance(item, str) and re.fullmatch('[0-9a-f]{64}', item)
                        for item in (ids if multiple else [ids]))
                for role, ids in choices.items())
        if (not isinstance(origins, dict) or set(origins) - {'entry', 'exit', 'identity', 'identity_entry'}
                or not valid_choices('backups', True) or not valid_choices('anchors', False)
                or any(not isinstance(item, dict) or set(item) != {'source_id', 'revision', 'accepted'}
                       or not re.fullmatch('[a-z0-9][a-z0-9-]{0,63}', str(item['source_id']))
                       or not all(re.fullmatch('[0-9a-f]{64}', str(item[key])) for key in ('revision', 'accepted'))
                       for item in origins.values())
                or 'identity_entry' in chain and not chain.get('identity')
                or set(chain) - {'origins', 'backups', 'anchors', 'identity_entry'} != {'entry', 'exit', 'identity', 'accepted', 'source',
                                                        'entry_digest', 'exit_digest', 'boundary'}
                or not re.fullmatch('[a-z0-9][a-z0-9-]{0,63}', str(chain.get('source')))
                or any(not re.fullmatch('[0-9a-f]{64}', str(v)) for k, v in chain.items()
                       if k not in ('source', 'origins', 'backups', 'anchors') and not (k == 'identity' and v is None))):
            return result
        keys += ('chain',)
        result['routing_transport'] = 'chain-tcp'
    result.update({key: value[key] for key in keys})
    if tunnel:
        result['routing_transport'] = 'wireguard'
    result['routing_consistent'] = all(policy.get(key) == value[key] for key in keys)
    return result


UDP_PROBE_RESULTS = ('verified', 'no-reply', 'error')
UDP_PROBE_SETTINGS = Path('/etc/proxy-udp-health.json')
READINESS_PATHS = ('full', 'core', 'transparent', 'relay', 'dns', 'strict', 'loopback')


def udp_probe_binding(root, boot, version, routing, source):
    if (routing.get('chain') or not boot or not routing.get('routing_consistent') or routing.get('routing_applied') != 'proxy-only'
            or routing.get('routing_phase') != 'ready' or not routing.get('egress_requested')
            or source.get('boot_id') != boot or not source.get('snapshot')):
        return None
    try:
        epoch = (root / 'proxy-mode/authorization-epoch').read_text().strip()
    except FileNotFoundError:
        epoch = '0'
    except OSError:
        return None
    try:
        settings = hashlib.sha256(UDP_PROBE_SETTINGS.read_bytes()).hexdigest()
    except OSError:
        return None
    return dict(boot=boot, version=version, epoch=epoch, snapshot=source['snapshot'], settings=settings, **{
        key: routing[key] for key in ('routing_epoch', 'routing_policy_digest', 'egress_epoch', 'egress_requested')
    })


def recent_leaf_activity(directory, health):
    """Advisory history, never a readiness or authorization input."""
    try:
        history = json.loads((directory / 'health-observations.json').read_text())
    except (OSError, ValueError):
        return {}
    if not isinstance(history, list):
        return {}
    result = {}
    binding = ('boot_id', 'digest', 'routing_epoch', 'routing_policy_digest')
    counts = ('dns_survey_ok', 'dns_survey_tested', 'dns_survey_total')
    for item in reversed(history[-20:]):
        if (not isinstance(item, dict) or not fresh(item.get('at'), time.time(), 600)
                or not all(health.get(key) and health[key] == item.get(key) for key in binding)):
            continue
        if item.get('remote_leaf_rotated') is True:
            result.setdefault('remote_recovered_at', int(item['at']))
        if item.get('dns_leaf_rotated') is True:
            result.setdefault('dns_switched_at', int(item['at']))
        if all(type(item.get(key)) is int for key in counts):
            for key in counts:
                result.setdefault(key, item[key])
    return result


def current_entry(stamp):
    group = Path('/sys/fs/cgroup/untrusted.slice/mihomo-entry.service')
    try:
        pid, = (group / 'cgroup.procs').read_text().split()
        return pid.isdecimal() and stamp == f'{group.stat().st_ino}/{pid}'
    except (ValueError, OSError):
        return False


def readiness(root=Path("/run"), target="proxy", maximum=120, now=None,
              verification_maximum=420, boot_id=None, routing_target=None, routing_epoch=None,
              path="full"):
    root = Path(root)
    now = time.clock_gettime(time.CLOCK_BOOTTIME) if now is None else now
    if boot_id is None:
        boot_id = boot_identity(root)
    policy = read(root / "proxy-mode/state.json")
    heartbeat = read(root / "proxy-mode/heartbeat.json")
    dns = read(root / "dns-upstream/state.json")
    permissions = read(root / "dns-policy/state.json")
    relay = read(root / "gost-relay/state.json")
    verification = read(root / "netsec/state.json")
    if target == "auto":
        try:
            target = (root / "proxy-mode/intent").read_text().strip()
        except OSError:
            target = "direct" if policy.get("mode") == "direct" else "proxy"
        if target not in {"proxy", "direct"}:
            target = "proxy"
    mode = policy.get("mode", "unknown")
    version = policy.get("policy_version", policy.get("version", -1))
    base = enforcement_reasons(root, mode, version, heartbeat, verification, boot_id, now,
                               maximum, verification_maximum)
    core = list(base)
    routing = routing_view(root, policy, boot_id)
    if routing and target == 'proxy':
        if not routing['routing_consistent']:
            core.append('routing authority differs from applied policy')
        if routing['routing_phase'] != 'ready' or routing['routing_applied'] != routing['routing_requested']:
            core.append('routing transaction pending or failed')
        if routing_target is not None and routing['routing_applied'] != routing_target:
            core.append('another routing target is active')
        if routing_epoch is not None and routing['routing_epoch'] != routing_epoch:
            core.append('another routing epoch is active')
    if mode != target:
        core.append("policy is not " + target)
    directory = root / 'proxy-mode'
    authorization = read(directory / 'authorization.json')
    source = read(directory / 'source.json')
    lease_required = target == 'proxy' and policy.get('authorization_lease_seconds') is not None
    snapshot_required = policy.get('source_snapshot_required') is True or (directory / 'source.json').exists()
    until = authorization.get('until', 0)
    lease_active = (bool(boot_id) and finite_number(until) and until > now
                    and authorization.get('boot_id') == boot_id
                    and authorization.get('policy_version') == version
                    and not (root / 'dns-policy/sleeping').exists()
                    and (not snapshot_required
                         or (bool(source.get('snapshot')) and source.get('boot_id') == boot_id
                             and source['snapshot'] == authorization.get('digest'))))
    if lease_active and 'authorization_epoch' in authorization:
        try:
            epoch = (directory / 'authorization-epoch').read_text().strip()
        except FileNotFoundError:
            epoch = '0'
        except OSError:
            epoch = None
        lease_active = authorization['authorization_epoch'] == epoch
    if routing and target == 'proxy':
        lease_active = lease_active and routing['routing_consistent'] and all(authorization.get(key) == routing[key]
            for key in ('isolation_backend', 'routing_epoch', 'routing_policy_digest'))
        if routing.get('chain'):
            lease_active = (lease_active and authorization.get('chain') == routing['chain']
                            and current_entry(authorization.get('entry_stamp')))
        if routing.get('routing_requested') == 'proxy-only' and 'egress_epoch' in routing:
            lease_active = lease_active and all(authorization.get(key) == routing[key]
                for key in ('egress_requested', 'egress_epoch'))
    if lease_required and not lease_active:
        core.append('B kernel authorization expired or pending')

    checks = verification.get('paths', {})
    if not isinstance(checks, dict):
        checks = {}
    verified_at = verification.get('monotonic_seconds')
    if not fresh(verified_at, now, verification_maximum):
        verified_at = now
    transparent = []
    if checks.get('transparent') == 'disabled':
        transparent.append('transparent path is disabled')
    relay_reasons = observation_reasons("relay", relay, version, now, maximum)
    if relay.get("mode") != target:
        relay_reasons.append("relay is not " + target)
    # The relay supervisor checks listener ownership each round. It can prove
    # recovery between firewall verifier runs, using the current generation.
    relay_listening = relay.get('listeners_ok')
    relay_recovered = relay_listening is True and not relay_reasons and relay['monotonic_seconds'] > verified_at
    if relay_listening is False or checks.get('relay') == 'unavailable' and not relay_recovered:
        relay_reasons.append('relay listener unavailable')

    dns_reasons = observation_reasons("DNS", dns, version, now, maximum)
    dns_reasons.extend(observation_reasons("DNS leases", permissions, version, now, maximum))
    if (root / 'netsec/dns-failed').exists():
        dns_reasons.append('DNS service alarm active')
    if permissions.get("status") != "applied":
        dns_reasons.append("DNS lease authorization is suspended or pending")
    if target == "proxy" and dns.get("mode") != "proxy":
        dns_reasons.append("DNS is not proxy")
    if target == "direct" and dns.get("mode") not in {
        "dot", "dot-priming", "bootstrap-plaintext", "portal-plaintext", "degraded-plaintext"
    }:
        dns_reasons.append("direct DNS unavailable")
    window_until = dns.get("window_until", 0)
    if not finite_number(window_until):
        window_until = 0
    if target == "direct" and str(dns.get("mode", "")).endswith("plaintext") \
            and window_until <= now and not dns.get("plaintext_override", False):
        dns_reasons.append("plaintext window expired")
    # Host DNS independently reconciles the forwarder, upstream and DNS leases.
    if checks.get('dns') == 'unavailable' and not (
            not dns_reasons and dns['monotonic_seconds'] > verified_at):
        dns_reasons.append('host DNS listener unavailable')
    if checks.get('dns_client') == 'unavailable':
        dns_reasons.append('client DNS probe failed')
    elif target == 'proxy' and checks.get('dns_client') == 'pending':
        dns_reasons.append('client DNS probe pending')

    strict = []
    if target != 'proxy':
        strict.append('strict inlet requires proxy mode')
    elif checks.get('strict') == 'disabled':
        strict.append('strict inlet is disabled')
    elif checks.get('strict') == 'unavailable':
        strict.append('strict inlet listener unavailable')
    # The recovery URL is checked by its caller. Loopback uses the verified
    # current enforcement mode even while a remote authorization is pending.
    loopback = list(base)
    if mode not in ('direct', 'proxy', 'blocked'):
        loopback.append('policy does not protect local recovery')
    scoped = dict(full=core + relay_reasons + dns_reasons, core=core,
                  transparent=core + transparent, relay=core + relay_reasons,
                  dns=core + dns_reasons, strict=core + strict, loopback=loopback)
    reasons = scoped[path]
    observations = {}
    for name, value in [('heartbeat', heartbeat), ('dns', dns), ('relay', relay),
                        ('dns_leases', permissions), ('verification', verification)]:
        stamp = value.get('monotonic_seconds')
        observations[name] = {
            'fresh': fresh(stamp, now, verification_maximum if name == 'verification' else maximum),
            'age_seconds': round(now - stamp, 1) if fresh(stamp, now, 86400) else None,
            'generation_matches': value.get('version' if name == 'verification' else 'policy_version', -2) == version,
        }
    preflight = read(root / 'proxy-mode/preflight.json')
    if preflight.get('boot_id') != boot_id or not fresh(preflight.get('monotonic_seconds'), now, 86400):
        preflight = {}
    health = read(directory / 'health.json')
    health_current = health.get('boot_id') == boot_id and fresh(health.get('monotonic_seconds'), now, maximum)
    if source.get('boot_id') == boot_id and source.get('provenance') == 'controlled-fetch':
        health_current = health_current and health.get('digest') == source.get('snapshot')
    if routing:
        health_current = health_current and routing['routing_consistent'] and all(health.get(key) == routing[key]
            for key in ('isolation_backend', 'routing_epoch', 'routing_policy_digest'))
        if routing.get('routing_requested') == 'proxy-only' and 'egress_epoch' in routing:
            health_current = health_current and all(health.get(key) == routing[key]
                for key in ('egress_requested', 'egress_epoch'))
    if routing.get('chain'):
        health_current = health_current and health.get('chain') == routing['chain'] and (
            health.get('entry_stamp') == authorization.get('entry_stamp'))
    if health_current and routing.get('routing_requested') == 'rules':
        health.update(recent_leaf_activity(directory, health))
    cache = read(directory / 'source-recovery-cache.json')
    cache_result = cache.get('result')
    if (not boot_id or cache.get('boot_id') != boot_id or not routing
            or not all(cache.get(key) == routing[key] for key in ('routing_epoch', 'routing_policy_digest'))
            or cache_result not in CACHE_RESULTS):
        cache_result = None
    restored = read(directory / 'profile-refresh.json')
    data_streak = health.get('startup_data_failure_streak')
    startup_recovery_needed = (target == 'proxy' and policy.get('mode') == 'blocked' and health_current
        and routing.get('routing_phase') == 'verifying' and not (root / 'netsec/failed').exists()
        and health.get('policy_version') == version and fresh(health.get('monotonic_seconds'), now, 35)
        and health.get('ok') is False and type(data_streak) is int and data_streak >= 2
        and source.get('boot_id') == restored.get('boot_id') == boot_id and restored.get('result') == 'restored'
        and restored.get('policy') == 'auto' and bool(health.get('digest'))
        and health['digest'] == restored.get('digest') == source.get('snapshot'))
    core_mode = health.get('core_mode') if health_current and health.get('core_mode') in ('rule', 'global', 'direct') else 'unknown'
    identity = (health.get('exit_identities') or {}).get('mixed') if health_current else None
    identity = identity[:12] if isinstance(identity, str) and re.fullmatch('[a-f0-9]{64}', identity) else None
    udp_declared = health.get('node_udp_supported') if health_current else None
    if type(udp_declared) is not bool:
        udp_declared = None
    udp = 'unsupported' if udp_declared is False else 'not-probed'
    if not core and target == 'proxy' and routing.get('routing_applied') == 'proxy-only':
        report = read(directory / 'udp-health.json')
        binding = udp_probe_binding(root, boot_id, version, routing, source)
        if (binding is not None and report.get('binding') == binding
                and report.get('result') in UDP_PROBE_RESULTS
                and fresh(report.get('monotonic_seconds'), now, 150)):
            udp = report['result']
    tunnel_health = health.get('ip_tunnel') if health_current and routing.get('routing_transport') == 'wireguard' else None
    dns_probe = dns.get('dnssec_probe')
    dns_probe = dns_probe if isinstance(dns_probe, dict) else {}
    dns_local, dns_transport = dns_probe.get('local'), dns_probe.get('transport')
    if routing.get('chain'):
        proof = read(root / 'mihomo-identity-health/status.json')
        identity_until = proof.get('until')
        routing['identity_ready'] = bool(lease_active and not scoped['strict'] and finite_number(identity_until)
            and 0 < identity_until - now <= 22 and all(proof.get(key) is not None and proof[key] == authorization.get(key)
                for key in ('boot_id', 'digest', 'authorization_epoch', 'core_stamp', 'entry_stamp', 'routing_epoch')))
        routing['identity_until'] = identity_until if routing['identity_ready'] else None
        watch = read(directory / 'chain-watch.json')
        if (watch.get('routing_epoch') == routing['routing_epoch']
                and watch.get('role') in (None, 'entry', 'exit', 'identity', 'identity_entry')
                and watch.get('result') in ('ready', 'ready-ipv4', 'unobserved', 'unavailable', 'responsive',
                                            'no-candidate', 'unknown-city', 'different', 'matched')):
            routing['chain_recovery'] = dict(result=watch['result'], role=watch.get('role'))
            for key in ('at', 'next_retry'):
                if type(watch.get(key)) is int and 0 < watch[key] < 4102444800:
                    routing['chain_recovery'][key] = watch[key]
        checks = read(directory / 'chain-checks.json')
        roles = ('entry', 'exit', 'identity', 'identity_entry')
        issues = ('ok', 'ok-ipv4', 'ipv4', 'ipv6', 'ipv4-timeout', 'ipv6-timeout', 'dns', 'unreachable',
                  'incomplete', 'upstream', 'entry-service', 'core-service')
        if (checks.get('routing_epoch') == routing['routing_epoch'] and type(checks.get('at')) is int
                and checks.get('phase') in ('baseline', 'live', 'local') and isinstance(checks.get('checks'), dict)):
            routing['chain_checks'] = dict(at=checks['at'], phase=checks['phase'], checks={
                k: v for k, v in checks['checks'].items() if k in roles and v in issues})
            city_issues = ('missing-v4', 'missing-v6', 'missing-both', 'country-mismatch', 'family-mismatch', 'different')
            if isinstance(checks.get('city_issues'), dict):
                routing['chain_checks']['city_issues'] = {k: v for k, v in checks['city_issues'].items()
                                                         if k in roles and v in city_issues}
        fault = read(directory / 'chain-fault.json')
        if (type(fault.get('at')) is int and fault.get('role') in roles and fault.get('issue') in issues
                and re.fullmatch('[a-f0-9]{64}', str(fault.get('node')))):
            routing['chain_fault'] = {key: fault[key] for key in ('at', 'role', 'issue', 'node')}
    return {**routing, "ready": not reasons, "target": target, "policy_version": version,
            'path': path, 'paths': {name: {'ready': not errors, 'reasons': errors} for name, errors in scoped.items()},
            'core_mode': core_mode, 'sampled_egress_identity': identity,
            **({'ip_tunnel_health': tunnel_health} if isinstance(tunnel_health, dict) else {}),
            'capabilities': {'dns': ('validated-via-proxy' if routing.get('routing_applied') == 'proxy-only'
                and health_current and health.get('real_dns_ok') is True else 'pending' if routing.get('routing_requested') == 'proxy-only'
                else 'policy-selected'), 'udp': 'blocked' if routing.get('chain') else udp,
                'udp_declared': udp_declared,
                'icmp': ('verified-dual-stack' if not core and health_current and health.get('ip_tunnel_ok') is True
                         else 'pending') if routing.get('routing_transport') == 'wireguard'
                    else 'blocked' if routing.get('routing_requested') == 'proxy-only' else 'not-probed',
                'egress': 'chain-tcp' if routing.get('chain') else 'fixed-leaf' if routing.get('routing_requested') == 'proxy-only'
                    and routing.get('egress_requested') else 'policy-selected',
                'remote_nat': 'not-measured', 'ipv6_target': 'node-dependent'},
            "mode": mode, "reasons": reasons,
            # A failed verdict is reported, not treated as an outage: Mode A keeps
            # a bounded plaintext window while the encrypted path is retried.
            "dns_mode": dns.get("mode", "unknown"),
            "authorization_lease": {'required': lease_required, 'active': lease_active,
                                    'remaining': max(0, round(until - now)) if lease_active else 0},
            "dns_verdict": dns.get("dnssec_status", "unknown"),
            "budget_remaining": dns.get("budget_remaining"),
            "window_until": window_until,
            "reason": policy.get("reason", "unknown"),
            "observations": observations,
            "verification": verification.get('result', 'unknown'),
            "alarm": (root / 'netsec/failed').exists(),
            "relay_mode": relay.get('mode', 'unknown'),
            "dns_lease_status": permissions.get('status', 'unknown'),
            "dns_encryption": dns.get('encryption_policy', 'unknown'),
            "dns_validation": ('local-dnssec' if dns.get('local_dnssec') is True else
                               'mode-a-local' if policy.get('mode') == 'direct' else 'encrypted-core'),
            "dns_local": dns_local.get('status', 'unknown') if isinstance(dns_local, dict) else 'unknown',
            "dns_transport": dns_transport.get('status', 'unknown') if isinstance(dns_transport, dict) else 'unknown',
            "budget_total": dns.get('budget_total'),
            "plaintext_override": dns.get('plaintext_override', False),
            "window_remaining": max(0, round(window_until - now)),
            "last_preflight": preflight,
            "last_proxy_health": health if health_current or not routing else {},
            "startup_recovery_needed": startup_recovery_needed,
            "source_recovery_cache": cache_result,
            "profile_refresh": profile_refresh(root, boot=boot_id),
            "source_fetch": source_fetch(root, boot=boot_id),
            "source_trust": source_trust(root, boot_id),
            "phase": "ready" if not reasons else
                     "unenforced" if policy.get("mode") == "unenforced" else
                     "protected" if policy.get("mode") == "blocked" else "pending",
            "next_action": "none" if not reasons else "proxy-control preflight" if target == "proxy"
                           else "inspect DNS and verification state"}


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("target", choices=["proxy", "direct", "auto"])
    parser.add_argument("--max-age", type=int, default=120)
    parser.add_argument("--verification-max-age", type=int, default=420)
    parser.add_argument('--routing', choices=['rules', 'proxy-only'])
    parser.add_argument('--routing-epoch', type=int)
    parser.add_argument('--path', choices=READINESS_PATHS, default='full')
    args = parser.parse_args()
    result = readiness(target=args.target, maximum=args.max_age,
                       verification_maximum=args.verification_max_age,
                       routing_target=args.routing, routing_epoch=args.routing_epoch, path=args.path)
    print(json.dumps(result, separators=(",", ":")))
    raise SystemExit(0 if result["ready"] else 1)
