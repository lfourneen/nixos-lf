"""Compare approved replacement hops without putting applications on a trial path."""
from contextlib import contextmanager, ExitStack
from concurrent.futures import ThreadPoolExecutor
import fcntl
import ipaddress
import json
import os
from pathlib import Path
import re
import socket
import subprocess
import sys
import time
from typing import NamedTuple


ROLES = ('entry', 'exit', 'identity', 'identity_entry')
ENTRIES = ('entry', 'identity_entry')
ERRORS = (OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError)
PROBE_STATUS = frozenset(('ok', 'policy', 'request', 'timeout', 'dial', 'tls-certificate',
                          'transport', 'http-status', 'invalid-address', 'invalid-country',
                          'address-policy', 'country-changed', 'address-changed', 'country-mismatch'))


def clock():
    return time.clock_gettime(time.CLOCK_BOOTTIME)


def observation(data, *, ipv4_only=False):
    if not isinstance(data, list) or len(data) != 3 or not all(isinstance(item, str) for item in data):
        return None
    v4, v6, country = data
    if ipv4_only != (v6 == '') or not re.fullmatch('[A-Z]{2}', country) or country in ('XX', 'ZZ'):
        return None
    for family, value in ((4, v4), (6, v6)):
        if family == 6 and ipv4_only:
            continue
        address = ipaddress.ip_address(value)
        if (address.version != family or not address.is_global or address.is_multicast
                or family == 6 and (address.scope_id or address.ipv4_mapped)):
            return None
    return tuple(data)


class Probe(NamedTuple):
    sample: tuple | None
    ipv4: str
    ipv6: str
    dns: str = 'skip'
    dns_reason: str = ''


def decode_probe(data, *, require_dns=False):
    # The helper is unprivileged. Never interpolate its output into the journal.
    if not isinstance(data, dict):
        raise ValueError('invalid probe report')
    v4, v6 = data.get('ipv4'), data.get('ipv6')
    ipv4_only = v6 == 'no-ipv6-session'
    if v4 not in PROBE_STATUS or not ipv4_only and v6 not in PROBE_STATUS:
        raise ValueError('invalid probe status')
    if v4 != 'ok' or not ipv4_only and v6 != 'ok':
        return Probe(None, v4, v6)
    if require_dns and data.get('dns') != 'ok':
        reason = data.get('dns_reason')
        if reason not in ('timeout', 'tls-certificate', 'transport', 'dial', 'node-auth', 'policy'):
            reason = ''
        return Probe(None, v4, v6, 'unavailable', reason)
    sample = observation(data.get('sample'), ipv4_only=ipv4_only)
    if not sample:
        raise ValueError('incomplete probe report')
    return Probe(sample, v4, v6, 'ok' if require_dns else 'skip')


def city_check(sample, places, baseline=None):
    """Use IPv4 for the displayed city. Both families must confirm the same country."""
    if not sample:
        return None, 'skip'
    v4, v6, country = sample
    a, b = places.get(v4), places.get(v6)
    if not a or v6 and not b:
        if v6 and not a and not b:
            return None, 'missing-both'
        return None, 'missing-v4' if not a else 'missing-v6'
    if a['country'] != country or v6 and b['country'] != country:
        return None, 'country-mismatch'
    if baseline and baseline['country'] != country:
        return a, 'different'
    if v6 and a != b:
        return a, 'family-mismatch'
    if not baseline:
        return a, 'initial'
    return a, 'match' if a == baseline else 'country-match'


def upstream(path, role):
    return 'identity_entry' if role in ('identity_entry', 'identity') and path.get('identity_entry') else 'entry'


def path_checks(reports):
    """A failed entry prevents an independent conclusion about downstream hops."""
    checks = {}
    for role, probe in reports.items():
        if probe.sample:
            result = 'ok' if probe.sample[1] else 'ok-ipv4'
        elif probe.dns == 'unavailable':
            result = 'dns'
        elif probe.ipv4 == 'ok':
            result = 'ipv6-timeout' if probe.ipv6 == 'timeout' else 'ipv6'
        elif probe.ipv6 == 'ok':
            result = 'ipv4-timeout' if probe.ipv4 == 'timeout' else 'ipv4'
        elif any(value not in ('timeout', 'dial', 'transport', 'tls-certificate', 'http-status', 'no-ipv6-session')
                 for value in (probe.ipv4, probe.ipv6)):
            result = 'incomplete'
        else:
            result = 'unreachable'
        checks[role] = result
    for role in ('exit', 'identity'):
        if (role in checks and checks.get(upstream(reports, role)) not in ('ok', 'ok-ipv4')
                and checks[role] not in ('ok', 'ok-ipv4', 'dns')):
            checks[role] = 'upstream'
    return checks


