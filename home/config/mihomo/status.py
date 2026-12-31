"""Human-readable view of the shared, read-only network readiness contract."""
import argparse
import importlib.util
import json
import os
import shutil
import sys
import time
import unicodedata

MODES = {'direct': 'A · Direct', 'proxy': 'B · Proxy', 'blocked': 'C · Protected', 'unenforced': 'Unenforced'}
DNS = {'dot': 'Unbound · authenticated DoT', 'proxy': 'Mihomo · managed DNS', 'dot-priming': 'DoT · trust anchor initialization',
       'proxy-priming': 'Mihomo · awaiting DNS confirmation', 'degraded-proxy': 'Mihomo · DNS probes failed',
       'bootstrap-plaintext': 'Plaintext recovery · bootstrap', 'portal-plaintext': 'Plaintext recovery · portal',
       'degraded-plaintext': 'Plaintext recovery · encrypted DNS degraded', 'degraded-dot-only': 'Unbound · encrypted DNS degraded',
       'resolver-error': 'Resolver identity check failed', 'split-error': 'Split DNS configuration error'}
REASONS = {'controller-unavailable': 'Core controller unavailable', 'node': 'Managed proxy path failed the HTTP probe', 'dns': 'Managed DNS check failed',
           'application': 'System DNS probe failed for an application user', 'tun': 'Transparent path check failed',
           'no-tun': 'TUN device or routes unavailable', 'core-gone': 'No running core matches the current configuration',
           'config': 'Core configuration or listener identity mismatch',
           'route': 'Probe did not use the authorized proxy path', 'obs': 'Connection observation unavailable', 'direct-mode': 'Core is in Direct mode',
           'observer-unavailable': 'Local network observation temporarily unavailable', 'authorization-expired': 'Kernel proxy authorization expired or invalidated',
           'request': 'Waiting for proxy startup', 'reload': 'Reloading policy', 'stopping': 'Stopping services',
           'unauthorized-core': 'Core configuration is not authorized', 'policy-mismatch': 'Kernel policy differs from configuration',
           'policy-repair': 'Repairing policy', 'policy-repair-failed': 'Policy repair failed',
           'policy-repair-backoff': 'Waiting to retry policy repair', 'interrupted': 'Probe cancelled by supervisor'}
HEALTH_STAGES = {'mixed-request': 'Mixed HTTP request failed',
                 'selection-changed': 'Strict selection changed, verifying again',
                 'leaf-unavailable': 'Managed proxy path unavailable',
                 'target-unavailable': 'HTTP targets unavailable after successful proxy sessions',
                 'remote-outage': 'Remote proxy path unavailable',
                 'listener-observation': 'Listener observation unavailable',
                 'validator-dns': 'Managed validator did not resolve the probe name',
                 'controller': 'Controller connection unavailable',
                 'node-auth': 'Sampled leaves rejected authentication',
                 'session-unavailable': 'Sampled proxy sessions unavailable'}
CACHE_RESULTS = {'eligible': 'Compatible download available', 'no-download': 'No cached download',
                 'already-accepted': 'Download is already the accepted snapshot',
                 'registration-changed': 'Source registration or selection changed',
                 'policy-mismatch': 'Download does not match the routing policy',
                 'damaged-cache': 'Cached download is missing or damaged',
                 'rejected-cache': 'Cached download was rejected by validation or health'}
SESSION_RESULTS = {'ok': 'Session established', 'node-auth': 'Authentication rejected',
                   'session-unavailable': 'DoH endpoints unreachable', 'unmeasured': 'Session not sampled'}
PHASES = {'prepare-policy': 'Certificate or subscription policy rejected', 'prepare-profile': 'Desktop profile missing or invalid',
          'prepare-source-access': 'Controlled source state unavailable',
          'prepare-source-registration': 'Controlled source registration required',
          'prepare-assets': 'Required assets missing', 'prepare-core': 'Core configuration validation failed', 'prepared': 'Configuration checks passed'}
APPROVAL_CATEGORIES = frozenset(('node_identity', 'node_authentication', 'node_transport', 'sensitive_route'))


