"""Consume a fresh health proof once; lease failure never selects direct access.

The caller holds the coordinator's policy lock. Kernel timeouts enforce expiry
even when the caller stops running. Proof time is boot time, including suspend.
"""
import hashlib
import json
import math
import os
from pathlib import Path
import re
import subprocess
import sys
import time


def read(path):
    return json.loads(path.read_text())


def publish(path, record, mode):
    temporary = path.with_suffix('.new')
    fd = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | os.O_NOFOLLOW, mode)
    with os.fdopen(fd, 'w') as stream:
        os.fchmod(stream.fileno(), mode)
        json.dump(record, stream)
        stream.write('\n')
    temporary.replace(path)


def entry_stamp():
    group = Path('/sys/fs/cgroup/untrusted.slice/mihomo-entry.service')
    process, = (group / 'cgroup.procs').read_text().split()
    if not process.isdecimal():
        raise ValueError('missing entry process')
    return f'{group.stat().st_ino}/{process}'


def chain_proof(selection, proof):
    try:
        return (proof.get('chain') == selection['chain'] and proof.get('entry_stamp') == entry_stamp()
                and proof.get('digest') == selection['chain_snapshot'])
    except (OSError, ValueError, KeyError):
        return False


def full_routing_proof(proof, target, tunnel=None):
    scope = proof.get('scope')
    requests = scope.get('requests') if isinstance(scope, dict) else None
    required = {'mixed-tcp', 'fake-ip-tcp'} | ({'real-address-dns'} if target == 'proxy-only' else set())
    requires_icmp = target == 'proxy-only' and tunnel is not None
    if requires_icmp:
        required |= {'icmp4-echo', 'icmp6-echo'}
    return (proof.get('ok') is True and isinstance(requests, list)
        and all(isinstance(value, str) for value in requests) and required <= set(requests)
        and all(proof.get(key) is True for key in ('data_plane_ok', 'route_ok', 'dns_ok', 'tun_ok', 'config_ok', 'listener_ok'))
        and (target != 'proxy-only' or proof.get('real_dns_ok') is True)
        and (not requires_icmp or proof.get('ip_tunnel_ok') is True))


ROUTING_BINDING = ('routing_epoch', 'routing_policy_digest', 'isolation_backend')


def lease_active(root=Path('/run'), now=None, *, target=None, core_stamp=None, version=None, public_snapshot=False):
    """Recognize the unexpired lease for the current policy and snapshot."""
    root = Path(root)
    state = root / 'proxy-mode'
    policy = read(state / 'state.json')
    lease = read(state / 'authorization.json')
    boot = (state / 'boot-id').read_text().strip()
    if public_snapshot:
        # An existing relay can match the published digest without reading
        # the coordinator's private authority files.
        source = read(state / 'source.json')
        snapshot = source.get('snapshot') if source.get('boot_id') == boot else None
    else:
        snapshot = (state / 'config-digest').read_text().strip()
        if (state / 'authorized-config').read_text().strip() != snapshot:
            return False
    epoch_path = state / 'authorization-epoch'
    epoch = epoch_path.read_text().strip() if epoch_path.exists() else '0'
    now = time.clock_gettime(time.CLOCK_BOOTTIME) if now is None else now
    until = lease.get('until')
    if not (not (root / 'dns-policy/sleeping').exists() and not (root / 'netsec/failed').exists()
            and (state / 'intent').read_text().strip() == 'proxy'
            and policy.get('mode') == 'proxy' and policy.get('authorization_lease_seconds') is not None
            and bool(boot) and lease.get('boot_id') == boot
            and bool(snapshot) and lease.get('digest') == snapshot
            and lease.get('authorization_epoch') == epoch
            and type(policy.get('policy_version')) is int and lease.get('policy_version') == policy['policy_version']
            and (version is None or policy['policy_version'] == version)
            and type(until) in (int, float) and math.isfinite(until) and until > now):
        return False
    if core_stamp is not None and (not core_stamp or lease.get('core_stamp') != core_stamp):
        return False
    if 'routing_epoch' not in policy:
        return target is None and 'routing_epoch' not in lease

    selection = read(state / 'routing.json')
    fixed = target == 'proxy-only' or any('egress_epoch' in record for record in (policy, selection, lease))
    target = target if target is not None else policy.get('routing_requested')
    if target not in ('rules', 'proxy-only') or selection.get('isolation_backend') != 'microvm':
        return False
    binding = ROUTING_BINDING
    if selection.get('chain'):
        if not chain_proof(selection, lease):
            return False
        binding += ('chain',)
    if target == 'proxy-only' and fixed:
        binding += ('egress_requested', 'egress_epoch')
    return (selection.get('boot_id') == boot
        and all(record.get('routing_requested') == record.get('routing_applied') == target
                and record.get('routing_phase') == 'ready' for record in (policy, selection))
        and all(policy.get(key) is not None and policy[key] == selection.get(key) == lease.get(key)
                for key in binding))