def observe(settings, chain, policy, entry, exit_node=None, *, baseline=False):
    """Anonymous connections join the two UIDs. No listener accepts probe data."""
    probe = settings['exit_probe']
    resolvers = settings['chain']['resolvers'] if exit_node else []
    def start(namespace, node, streams=(), target=''):
        command = [settings['chain']['nsenter'], '--net=/run/netns/' + namespace,
                   '--setgid=' + str(probe['gid']), '--setuid=' + str(probe['uid']),
                   probe['core'], 'lf-probe-exits']
        fds = [item.fileno() for item in streams]
        payload = dict(hop=True, nodes=[chain.leaf(node, 'lf-entry')], policy=policy, streams=fds,
                       target=target, resolvers=resolvers)
        if baseline and exit_node is not None and not target:
            payload['sample'] = 'baseline'
        return subprocess.run(command, input=json.dumps(payload).encode(), pass_fds=fds, extra_groups=[],
            cwd='/', stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, check=True, timeout=6,
            env={'SSL_CERT_FILE': '/etc/ssl/certs/ca-certificates.crt', 'SKIP_SYSTEM_IPV6_CHECK': '1'})

    if exit_node is None:
        result = start(chain.NS, entry)
    else:
        with ExitStack() as stack, ThreadPoolExecutor(max_workers=1) as pool:
            outside, inside = zip(*(socket.socketpair() for _ in range(4 + len(resolvers))))
            for sock in (*outside, *inside):
                stack.enter_context(sock)
            relay = pool.submit(start, chain.NS, entry, outside, chain.endpoint(exit_node))
            try:
                result = start(settings['topology']['namespace'], exit_node, inside)
            finally:
                for sock in inside:
                    sock.close()
            relay.result()
    return decode_probe(json.loads(result.stdout), require_dns=exit_node is not None)


@contextmanager
def trial(routing, settings, chain, candidate):
    address = ipaddress.ip_address(candidate['server'])
    name = 'trial' + str(address.version)
    pair = f'{address} . {int(candidate["port"])}'
    def apply(namespace, enable):
        table = 'entry' if namespace else 'lf_routing'
        script = f'flush set inet {table} {name}\n'
        if enable:
            script += f'add element inet {table} {name} {{ {pair} }}\n'
        command = [settings['nft'], '-f', '-']
        if namespace:
            command = [settings['chain']['ip'], 'netns', 'exec', chain.NS, *command]
        subprocess.run(command, input=script, text=True, check=True, timeout=2, capture_output=True)
    # Only C has a trial slot. Expiry bounds even an interrupted probe.
    with ExitStack() as stack:
        for namespace in (True, False):
            apply(namespace, True)
            stack.callback(apply, namespace, False)
        yield


def candidates(routing, catalog, selected, role, excluded):
    public, nodes = catalog[:2]
    items = {item['id']: item for item in public['nodes']}
    anchors = selected.get('anchors', {})
    reserves = selected.get('backups', {})
    original = items[anchors.get(role, selected[role])]
    if not original.get('location'):
        return
    protected = set(excluded)
    def endpoints(identifier):
        return routing.chain_peers(nodes[identifier])
    for key in ROLES:
        if selected.get(key):
            protected.update(endpoints(selected[key]))
            if key != role and key in anchors:
                protected.update(endpoints(anchors[key]))
    # Reserve aliases too, so a second name cannot jump the manual queue.
    reserved = set()
    for choices in reserves.values():
        for identifier in choices:
            reserved.update(endpoints(identifier))
    def eligible(item):
        return (item['source'] == original['source'] and item.get('location')
                and item['location']['country'] == original['location']['country'])
    # Preserve catalog order inside each tier. Manual reserves remain last.
    for identity, item in sorted(items.items(), key=lambda pair: pair[1].get('location') != original['location']):
        if not eligible(item):
            continue
        peers = endpoints(identity)
        if peers and not protected.intersection(peers) and not reserved.intersection(peers):
            protected.update(peers)
            yield identity
    for identity in reserves.get(role, []):
        peers = endpoints(identity)
        if eligible(items[identity]) and peers and not protected.intersection(peers):
            protected.update(peers)
            yield identity