def exit_evidence(sample):
    parts = []
    if type(sample.get('alternatives_ok')) is int:
        parts.append(f"{sample['alternatives_ok']} alternatives passed independent HTTPS")
    result = {'ready': 'Exit country or territory verified over IPv4 and IPv6',
              'ready-ipv4': 'Exit verified over IPv4 only, no IPv6 session',
              'unobserved': 'No fresh reference, keeping selection',
              'different': 'Exit country or territory differs, keeping selection',
              'ipv4-unavailable': 'IPv4 exit unverified, keeping selection',
              'ipv6-unavailable': 'IPv6 exit unverified, keeping selection',
              'unknown-city': 'Missing or inconsistent exit city, keeping selection',
              'unavailable': 'Exit check incomplete, keeping selection',
              'matched': 'Exit country or territory matched'}.get(sample.get('exit_check'))
    if result:
        parts.append(result)
    return ' · '.join(parts)


def clean(value):
    return ''.join(c if not unicodedata.category(c).startswith('C') else ' ' for c in str(value))[:1000]


def width(value):
    return sum(0 if unicodedata.combining(c) else 2 if unicodedata.east_asian_width(c) in 'WF' else 1 for c in value)


def wrap(value, maximum):
    lines, line = [], ''
    for word in clean(value).split():
        candidate = (line + ' ' + word) if line else word
        if width(candidate) <= maximum:
            line = candidate
            continue
        if line:
            lines.append(line)
        line = ''
        for char in word:
            if width(line + char) > maximum:
                lines.append(line)
                line = ''
            line += char
    return lines + [line]


def age(observation):
    seconds = observation.get('age_seconds')
    return 'Age unknown' if seconds is None else f'{seconds:g}s ago'


def stamp(at):
    if not at:
        return 'unknown'
    moment, today = time.localtime(at), time.localtime()
    if (moment.tm_year, moment.tm_yday) == (today.tm_year, today.tm_yday):
        return time.strftime('%H:%M', moment)
    return time.strftime('%m-%d %H:%M', moment)


def auto_update_text(value):
    state = value.get('state')
    if state == 'controlled':
        return {
            'paused-chain': 'Paused while chaining is enabled. Switch to a single hop to resume.',
            'waiting-protection': 'Queued until network protection clears',
            'waiting-stable': 'Queued until the proxy is stable',
            'waiting-health': 'Queued until the proxy passes its health checks',
            'queued': 'Queued',
        }.get(value.get('schedule'), 'Managed at startup and every 30 minutes')
    if state == 'ok':
        return (f"every {value['interval']}m · last fetch {stamp(value['updated'])}"
                f" · next ~{stamp(value['next_due'])}")
    if state == 'timer-off':
        return 'disabled · ' + value.get('reason', 'no schedule')
    if state == 'profile-closed':
        return (f"profile not active · last fetch {stamp(value['updated'])}"
                f" · next ~{stamp(value['next_due'])}")
    if state == 'overdue':
        return (f"overdue · last fetch {stamp(value['updated'])}"
                f" · expected {stamp(value['next_due'])}")
    return 'unknown'


def update_result_text(value):
    if not value:
        return 'unknown'
    reason = {'node': 'node health failed', 'tun': 'tun health failed',
              'dns': 'dns health failed', 'obs': 'probe observation failed'}.get(value['reason'], value['reason'])
    label = {'accepted': 'health accepted', 'verifying': 'waiting for health', 'restored': 'restored accepted snapshot', 'fallback': 'fallback',
             'rolled_back': 'rolled back', 'refused': 'refused'}[value['result']]
    if value['result'] in ('accepted', 'verifying', 'restored'):
        return f"{label} · {stamp(value['at'])}"
    return f"{label} · {reason} · {stamp(value['at'])}"


def runtime_text(value):
    state = value.get('state')
    return {'display-only': 'desktop profile is display-only · controlled source is authoritative',
            'in sync': 'in sync',
            'differs': 'differs · desktop profile and authorized snapshot contain different YAML'}.get(
                state, 'unknown')


def refresh_text(value):
    policy, result = value['policy'], value['result']
    if policy == 'strict' and result == 'refused' and value['reason'] == 'operator authorization required':
        return 'strict · refused · run mihomo-on'
    reason = REASONS.get(value['reason'], value['reason'])
    if result == 'accepted':
        return f"{policy} · accepted {stamp(value['at'])} · snapshot from {stamp(value['snapshot_at'])}"
    if result == 'restored':
        return f"{policy} · restored accepted snapshot from {stamp(value['snapshot_at'])}"
    if result == 'verifying':
        return f"{policy} · verifying · snapshot from {stamp(value['snapshot_at'])}"
    label = {'fallback': 'fallback', 'rolled_back': 'rolled back', 'refused': 'refused'}[result]
    return f"{policy} · {label} · {reason} · running snapshot from {stamp(value['snapshot_at'])}"