def routing_lease_active(root=Path('/run'), now=None, *, target):
    return lease_active(root, now, target=target)


def rules_lease_active(root=Path('/run'), now=None):
    return routing_lease_active(root, now, target='rules')


def blocked_measurement(root, policy, source, verified, public_snapshot):
    """Identify a verified C generation without granting an application lease."""
    state = root / 'proxy-mode'
    boot = (state / 'boot-id').read_text().strip()
    epoch = state / 'authorization-epoch'
    revocation = epoch.read_text().strip() if epoch.exists() else '0'
    now = time.clock_gettime(time.CLOCK_BOOTTIME)
    heartbeat = read(state / 'heartbeat.json')
    selection = read(state / 'routing.json')
    version = policy['policy_version']
    snapshot = source['snapshot']
    keys = (*ROUTING_BINDING, 'routing_requested', 'routing_applied', 'routing_phase',
            'egress_epoch', 'egress_requested', 'chain')
    if (not boot or not snapshot or not source['source_id'] or not source['revision']
            or not revocation or not version or not selection['routing_epoch'] or not selection['routing_policy_digest']
            or any(value['boot_id'] != boot for value in (selection, source, verified))
            or any(policy.get(key) != selection.get(key) for key in keys)
            or selection['isolation_backend'] != 'microvm'
            or selection['routing_requested'] not in ('rules', 'proxy-only')
            or selection['routing_phase'] not in ('ready', 'verifying', 'failed')
            or selection.get('pending_comparison') or (state / 'chain-stopping').exists()
            or (state / 'intent').read_text().strip() != 'proxy'
            or (state / 'status').read_text().strip() != 'blocked'
            or (root / 'dns-policy/sleeping').exists() or (root / 'netsec/failed').exists()
            or verified['result'] not in ('ok', 'degraded') or verified['version'] != version or verified['detail'] != 'blocked'
            or heartbeat['mode'] != 'blocked' or heartbeat['policy_version'] != version
            or not 0 <= now - heartbeat['monotonic_seconds'] <= 120
            or not 0 <= now - verified['monotonic_seconds'] <= 420
            or not public_snapshot and (state / 'config-digest').read_text().strip() != snapshot):
        return None
    fields = ['blocked-measurement', boot, version, revocation, source['source_id'], source['revision'],
              snapshot, *[selection.get(key) for key in keys]]
    return hashlib.sha256(json.dumps(fields, sort_keys=True).encode()).hexdigest()


def speed_binding(root=Path('/run'), *, public_snapshot=False):
    """Bind diagnostics to the exact generation. Only B consumes a serving lease."""
    state = root / 'proxy-mode'
    try:
        source = read(state / 'source.json')
        verified = read(root / 'netsec/state.json')
        policy = read(state / 'state.json')
        if policy.get('mode') == 'blocked':
            return blocked_measurement(root, policy, source, verified, public_snapshot)
        lease = read(state / 'authorization.json')
        if (not lease.get('core_stamp') or not source.get('source_id') or not source.get('revision')
                or policy.get('routing_applied') not in ('rules', 'proxy-only')
                or source.get('snapshot') != lease['digest'] or source.get('boot_id') != lease['boot_id']
                or verified.get('boot_id') != lease['boot_id'] or verified.get('version') != lease['policy_version']
                or verified.get('result') not in ('ok', 'degraded')
                or not lease_active(root, target=policy['routing_applied'], version=lease['policy_version'],
                                    core_stamp=lease['core_stamp'], public_snapshot=public_snapshot)):
            return None
        fields = [lease[key] for key in ('boot_id', 'digest', 'core_stamp', 'authorization_epoch',
                                         'policy_version', 'routing_epoch', 'routing_policy_digest')]
        fields.extend(policy.get(key) for key in ('routing_applied', 'egress_epoch', 'egress_requested'))
        fields.extend((source['source_id'], source['revision']))
        return hashlib.sha256(json.dumps(fields).encode()).hexdigest()
    except (OSError, ValueError, TypeError, KeyError, AttributeError):
        return None