def current_core():
    return Path('/sys/fs/cgroup/system.slice/mihomo.service/cgroup.procs').read_text().strip()


def current_stamp(authorization):
    return [authorization.entry_stamp(), current_core()]


def confirmation():
    return json.loads(os.pread(int(os.environ['LF_CHAIN_CHECK_FD']), 131072, 0))


def validate_request(settings, routing, record):
    proof = confirmation()
    state = Path(settings['state'])
    if (proof['epoch'] != record['routing_epoch'] or proof['chain'] != record['chain']
            or (state / 'intent').read_text().strip() != 'proxy'
            or (state / 'status').read_text().strip() != proof['mode']
            or record['routing_phase'] != 'ready' or not 0 <= clock() - proof['at'] < 5
            or current_stamp(routing.module(settings['authorization_tool'], 'watch_auth')) != proof['stamp']):
        raise ValueError('obsolete chain comparison')


def confirm(settings, routing, record):
    """Repeat the comparisons in C on the new links before allowing core startup."""
    proof = confirmation()
    chain = routing.chain_tool(settings)
    state = Path(settings['state'])
    if (record['routing_epoch'] != proof['epoch'] + 1 or not record.get('pending_comparison')
            or record['routing_phase'] != 'verifying' or (state / 'intent').read_text().strip() != 'proxy'
            or (state / 'status').read_text().strip() != 'blocked'):
        raise ValueError('invalid chain trial')
    entries = routing.read(Path(settings['chain']['runtime']) / 'mihomo.yaml')['proxies']
    output = chain.yaml.safe_load((Path(settings['runtime']) / 'chain/mihomo.yaml').read_bytes())
    nodes = dict(zip(ENTRIES, entries))
    nodes.update(zip(('exit', 'identity'), output['proxies']))
    if (set(nodes) != set(proof['reference']) or len(nodes) != len(entries) + len(output['proxies'])
            or 'identity_entry' in nodes and 'identity' not in nodes):
        raise ValueError('chain role changed')
    def check(role):
        return observe(settings, chain, output['lf-private-targets'], nodes[upstream(nodes, role)],
                       None if role in ENTRIES else nodes[role]).sample
    with ThreadPoolExecutor(max_workers=len(nodes)) as pool:
        results = dict(zip(nodes, pool.map(check, nodes)))
    if (clock() >= proof['until'] or any(value is None or list(value) != proof['reference'][role]
                                        for role, value in results.items())):
        raise ValueError('new chain did not match')
    record.pop('pending_comparison')
    routing.atomic(state / 'routing.json', record)
    (state / 'authorize-window').touch(mode=0o600)