def selection_text(record):
    reasons = {'choice-missing': 'selected member absent',
               'peer-changed': 'logical peer changed',
               'group-unconfirmed': 'group not verified',
               'group-changed': 'group changed',
               'members-changed': 'cached membership changed',
               'default-changed': 'default changed',
               'selection-unconfirmed': 'selection not verified',
               'cache-unconfirmed': 'unable to confirm saved choices'}
    return ' · '.join(f'{role} {reasons[code]}' for role, code in record['selection_issues'].items())


def audit_rows(findings, controlled):
    # These categories enter warn only when an exact semantic approval moves
    # them out of deny. Other warnings still need their original visibility.
    warnings = dict(findings.get('warn') or {})
    automatic = findings.get('auto_approval')
    approved = sum(warnings.pop(key, 0) for key in APPROVAL_CATEGORIES) if controlled else 0
    counts = []
    for values, label in ((findings.get('deny') or {}, 'denied'), (warnings, 'warnings'),
                          (findings.get('unknown') or {}, 'unresolved')):
        count = sum(values.values())
        if count:
            if label == 'warnings' and count == 1:
                label = 'warning'
            counts.append(f'{count} {label}')
    if counts:
        result = ' · '.join(counts)
    elif approved and findings.get('verdict') in ('pass', 'warn'):
        result = 'Auto-approved' if automatic else 'Approved'
    else:
        result = {'pass': 'Passed', 'warn': 'Warnings recorded', 'deny': 'Denied',
                  'unknown': 'Unresolved'}.get(findings.get('verdict'), 'Unknown')
    yield 'Content audit', result
    if approved and not automatic:
        yield 'Approved changes', f'{approved} · explicit approval for this update'
    for field, label in (('deny', 'Audit denied'), ('warn', 'Audit warnings'), ('unknown', 'Audit unresolved')):
        values = findings.get(field) or {}
        if values:
            yield label, ', '.join(f'{key}={count}' for key, count in sorted(values.items()))