def grant(settings, version, root=Path('/run'), now=None, run=subprocess.run):
    root = Path(root)
    state = root / 'proxy-mode'
    seconds = settings['seconds']
    if seconds is None:
        return
    if type(seconds) is not int or not 30 <= seconds <= 120:
        raise ValueError('invalid authorization lifetime')
    now = time.clock_gettime(time.CLOCK_BOOTTIME) if now is None else now
    proof = read(state / 'health.json')
    policy = read(state / 'state.json')
    boot = (state / 'boot-id').read_text().strip()
    digest = (state / 'config-digest').read_text().strip()
    observed = proof.get('monotonic_seconds')
    public = state / 'authorization.json'
    journal = state / 'authorization-consumed.json'
    previous = read(public) if public.exists() else {}
    consumed = read(journal) if journal.exists() else {}
    epoch = (state / 'authorization-epoch').read_text().strip() if (state / 'authorization-epoch').exists() else '0'
    routing = {}
    if 'routing_epoch' in policy:
        selected = read(state / 'routing.json')
        routing = {key: policy.get(key) for key in ROUTING_BINDING}
        if policy.get('routing_requested') == 'proxy-only' and 'egress_epoch' in selected:
            routing.update({key: policy.get(key) for key in ('egress_requested', 'egress_epoch')})
        if selected.get('chain'):
            if not chain_proof(selected, proof):
                raise ValueError('entry proof unavailable')
            routing['chain'] = selected['chain']
        if (routing['isolation_backend'] != 'microvm'
                or not full_routing_proof(proof, policy.get('routing_requested'), settings.get('ip_tunnel'))
                or policy.get('routing_applied') != policy.get('routing_requested')
                or policy.get('routing_phase') != 'ready'
                or selected.get('boot_id') != boot
                or any(selected.get(key) != value or proof.get(key) != value for key, value in routing.items())):
            raise ValueError('routing proof belongs to another transaction')
    if (policy.get('mode') != 'proxy' or policy.get('policy_version') not in (version, version + 1)
            or (state / 'intent').read_text().strip() != 'proxy'
            or (root / 'dns-policy/sleeping').exists()
            or proof.get('ok') is not True or proof.get('boot_id') != boot
            or not digest or proof.get('digest') != digest
            or proof.get('policy_version') != version
            or proof.get('authorization_epoch') != epoch
            or type(observed) not in (int, float) or not math.isfinite(observed)
            or not 0 <= now - observed < seconds
            or not isinstance(proof.get('proof_id'), str) or not proof['proof_id']
            or proof['proof_id'] == previous.get('proof_id')
            or (consumed.get('boot_id') == boot and (proof['proof_id'] == consumed['proof_id']
                or observed <= consumed['monotonic_seconds']))):
        raise ValueError('stale, replayed or unauthorized health proof')
    remaining = int((observed + seconds - now) * 1000)
    if remaining <= 0:
        raise ValueError('expired health proof')
    # Record consumption before nft: interrupted/ambiguous commits cannot reuse
    # the same proof. Only a new complete health round can retry authorization.
    binding = dict(boot_id=boot, digest=digest, authorization_epoch=epoch,
                   policy_version=policy['policy_version'], **routing)
    if routing.get('chain'):
        binding['entry_stamp'] = proof['entry_stamp']
    core_stamp = proof.get('core_stamp')
    if isinstance(core_stamp, str) and core_stamp:
        binding['core_stamp'] = core_stamp
    record = dict(binding, proof_id=proof['proof_id'])
    if any(previous.get(key) != value for key, value in binding.items()):
        # An initial, legacy or differently bound lease cannot cover this commit.
        publish(public, dict(record, until=0), 0o644)
    publish(journal, dict(boot_id=boot, proof_id=proof['proof_id'], monotonic_seconds=observed), 0o600)
    transaction = ('flush set inet lf_filter b_authorization\n'
        'add element inet lf_filter b_authorization { '
        f'ipv4 timeout {remaining}ms, ipv6 timeout {remaining}ms' + ' }\n')
    run([settings['nft'], '-f', '-'], input=transaction, text=True,
        capture_output=True, timeout=5, check=True)
    fallback = proof.get('delay_fallback')
    if isinstance(fallback, str) and re.fullmatch('[a-f0-9]{64}', fallback):
        record.update(delay_fallback=fallback, monotonic_seconds=observed)
    publish(public, dict(record, until=observed + seconds), 0o644)


if __name__ == '__main__':
    try:
        if sys.argv[2] == '--existing-rules-lease':
            sys.exit(0 if rules_lease_active() else 1)
        if sys.argv[2] == '--existing-observer-lease':
            core_stamp = Path('/sys/fs/cgroup/system.slice/mihomo.service/cgroup.procs').read_text().strip()
            sys.exit(0 if lease_active(core_stamp=core_stamp, version=int(sys.argv[3]),
                                       public_snapshot=os.geteuid() != 0) else 1)
        grant(json.loads(Path(sys.argv[1]).read_text()), int(sys.argv[2]))
    except (OSError, ValueError, IndexError, KeyError, TypeError, AttributeError, subprocess.SubprocessError) as error:
        print('proxy-authorization: ' + type(error).__name__, file=sys.stderr)
        sys.exit(1)