class Watch:
    def __init__(self, settings, routing):
        self.settings, self.routing = settings, routing
        self.state = Path(settings['state'])
        self.chain = routing.chain_tool(settings)
        self.auth = routing.module(settings['authorization_tool'], 'watch_auth')
        self.epoch = self.stamp = None
        self.excluded = {key: set() for key in ROLES}

    def report(self, record, result, role=None, *, delay=None):
        info = (record['routing_epoch'], result, role)
        if info != getattr(self, 'last_report', None):
            print('chain observation', *info, flush=True)
            self.last_report = info
        report = dict(routing_epoch=record['routing_epoch'], result=result, role=role, at=int(time.time()))
        if delay:
            report['next_retry'] = report['at'] + delay
        self.routing.atomic(self.state / 'chain-watch.json', report)

    def defer(self, record, result, role=None, *, retry=False):
        """Defer expensive observations, but allow a bounded in-place retry in C."""
        self.delay = min(300, max(30, 2 * self.delay))
        self.next_sample = clock() + self.delay
        self.retry_allowed = retry
        self.report(record, result, role, delay=self.delay)
        if retry:
            self.retry_current(record)

    def diagnose(self, record, phase, checks, city_issues=None):
        epoch = record['routing_epoch']
        signature = (epoch, phase, checks, city_issues)
        changed = signature != getattr(self, 'last_diagnosis', None)
        if not changed and clock() < self.next_diagnosis:
            return
        self.last_diagnosis, self.next_diagnosis = signature, clock() + 60
        at = int(time.time())
        report = dict(routing_epoch=epoch, phase=phase, at=at, checks=checks)
        if city_issues:
            report['city_issues'] = city_issues
        self.routing.atomic(self.state / 'chain-checks.json', report)
        if phase == 'baseline':
            return
        failed = [role for role in checks if checks[role] not in ('ok', 'ok-ipv4', 'upstream', 'incomplete')]
        role = failed[0] if len(failed) == 1 else 'unknown'
        if changed:
            print(f'chain diagnosis epoch={epoch} role={role} ' +
                  ' '.join(f'{key}={value}' for key, value in checks.items()), flush=True)
        if role != 'unknown':
            self.routing.atomic(self.state / 'chain-fault.json', dict(
                at=at, role=role, node=record['chain'][role], issue=checks[role]))

    def reset(self, record, stamp):
        self.epoch, self.stamp = record['routing_epoch'], stamp
        self.reference, self.cursor = {}, {}
        self.last_probes = {}
        self.until = self.next_sample = self.failures = self.delay = 0
        self.activity, self.retry_allowed = None, False
        self.selected = record['chain']
        saved = self.chain.baseline_records(self.settings, self.selected)
        self.cities = {role: item['location'] for role, item in saved.items()}
        # Older records always required both families.
        self.ipv4_only = {role for role, item in saved.items() if item.get('ipv4_only') is True}

    def remember(self, cities, samples):
        for role, city in cities.items():
            if not city:
                continue
            if role not in self.cities and role not in self.selected.get('anchors', {}):
                self.cities[role] = city
                if not samples[role][1]:
                    self.ipv4_only.add(role)
            if samples[role][1] and self.matches(role, city):
                self.ipv4_only.discard(role)
        self.routing.atomic(self.state / 'chain-cities.json', {
            role: dict(node=self.chain.anchor(self.selected, role), location=city, ipv4_only=role in self.ipv4_only)
            for role, city in self.cities.items()}, 0o600)

    def matches(self, role, city):
        return bool(city and role in self.cities and city['country'] == self.cities[role]['country'])

    def probe_status(self, phase, role, probe, places):
        previous = self.reference.get(role)
        if probe.sample is None:
            comparison = 'incomplete'
        elif previous is None:
            comparison = 'initial'
        else:
            fields = ('ipv4', 'ipv6', 'country')
            comparison = '+'.join(k for k, old, new in zip(fields, previous, probe.sample) if old != new) or 'match'
        # Cache only categories. Suppress identical retries for five minutes.
        key = (phase, role)
        location, city = city_check(probe.sample, places, self.cities.get(role))
        # Report which fields disagree without logging either IP or place.
        difference = ''
        if city == 'family-mismatch':
            a, b = (places[ip] for ip in probe.sample[:2])
            difference = ' differs=' + '+'.join(k for k in ('region', 'city') if a.get(k) != b.get(k))
        detail = ' dns_reason=' + probe.dns_reason if probe.dns_reason else ''
        info = (probe.ipv4, probe.ipv6, comparison, probe.dns, city, difference, detail)
        last, until = self.last_probes.get(key, (None, 0))
        if info != last or clock() >= until:
            print(f'chain probe epoch={self.epoch} phase={phase} role={role} '
                  f'ipv4={probe.ipv4} ipv6={probe.ipv6} comparison={comparison} dns={probe.dns} city={city}{difference}{detail}', flush=True)
            self.last_probes[key] = (info, clock() + 300)
        return location, city

    def retry_current(self, record):
        """Recycle the same guests in C. Keep routing, pins and snapshots intact."""
        state = self.state
        if (record['routing_phase'] != 'ready' or record.get('pending_comparison')
                or (state / 'status').read_text().strip() != 'blocked'):
            return
        cooldown = state / 'last-guest-retry.json'
        if cooldown.exists() and clock() - self.routing.read(cooldown)['at'] < 600:
            return
        # tick already owns operator.lock. Don't interrupt a manual preview.
        with (state / 'exit-probe.lock').open('a') as job:
            fcntl.flock(job, fcntl.LOCK_EX | fcntl.LOCK_NB)
            with self.routing.transition_locks(self.settings, blocking=False):
                health = self.routing.read(state / 'health.json')
                # A broken chain can alternate between mixed HTTP and DNS
                # failures. Unrelated DNS errors and rejected credentials do
                # not justify recycling guests.
                failed = (health.get('reason'), health.get('failure_stage'))
                if failed != ('node', 'leaf-unavailable') and not (
                        record.get('chain') and failed == ('dns', 'validator-dns')
                        and 'mixed-request' in health.get('failure_stages', ())
                        and health.get('managed_dns_ok') is False):
                    return
                if (health.get('ok') is not False or (state / 'status').read_text().strip() != 'blocked'
                        or health.get('failure_streak', 0) < 5
                        or not 0 <= clock() - health['monotonic_seconds'] <= 45
                        or health['routing_epoch'] != record['routing_epoch']
                        or not health.get('core_stamp') or health['core_stamp'] != current_core()
                        or record.get('chain') and not self.auth.chain_proof(record, health)
                        or self.routing.binding(self.settings) != record
                        or self.auth.speed_binding(state.parent) is None):
                    return
                units = ['mihomo.service']
                if record.get('chain'):
                    units.append('mihomo-entry.service')
                self.routing.atomic(cooldown, dict(at=clock()))
                # Queue only while the verified C generation is locked. Startup
                # and re-authorization subsequently run under the normal guards.
                subprocess.run([self.settings['systemctl'], '--no-block', 'try-restart', *units],
                               timeout=3, check=True, capture_output=True)
                print('retry current route in C', record['routing_epoch'], len(units), flush=True)

    def health_state(self, record, stamp):
        mode = (self.state / 'status').read_text().strip()
        health = self.routing.read(self.state / 'health.json')
        if (not self.auth.chain_proof(record, health) or health.get('core_stamp') != stamp[1]
                or health.get('routing_epoch') != self.epoch):
            return
        if mode == 'proxy':
            if not health.get('ok') or not self.auth.lease_active(core_stamp=stamp[1]):
                return
            identity_ok = True
            if self.selected['identity']:
                try:
                    identity = self.routing.read(self.state.parent / 'mihomo-identity-health/status.json')
                    fields = ('boot_id', 'digest', 'authorization_epoch', 'core_stamp', 'entry_stamp', 'routing_epoch')
                    identity_ok = (0 < identity['until'] - clock() <= 22
                                   and all(identity.get(k) is not None and identity[k] == health.get(k) for k in fields))
                except ERRORS:
                    identity_ok = False
            return mode, identity_ok
        if mode == 'blocked' and health.get('ok') is False and health.get('failure_streak', 0) >= 2:
            return mode, False

    def tick(self):
        with (self.state / 'operator.lock').open('a') as operator:
            fcntl.flock(operator, fcntl.LOCK_EX | fcntl.LOCK_NB)
            return self.check(operator)

    def check(self, operator):
        state, routing, settings = self.state, self.routing, self.settings
        if not (state / 'intent').exists() or (state / 'intent').read_text().strip() != 'proxy':
            self.epoch, self.reference = None, {}
            self.excluded = {key: set() for key in ROLES}
            return
        record = routing.binding(settings)
        if not record.get('chain') or record['routing_phase'] != 'ready':
            self.epoch, self.reference = None, {}
            self.retry_current(record)
            return
        if (state.parent / 'dns-policy/sleeping').exists():
            return
        try:
            stamp = current_stamp(self.auth)
            if not stamp[1]:
                raise ValueError('inactive core')
        except (OSError, ValueError):
            try:
                self.auth.entry_stamp()
                self.diagnose(record, 'local', {'exit': 'core-service'})
            except (OSError, ValueError):
                self.diagnose(record, 'local', {'entry': 'entry-service'})
            self.report(record, 'unobserved')
            return
        if self.epoch != record['routing_epoch'] or stamp != self.stamp:
            self.reset(record, stamp)
        if record['chain'] != self.selected:
            return
        activity = self.health_state(record, stamp)
        if not activity:
            return
        mode, identity_ok = activity
        # A transition to C or an identity outage must cut short a healthy
        # sampling interval. Alternating node/DNS errors in C are one outage.
        if activity != self.activity:
            self.activity = activity
            self.delay = self.next_sample = 0
            self.retry_allowed = False
        if identity_ok:
            self.failures = 0
            self.cursor.clear()
        else:
            self.failures += 1
            if self.failures < 2:
                return
        if clock() < self.next_sample:
            if self.retry_allowed:
                self.retry_current(record)
            return
        if mode == 'blocked' and self.auth.speed_binding(state.parent) is None:
            return
        sources = routing.read(settings['source_settings'])
        with (Path(sources['root']) / 'source.lock').open('a') as lock:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            catalog = self.chain.catalog(routing, settings, sources, record)
        # Credentials from the catalog belong to this observation only.
        public, nodes = catalog[:2]
        if self.selected['accepted'] != catalog[4].name or self.selected['source'] != public['source']:
            return
        roles = [role for role in ROLES if self.selected.get(role)]
        for role in roles:
            endpoints = routing.chain_peers(nodes[self.selected[role]])
            for other in ROLES:
                # Both entry roles already see the physical address. Once a
                # dedicated entry is retired it can be a system entry again.
                # Active roles, anchors and reserves stay disjoint in candidates().
                if other != role and not (role in ENTRIES and other in ENTRIES):
                    self.excluded[other].update(endpoints)
        policy = routing.read(settings['policies'][routing.policy_key(record)])['lf-private-targets']
        samples, cities = {}, {}

        def measure(path, checks, phase):
            def check(key):
                entry = nodes[path[upstream(path, key)]]
                return observe(settings, self.chain, policy, entry,
                               None if key in ENTRIES else nodes[path[key]], baseline=phase == 'baseline')
            try:
                with ThreadPoolExecutor(max_workers=len(checks)) as workers:
                    reports = dict(zip(checks, workers.map(check, checks)))
            except ERRORS:
                # A local helper failure cannot identify a faulty hop.
                self.defer(record, 'unavailable')
                raise
            addresses = (ip for report in reports.values() if report.sample for ip in report.sample[:2] if ip)
            places = self.chain.locations(settings, addresses)
            city_issues = {}
            for key, probe in reports.items():
                samples[key] = probe.sample
                cities[key], result = self.probe_status(phase, key, probe, places)
                if probe.sample and not probe.sample[1] and key in self.cities and key not in self.ipv4_only:
                    # A renewed or replacement path must keep every family
                    # already verified for this role, including after restart.
                    samples[key] = cities[key] = None
                    reports[key] = probe._replace(sample=None)
                if result not in ('initial', 'match', 'country-match', 'skip'):
                    city_issues[key] = result
            # City eligibility is separate from connectivity. A live path
            # can respond on both families without a usable recovery city.
            if phase in ('baseline', 'live'):
                self.diagnose(record, phase, path_checks(reports), city_issues)

        measure(self.selected, roles, 'baseline' if identity_ok else 'live')
        if identity_ok:
            if not self.auth.lease_active(core_stamp=stamp[1]):
                return
            self.remember(cities, samples)
            # An incomplete refresh cannot extend the 15-minute reference.
            # Conflicting or unknown geography revokes it immediately.
            if any(samples[k] and not self.matches(k, cities[k]) for k in roles):
                self.until = 0
            for key in roles:
                if not samples[key]:
                    return self.defer(record, 'unavailable', key)
                if not cities[key] or not self.cities.get(key):
                    return self.defer(record, 'unknown-city', key)
                if not self.matches(key, cities[key]):
                    return self.defer(record, 'different', key)
            self.reference = samples
            self.until = clock() + 900
            self.next_sample = clock() + 300
            self.delay = 0
            self.report(record, 'ready-ipv4' if self.ipv4_only else 'ready')
            return

        if mode == 'proxy':
            role = 'identity_entry' if 'identity_entry' in samples and not samples['identity_entry'] else 'identity'
        else:
            role = 'entry' if samples['entry'] is None else 'exit'
        if not self.reference or clock() >= self.until:
            return self.defer(record, 'unobserved', role if samples[role] is None else None, retry=mode == 'blocked')
        if samples[role] is not None:
            result = 'responsive' if self.matches(role, cities[role]) else 'different'
            return self.defer(record, result, role, retry=mode == 'blocked')
        affected = [k for k in roles if k == role or upstream(self.selected, k) == role]
        if any(not self.matches(k, cities[k]) for k in roles if k not in affected):
            return self.defer(record, 'different', role, retry=mode == 'blocked')
        pool = list(candidates(routing, catalog, self.selected, role, self.excluded[role]))
        if not pool:
            return self.defer(record, 'no-candidate', role, retry=mode == 'blocked')
        # Let waiting manual operations run before a second network probe.
        # Each probe still owns the namespace and route for its full lifetime.
        fcntl.flock(operator, fcntl.LOCK_UN)
        time.sleep(0)
        fcntl.flock(operator, fcntl.LOCK_EX | fcntl.LOCK_NB)
        if ((state / 'intent').read_text().strip() != 'proxy' or routing.binding(settings) != record
                or current_stamp(self.auth) != stamp or self.health_state(record, stamp) != activity
                or mode == 'blocked' and self.auth.speed_binding(state.parent) is None):
            return
        # One trial per round.
        # Every automatic candidate precedes every manually reserved node.
        index = self.cursor.get(role, 0) % len(pool)
        choice = pool[index]
        path = {key: self.selected[key] for key in roles}
        path[role] = choice
        phase = 'reserve' if choice in self.selected.get('backups', {}).get(role, []) else 'candidate'
        with ExitStack() as stack:
            if role == 'entry':
                stack.enter_context(trial(routing, settings, self.chain, nodes[choice]))
            elif role == 'identity_entry':
                # Identity is blocked, but the system still has a valid B
                # lease. Use the bounded preview slot for this entry alone.
                probe = routing.module(settings['exit_probe']['tool'], 'identity_preview')
                candidate = nodes[choice]
                addr = ipaddress.ip_address(candidate['server'])
                with routing.transition_locks(settings, blocking=False):
                    if routing.binding(settings) != record or not self.auth.lease_active(core_stamp=stamp[1]):
                        return
                    probe.preview_lease(settings, self.chain, True, False,
                                        [(addr.version, str(addr), 'tcp', candidate['port'])], stack)
            # Prove every dependent exit through its own entry.
            measure(path, affected, phase)
        self.cursor[role] = index + 1
        if clock() >= self.until:
            return self.defer(record, 'unobserved', role, retry=mode == 'blocked')
        if not all(samples.values()) or not all(self.matches(k, cities[k]) for k in roles):
            result = 'different' if all(samples.values()) else 'unavailable'
            if index + 1 == len(pool):
                # Recycling the guests discards the live reference. Give
                # transient candidate failures a second pass before doing so.
                return self.defer(record, result, role, retry=mode == 'blocked' and self.delay > 0)
            self.report(record, result, role)
            return
        request = dict(action='on', binding=public['binding'], **path)
        # Also bind the exact address(es) until the independent recheck in C.
        proof = dict(chain=self.selected, epoch=self.epoch, mode=mode, stamp=stamp,
                     at=clock(), until=self.until, reference=samples)
        self.report(record, 'matched', role)
        return record['routing_requested'], request, proof