def rows(state):
    ready, mode = state.get('ready', False), state.get('mode', 'unknown')
    degraded = ready and mode == 'proxy' and state.get('reason') == 'rules-degraded'
    yield 'Network status', ('Rules active · remote path degraded' if degraded else 'Ready' if ready else
                             'Protected · waiting for recovery' if mode == 'blocked' else 'Not ready')
    yield 'Mode', MODES.get(mode, 'Unknown') + '; requested ' + MODES.get(state.get('target'), 'Unknown')
    auto = state.get('auto_update') or {}
    if auto:
        yield 'Auto update', auto_update_text(auto)
    trust = state.get('source_trust', {})
    yield 'Source provenance', trust.get('provenance', 'unknown')
    if trust.get('source_id'):
        yield 'Active source', trust['source_id']
    if trust.get('dropped'):
        counts = trust.get('drop_counts', {})
        detail = ', '.join(f'{count} {reason}' for key, reason in (
            ('unresolved', 'unresolved'), ('loopback', 'loopback'), ('unapproved_tls', 'unapproved TLS'),
            ('unapproved_transport', 'unapproved transport')) if (count := counts.get(key)))
        yield 'Dropped leaves', f"{trust['dropped']} · {detail or 'unresolved, loopback or unapproved TLS'}"
    yield 'Publisher signature', 'Not checked · verification is not implemented'
    fetch = state.get('source_fetch') or {}
    if fetch and fetch['result'] != 'deferred':
        label = {'fetching': 'fetching', 'retrying': 'retrying', 'downloaded': 'downloaded · import and health are separate',
                 'failed': 'failed', 'discarded': 'request changed'}[fetch['result']]
        if fetch.get('application') == 'pending':
            label = 'downloaded · waiting to apply'
        elif fetch.get('application') == 'names-deferred':
            label = 'checked · node name changes deferred'
        elif fetch.get('application') == 'exit-deferred':
            label = 'downloaded · keeping the current profile'
            if fetch.get('selection_issues'):
                label += ' · ' + selection_text(fetch)
        elif fetch.get('application') == 'discarded':
            label = 'downloaded · application discarded'
        detail = fetch.get('reason') or fetch.get('phase') or ''
        if fetch.get('http_status'):
            detail += f" · HTTP {fetch['http_status']}"
        yield 'Last download' if auto.get('schedule') == 'paused-chain' else 'Subscription download', (
            label + (' · ' + detail if detail else '') + ' · ' + stamp(fetch['at']))
    if state.get('profile_refresh'):
        findings = state['profile_refresh'].get('audit')
        if findings:
            yield from audit_rows(findings, trust.get('provenance') == 'controlled-fetch')
        yield 'Profile refresh', refresh_text(state['profile_refresh'])
        yield 'Update result', update_result_text(state['profile_refresh'])
        if state['profile_refresh'].get('selection_issues'):
            yield 'Exit selection', selection_text(state['profile_refresh'])
        automatic = state['profile_refresh'].get('last_auto_approval')
        if automatic:
            categories = ', '.join(f'{key}={count}' for key, count in sorted(automatic['categories'].items()))
            yield 'Last auto approval', f"{automatic['nodes']} nodes · {categories} · {stamp(automatic['at'])}"
    runtime = state.get('profile_vs_runtime') or {}
    if runtime:
        yield 'Profile vs runtime', runtime_text(runtime)
    subscription = state.get('subscription_health', {})
    if subscription.get('update_failed'):
        yield 'Subscription update', ('latest update failed · previous acceptance retained'
            if subscription.get('last_accepted') else 'latest update failed · no accepted update observed')
    if subscription.get('stale'):
        age_days = subscription.get('age_days')
        yield 'Subscription health', ('stale · last successful activity ' + str(age_days) + 'd ago'
                                      if age_days is not None else 'stale · no accepted update observed')
    if state.get('isolation_backend') == 'microvm':
        yield 'Isolation backend', 'MicroVM'
    if mode in ('proxy', 'blocked') and state.get('routing_schema'):
        yield 'Routing requested', state.get('routing_requested', 'unknown')
        yield 'Routing applied', state.get('routing_applied') or 'Pending'
        yield 'Routing transaction', str(state.get('routing_phase', 'unknown')) + ' · epoch ' + str(state.get('routing_epoch', '?'))
        yield 'Core mode', state.get('core_mode', 'unknown')
        if state.get('chain'):
            chain = state['chain']
            def path(exit_id, entry=None):
                return (entry or chain['entry'])[:12] + ' → ' + exit_id[:12]
            yield 'Requested TCP chain', path(chain['exit'])
            yield 'Active TCP chain', path(chain['exit']) if state.get('ready') else 'Blocked'
            yield 'Firefox Identity', path(chain.get('identity') or chain['exit'], chain.get('identity_entry')) + (
                ' · verified' if state.get('identity_ready') else ' · blocked')
            recovery = state.get('chain_recovery')
            if recovery:
                summary = [recovery.get('role'), recovery['result']]
                if recovery.get('at'):
                    summary.append(stamp(recovery['at']))
                if recovery.get('next_retry'):
                    summary.append('retry at ' + stamp(recovery['next_retry']))
                yield 'Chain recovery', ' · '.join(filter(None, summary))
        yield 'Sampled TCP leaf', state.get('sampled_egress_identity') or 'Not proven'
        capabilities = state.get('capabilities', {})
        udp = capabilities.get('udp', 'not-probed')
        if capabilities.get('udp_declared') is True:
            udp += ' (declared by node)'
        yield 'Protocol coverage', 'DNS: ' + capabilities.get('dns', 'unknown') + ' · UDP: ' + udp + ' · ICMP: ' + capabilities.get('icmp', 'not-probed')
    tunnel = state.get('ip_tunnel_health', {})
    if mode in ('proxy', 'blocked') and tunnel:
        yield 'WireGuard health', tunnel['stage'] + (' · handshake: ' + tunnel['handshake'] if 'handshake' in tunnel else '')
    if mode == 'proxy':
        yield 'Application egress', ('Uniform proxy routing' if state.get('routing_applied') == 'proxy-only'
            else 'Rule routing · DIRECT or proxy' if state.get('routing_applied') == 'rules'
            else 'Routing pending' if state.get('routing_schema')
            else 'Uniform proxy routing' if state.get('proxy_only') else 'Rule routing · DIRECT or proxy')
    elif mode == 'direct':
        yield 'Application egress', 'Direct · local Gost provides passthrough'
    elif mode == 'blocked':
        yield 'Application egress', 'Blocked · core recovery and link maintenance retained'
    if state.get('reason'):
        yield 'Transition reason', REASONS.get(str(state['reason']).split(':')[0], 'Inspect coordinator state with proxy-inspect')
    if paths := state.get('paths'):
        labels = {'transparent': 'Transparent', 'relay': 'Gost', 'dns': 'Public DNS',
                  'strict': 'Strict inlet', 'loopback': 'Local recovery'}
        values = []
        for name, label in labels.items():
            if name not in paths or name == 'strict' and mode != 'proxy':
                continue
            verdict = paths[name]
            if any(reason.endswith(' is disabled') for reason in verdict.get('reasons', [])):
                continue
            values.append(label + (' ready' if verdict.get('ready') else ' unavailable'))
        yield 'Network paths', ' · '.join(values)
    yield 'System DNS', DNS.get(state.get('dns_mode'), 'Unknown')
    lease = state.get('authorization_lease', {})
    if mode == 'proxy':
        yield 'DNS validation', ('Local DNSSEC · unsigned zones remain unsigned'
            if state.get('dns_validation') == 'local-dnssec' else 'Encrypted core resolvers')
        if lease.get('required'):
            yield 'Application authorization', (f"Kernel lease · {lease.get('remaining', 0)}s remaining"
                if lease.get('active') else 'Kernel lease expired or pending')
    if lease.get('required') or mode == 'blocked':
        yield 'Desktop delay tests', ('B lease active' if mode == 'proxy' and lease.get('active') and not state.get('alarm')
                                      else 'Waiting for B authorization · retry once active')
    if mode == 'proxy' and (application := state.get('application_health')):
        labels = {'system-dns': 'System DNS', 'rules-https': 'Desktop HTTPS',
                  'strict-connect': 'Strict CONNECT', 'strict-https': 'Strict HTTPS'}
        results = {'passed': 'Passed', 'failed': 'Failed', 'not-probed': 'Not proven'}
        yield 'Desktop path check', ' · '.join(f'{labels[key]} {results[value]}'
            for key, value in application['checks'].items()) + ' · ' + stamp(application['at'])
        if evidence := exit_evidence(application):
            yield 'MATCH exit check', evidence
        if application.get('recovered_at'):
            yield 'Default application exit', 'Switched within the same country or territory · ' + stamp(application['recovered_at'])
    if state.get('mode') == 'direct':
        encryption = {'strict': 'Strict encryption', 'opportunistic': 'Bounded plaintext recovery allowed'}.get(state.get('dns_encryption'), 'Unknown policy')
        yield 'DNS policy', encryption
        verdicts = {'secure': 'Validated', 'reachable': 'Reachable', 'unavailable': 'Unavailable',
                    'validation-error': 'Validation failed', 'indeterminate': 'Indeterminate', 'insecure': 'Unsigned answer',
                    'not-probed': 'Not probed', 'unknown': 'No observation'}
        yield 'DNS checks', 'Local: ' + verdicts.get(state.get('dns_local'), 'No observation') + '; encrypted upstream: ' + verdicts.get(state.get('dns_transport'), 'No observation')
        if state.get('budget_remaining') is not None:
            yield 'Recovery budget', f"Remaining {state['budget_remaining']}s / total {state.get('budget_total') or '?'}s; active window {state.get('window_remaining', 0)}s"
        if state.get('plaintext_override'):
            yield 'Manual override', 'Plaintext recovery override enabled'
    observations = state.get('observations', {})
    for key, label, result in [('verification', 'Firewall check', {'ok': 'Passed', 'degraded': 'Passed · warnings'}.get(state.get('verification'), 'Not passed')),
                               ('relay', 'Local relay', MODES.get(state.get('relay_mode'), 'Unknown')),
                               ('dns_leases', 'DNS leases', 'Applied' if state.get('dns_lease_status') == 'applied' else 'Pending')]:
        observation = observations.get(key, {})
        flags = []
        if not observation.get('fresh'): flags.append('Observation stale or missing')
        if not observation.get('generation_matches'): flags.append('Policy generation differs')
        yield label, f"{result} · {age(observation)}" + ('; ' + ', '.join(flags) if flags else '')
    yield 'Enforcement alarm', 'Active · inspection required' if state.get('alarm') else 'None'
    health = state.get('last_proxy_health', {})
    if mode in ('proxy', 'blocked') and health:
        value = 'Passed' if health.get('ok') else HEALTH_STAGES.get(health.get('failure_stage'),
                                                                 REASONS.get(health.get('reason'), 'Incomplete'))
        yield 'Last proxy probe', value + f" · duration {health.get('duration_ms', '?')} ms"
        if health.get('delay_primary_ok') is False:
            dns = {True: 'resolved', False: 'failed'}.get(health.get('delay_primary_dns_ok'), 'not sampled')
            fallback = ' · profile fallback verified' if health.get('ok') and health.get('delay_fallback') else ''
            yield 'Delay test target', f'Primary HTTP failed · primary DNS {dns}' + fallback
        if not health.get('ok') and len(stages := health.get('failure_stages', [])) > 1:
            yield 'Probe failure sequence', ' → '.join(HEALTH_STAGES.get(stage, clean(stage)) for stage in stages)
        if health.get('dns_leaf'):
            yield 'lf-dns leaf', health['dns_leaf'] + ' · ' + SESSION_RESULTS.get(health.get('dns_leaf_session'), 'Session not sampled')
        if health.get('dns_survey_total'):
            yield 'DNS candidate sessions', (f"{health['dns_survey_ok']} passed · "
                f"{health['dns_survey_tested']}/{health['dns_survey_total']} recent samples")
        if health.get('dns_recovery'):
            results = {'incomplete': 'Session probe incomplete', 'no-session': 'No alternative DoH session',
                       'cold-validator': 'Replacement selected in C, waiting for a validated answer',
                       'validated': 'Replacement resolved the probe name', 'rolled-back': 'Trial rolled back',
                       'budget': 'Insufficient time for another trial', 'unchanged': 'No alternative available'}
            verdict = results.get(health['dns_recovery'], 'Unknown')
            if type(health.get('dns_candidates_ok')) is int:
                verdict += f" · {health['dns_candidates_ok']} alternatives passed DoH"
            yield 'DNS recovery', verdict
        if health.get('dns_switched_at'):
            yield 'DNS transport', 'lf-dns switched automatically · ' + stamp(health['dns_switched_at'])
        if evidence := exit_evidence(health):
            yield 'lf-remote exit check', evidence
        if health.get('remote_recovered_at'):
            yield 'Strict exit', 'lf-remote switched within the same country or territory · ' + stamp(health['remote_recovered_at'])
        if mode == 'blocked' and state.get('routing_requested') == 'rules':
            yield 'Recovery', 'Automatic rechecks · select lf-remote in mihomo-ui → Routes & nodes'
        if samples := health.get('leaf_sessions'):
            yield 'Leaf session sample', f"{samples['ok']} passed · {samples['node-auth']} auth rejected · {samples['session-unavailable']} unavailable at DoH endpoints"
        if reasons := health.get('session_failures'):
            yield 'DoH session failures', ' · '.join(f'{key} {count}' for key, count in sorted(reasons.items()))
        fields = [('data_plane_ok', 'Mixed HTTP'), ('route_ok', 'Route'),
                  ('dns_ok', 'TUN DNS'), ('managed_dns_ok', 'Managed DNS'),
                  ('application_dns_ok', 'System DNS'), ('tun_ok', 'TUN'),
                  ('domestic_dns_ok', 'Domestic system DNS'), ('domestic_route_ok', 'Domestic DIRECT route')]
        if any(key in health for key, _ in fields):
            yield 'Probe layers', ' · '.join(label + ': ' +
                ('Passed' if health.get(key) is True else 'Failed' if health.get(key) is False else 'Not proven')
                for key, label in fields)
    preflight = state.get('last_preflight', {})
    if preflight:
        yield 'Last preparation', PHASES.get(preflight.get('phase'), 'Incomplete')
        subscription = preflight.get('subscription', {})
        if subscription:
            yield 'Last preflight nodes', f"Inline {subscription.get('inline_nodes', 0)} · providers {subscription.get('mutable_sources', 0)}"
            yield 'TLS exceptions', f"Allowed by name {subscription.get('certificate_exceptions_allowed', 0)}; rejected {subscription.get('certificate_exceptions_rejected', 0)}"
            if subscription.get('mutable_sources'):
                yield 'Provider validation', 'Core validates contents at load/refresh; preflight checks configuration'
                if subscription.get('named_certificate_exceptions'):
                    yield 'Provider trust', 'Named TLS exceptions follow same-named provider replacements'
    if not ready:
        translated = {'policy is not proxy': 'Proxy mode', 'policy is not direct': 'Direct mode',
                      'DNS is not proxy': 'Proxy DNS path', 'direct DNS unavailable': 'Direct DNS availability',
                      'enforcement alarm active': 'Enforcement alarm clearance', 'rules not verified for this generation': 'Current policy verification',
                      'rules verification stale': 'Fresh rule verification', 'plaintext window expired': 'A valid plaintext recovery lease'}
        if reasons := state.get('reasons', [])[:10]:
            yield 'Pending readiness checks', ' · '.join(translated.get(reason, clean(reason)) for reason in reasons)
        yield 'Diagnostics', 'sudo proxy-control preflight · proxy-inspect'
        if mode == 'blocked':
            if state.get('routing_schema'):
                cache = state.get('source_recovery_cache')
                if cache in CACHE_RESULTS:
                    yield 'Cached recovery', CACHE_RESULTS[cache]
                if cache == 'eligible':
                    yield 'Recovery', 'Apply the compatible download with sudo proxy-control recover --cached.'
                else:
                    yield 'Recovery', 'Fetch with sudo proxy-control recover. To change sources, first run mihomo-source use SOURCE_ID.'
            yield 'Core logs', 'sudo journalctl -b -u mihomo.service -n 60'
    if preflight and not preflight.get('ready'):
        yield 'Preparation action', 'Run sudo proxy-control preflight for the preparation result.'


def render(state, columns=88, color=False, plain=False):
    content = list(rows(state))
    if plain:
        return '\n'.join(label + ': ' + clean(value) for label, value in content)
    columns = max(32, min(columns, 110))
    inner = columns - 4
    title = ' Network status '
    lines = ['╭' + title + '─' * (columns - width(title) - 2) + '╮']
    label_width = max(width(label) for label, _ in content) + 2
    for label, value in content:
        # Wrap values independently to keep continuation lines aligned.
        value_width = inner - label_width
        if value_width >= 22:
            wrapped = wrap(value, value_width)
            body = [label + ' ' * (label_width - width(label)) + wrapped[0]]
            body += [' ' * label_width + line for line in wrapped[1:]]
        else:
            body = [label] + ['  ' + line for line in wrap(value, inner - 2)]
        for line in body:
            lines.append('│ ' + line + ' ' * (inner - width(line)) + ' │')
    lines.append('╰' + '─' * (columns - 2) + '╯')
    text = '\n'.join(lines)
    if color:
        tone = '32' if state.get('ready') else '33' if state.get('mode') == 'blocked' else '31'
        lines[0] = f'\x1b[{tone}m' + lines[0] + '\x1b[0m'
        text = '\n'.join(lines)
    return text


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('state_tool')
    parser.add_argument('--max-age', type=int, default=120)
    parser.add_argument('--verification-max-age', type=int, default=420)
    parser.add_argument('--json', action='store_true')
    parser.add_argument('--plain', action='store_true')
    parser.add_argument('--no-color', action='store_true')
    parser.add_argument('--proxy-only', action='store_true')
    parser.add_argument('--controlled-source', action='store_true')
    parser.add_argument('--profiles')
    args = parser.parse_args()
    spec = importlib.util.spec_from_file_location('network_state', args.state_tool)
    source = importlib.util.module_from_spec(spec); spec.loader.exec_module(source)
    state = source.readiness(target='auto', maximum=args.max_age, verification_maximum=args.verification_max_age)
    state['application_health'] = source.application_health()
    state['proxy_only'] = state.get('routing_applied') == 'proxy-only' if state.get('routing_schema') else args.proxy_only
    state['subscription_health'] = source.subscription_health(
        '/nonexistent/mihomo-profiles' if args.controlled_source or not args.profiles else args.profiles, state.get('profile_refresh'),
        fetch=state.get('source_fetch'))
    if args.controlled_source:
        state['auto_update'] = {'state': 'controlled', 'schedule': source.controlled_schedule(state)}
    elif args.profiles:
        state['auto_update'] = source.auto_update(args.profiles)
        state['profile_vs_runtime'] = source.profile_vs_runtime(args.profiles)
    if args.json:
        print(json.dumps(state, ensure_ascii=False))
    else:
        print(render(state, shutil.get_terminal_size((88, 24)).columns,
                     sys.stdout.isatty() and not args.no_color and 'NO_COLOR' not in os.environ, args.plain))


if __name__ == '__main__':
    main()