def apply(control, mode, request, proof):
    # An inherited anonymous file keeps addresses out of argv, env and state files.
    with os.fdopen(os.memfd_create('chain-comparison'), 'wb') as stream:
        stream.write(json.dumps(proof).encode())
        stream.flush()
        fd = fcntl.fcntl(stream, fcntl.F_DUPFD_CLOEXEC, 32)
        try:
            subprocess.run([control, 'routing', mode], pass_fds=[fd], timeout=220,
                env=dict(os.environ, LF_CHAIN_REQUEST=json.dumps(request), LF_CHAIN_CHECK_FD=str(fd)),
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=True)
        finally:
            os.close(fd)


def run(settings, routing, control):
    watch = Watch(settings, routing)
    while True:
        time.sleep(4)
        try:
            change = watch.tick()
            if change:
                apply(control, *change)
        except BlockingIOError:
            continue
        except ERRORS as error:
            # Keep subprocess diagnostics and exception text private.
            trace = sys.exc_info()[2]
            while trace.tb_next:
                trace = trace.tb_next
            stage = (trace.tb_frame.f_code.co_name, trace.tb_lineno, type(error).__name__)
            del trace
            if stage != getattr(watch, 'last_error', None):
                print('chain observation unavailable', *stage, flush=True)
                watch.last_error = stage
