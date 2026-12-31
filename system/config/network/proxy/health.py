"""Bounded Mihomo health checks and recovery within managed proxy groups."""

import hashlib
from collections import Counter, OrderedDict
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from datetime import datetime
import errno
import importlib.util
import http.client
import ipaddress
import json
import os
from pathlib import Path
import re
import signal
import socket
import subprocess
import sys
import tempfile
import threading
import time
from urllib.parse import quote, urlencode, urlsplit

SNAPSHOT_TOOLS = {}
FAILED_DOH_SAMPLES = {'node-auth', 'session-unavailable'}
EXIT_ISSUES = ('unobserved', 'ipv4-unavailable', 'ipv6-unavailable', 'unknown-city', 'different', 'unavailable')
# Leave time for the selection trial, DNS answer and final config proof.
DNS_TRIAL_RESERVE = 8
SESSION_MIN_REMAINING = 2.5  # Includes the controller's 2.2s session deadline.
DNS_RECOVERY_BATCH = 8
DNS_SAMPLE_HEAD_START = 1.0
# A hedged candidate proves only its own HTTP route. Results for these layers
# replace the parent's values when the winning trial is merged back.
TARGET_DIAGNOSTICS = frozenset(('data_plane_ok', 'route_ok', 'delay_primary_ok', 'delay_fallback'))
MAX_CONNECTION_PROOFS = 64
MAX_ROUTE_LOG_RECORDS = 1024
MAX_ROUTE_LOG_LINE = 32 * 1024
ROUTE_LOG_READ = 128 * 1024
ROUTE_LOG_CHECKPOINT = 128
LOG_ROUTE = re.compile(r"\[TCP\] (\S+) --> (\S+)(?:\s|$)")


def failure_stage(detail):
    """Persist the failed step without addresses, node names or curl output."""
    for prefix, stage in (
        ('mixed HTTP request failed', 'mixed-request'),
        ('strict selection changed', 'selection-changed'),
        ('sampled sessions passed but HTTP targets', 'target-unavailable'),
        ('managed proxy path did not answer', 'leaf-unavailable'),
        ('sampled leaves rejected authentication', 'node-auth'),
        ('sampled leaves could not establish', 'session-unavailable'),
        ('managed validator did not resolve', 'validator-dns'),
        ('system resolver did not answer', 'application-dns'),
        ('remote path unavailable during an active Rules lease', 'remote-outage'),
        ('no exact-source-port route log', 'mixed-route-log'),
        ('mixed route proof unavailable', 'mixed-route-proof'),
        ('fake-IP TCP probe failed: timeout', 'tun-request-timeout'),
        ('fake-IP TCP probe failed: transport', 'tun-request-transport'),
        ('fake-IP TCP probe failed: unavailable', 'tun-request-unavailable'),
        ('fake-IP TCP probe failed: response', 'tun-request-response'),
        ('fake-IP TCP probe failed', 'tun-request'),
        ('fake-IP TCP probe for', 'tun-route-log'),
        ('TUN route proof unavailable', 'tun-route-proof'),
        ('recorded leaf no longer', 'selection'),
        ('controller reply unavailable', 'controller'),
        ('controller socket unavailable', 'controller'),
        ('managed DNS did not return', 'fake-ip-dns'),
        ('TUN DNS self-test', 'tun-dns'),
        ('real-address DNS self-test', 'real-address-dns'),
        ('WireGuard', 'ip-tunnel'),
        ('total probe deadline', 'deadline'),
        ('configuration changed', 'configuration'),
        ('managed TCP/UDP listener', 'listener'),
        ('listener observation unavailable', 'listener-observation'),
        ('authorized snapshot', 'snapshot'),
        ('cannot verify the authorized snapshot', 'snapshot')):
        if detail.startswith(prefix):
            return stage
    return 'unknown'


class ProbeFailure(Exception):
    def __init__(self, layer, detail):
        self.layer, self.detail = layer, detail
        super().__init__(detail)


def config_view(config):
    """Only invariant fields; never persist subscriptions, credentials or nodes."""
    view = {key: config.get(key) for key in (
        "mode", "routing-mark", "mixed-port", "port", "socks-port", "redir-port",
        "tproxy-port", "allow-lan", "bind-address", "ipv6", "log-level",
        "managed-policy")}
    tun = config.get("tun") or {}
    view["tun"] = {key: tun.get(key) for key in (
        "enable", "device", "stack", "auto-route", "auto-redirect", "strict-route",
        "dns-mode", "mtu", "iproute2-table-index", "iproute2-rule-index",
        "auto-redirect-input-mark", "auto-redirect-output-mark",
        "auto-redirect-iproute2-fallback-rule-index", "file-descriptor")}
    view["tun"]["stack"] = str(tun.get("stack", "")).lower()
    # `auto-redirect` is a bool tagged `omitempty` in the core's JSON, so a
    # disabled value disappears from the controller response instead of
    # appearing as `false`. Absence is the disabled state for this field.
    view["tun"]["auto-redirect"] = bool(tun.get("auto-redirect", False))
    for key in ("route-exclude-address", "inet6-address", "dns-hijack",
                "route-address-set", "route-exclude-address-set", "route-address",
                "include-interface", "exclude-interface", "include-uid", "exclude-uid",
                "include-uid-range", "exclude-uid-range"):
        view["tun"][key] = sorted(tun.get(key) or [])
    return view


def check_config(config, settings):
    view = config_view(config)
    if view["mode"] == "direct":
        raise ProbeFailure("direct-mode", "core mode is direct")
    if view["mode"] not in {"rule", "global"}:
        raise ProbeFailure("config", "unknown core mode")
    for key, expected in settings["expected"].items():
        if key == "tun":
            for field, value in expected.items():
                actual = view["tun"].get(field)
                if actual != value:
                    raise ProbeFailure(
                        "config",
                        f"tun.{field} differs from managed configuration (actual={actual!r}, expected={value!r})",
                    )
        elif view.get(key) != expected:
            raise ProbeFailure("config", f"{key} differs from managed configuration")
    digest_path = settings.get("digest_file")
    directory = settings.get("effective_directory")
    if directory and (settings.get("snapshot_required") or (digest_path and os.path.exists(digest_path))):
        try:
            path = settings['snapshot_tool']
            if path not in SNAPSHOT_TOOLS:
                spec = importlib.util.spec_from_file_location('snapshot_check', path)
                tool = importlib.util.module_from_spec(spec)
                spec.loader.exec_module(tool)
                SNAPSHOT_TOOLS[path] = tool
            # Only metadata/authority checks run in this process. A miss uses
            # the existing cancellable, time-bounded full-verification worker.
            SNAPSHOT_TOOLS[path].verify(directory, digest_path, settings['authorization_file'],
                                        fast=True, cached_only=True)
            return hashlib.sha256(json.dumps(view, sort_keys=True).encode()).hexdigest()
        except (OSError, ValueError, ImportError):
            pass
        try:
            result = subprocess.run([sys.executable, settings["snapshot_tool"], "verify", directory,
                                     digest_path, settings["authorization_file"], "--fast"],
                                    text=True, capture_output=True, timeout=3, check=False)
        except (OSError, subprocess.SubprocessError) as error:
            raise ProbeFailure("obs", f"cannot verify the authorized snapshot: {error}")
        if result.returncode:
            raise ProbeFailure("config", "authorized snapshot verification failed")
    return hashlib.sha256(json.dumps(view, sort_keys=True).encode()).hexdigest()


def effective_policy(text, proxies, route_class='proxy'):
    """Validate the connection's recorded leaf, never substitute a later `now`."""
    if route_class not in {'proxy', 'direct', 'reject'}:
        raise ProbeFailure('config', 'invalid approved probe route class')
    def group(item):
        return "all" in item or "now" in item

    candidates = []
    for outer, item in proxies.items():
        if not isinstance(item, dict):
            raise ProbeFailure("obs", "invalid policy graph")
        if text == outer and not group(item):
            candidates.append((outer, outer))
        prefix = outer + "["
        if group(item) and text.startswith(prefix) and text.endswith("]"):
            leaf = text[len(prefix):-1]
            if leaf in proxies and not group(proxies[leaf]):
                candidates.append((outer, leaf))
    # Match the full rendering against known names, including brackets inside
    # either name. Ambiguous renderings cannot establish which leaf was used.
    if len(candidates) != 1:
        raise ProbeFailure("obs", "connection policy is absent or ambiguous")
    outer, leaf = candidates[0]
    kind = str(proxies[leaf].get("type", "")).lower()
    direct = leaf.lower() in {'direct', 'compatible'} or kind in {'direct', 'compatible'}
    if route_class == 'direct' and not direct:
        raise ProbeFailure('route', 'probe did not use the approved direct policy')
    if (route_class == 'proxy' and direct) or leaf.lower() in {'reject', 'reject-drop', 'pass'} \
            or kind in {'reject', 'reject-drop', 'pass'} or route_class == 'reject':
        raise ProbeFailure("route", "probe selected a non-proxy policy")

    pending = [(outer, frozenset())]
    visits = 0
    while pending:
        name, seen = pending.pop()
        visits += 1
        if visits > 4096 or len(seen) >= 32 or name in seen or name not in proxies:
            raise ProbeFailure("obs", "cyclic, incomplete or oversized policy graph")
        if name == leaf:
            return outer, leaf
        item = proxies[name]
        selected = item.get("now")
        if selected:
            children = [selected]
        elif str(item.get("type", "")).lower() == "loadbalance":
            # LoadBalance chooses per connection and intentionally has no now.
            children = item.get("all") or []
        else:
            children = []
        pending.extend((child, seen | {name}) for child in children)
    raise ProbeFailure("obs", "recorded leaf no longer matches the current selection")


def flow_key(metadata):
    if not isinstance(metadata, dict) or metadata.get("network") != "tcp":
        return None
    host, source = metadata.get("host"), metadata.get("sourceIP")
    if not isinstance(host, str) or not isinstance(source, str):
        return None
    return host, str(metadata.get("destinationPort")), source, str(metadata.get("sourcePort"))


def log_record(line):
    try:
        payload = json.loads(line).get("payload", "")
    except (ValueError, AttributeError, RecursionError):
        return None
    match = LOG_ROUTE.search(payload) if isinstance(payload, str) else None
    if not match:
        return None
    source, _, sport = match[1].rpartition(":")
    host, _, dport = match[2].rpartition(":")
    if not (source and host and sport.isdigit() and dport.isdigit() and "using " in payload):
        return None
    return (host.strip("[]"), dport, source.strip("[]"), sport), payload.rsplit("using ", 1)[1].strip()


def route_line(contents, host, port, address='127.0.0.1', destination_port=None):
    result = None
    for line in contents.splitlines():
        if record := log_record(line):
            (target, dport, source, sport), policy = record
            if (target, source, sport) == (host, address, str(port)) and (
                    destination_port is None or dport == str(destination_port)):
                result = policy
    return result


class ConnectionObservation:
    """One live controller reader for the active requests in a health round."""

    def __init__(self):
        self.changed = threading.Condition()
        self.active = {}
        self.worker = None
        self.sequence = self.complete = 0

    def start(self, api, host, port, source):
        token = object()
        with self.changed:
            self.active[token] = dict(api=api, endpoint=(host, str(port)), source=source,
                                      start=time.time(), records={}, closing=False, overflow=False)
            if self.worker is None:
                self.worker = threading.Thread(target=self.poll, daemon=True)
                self.worker.start()
            self.changed.notify_all()
        return token

    def finish(self, token):
        with self.changed:
            watch = self.active[token]
            watch["closing"] = True
            self.changed.notify_all()
            # Keep an observation already in flight, without starting another
            # request after curl releases this connection.
            sequence = self.sequence
            complete = self.changed.wait_for(lambda: self.complete >= sequence, timeout=0.3)
            del self.active[token]
            self.changed.notify_all()
        return None if watch["overflow"] or not complete else list(watch["records"].values())

    def poll(self):
        while True:
            with self.changed:
                active = next((watch for watch in self.active.values() if not watch["closing"]), None)
                if active is None:
                    self.worker = None
                    return
                self.sequence += 1
            try:
                value = active["api"]('/connections', 0.25)
            except (ProbeFailure, OSError, ValueError, KeyError, TypeError, AttributeError, RecursionError):
                value = {}
            with self.changed:
                try:
                    self.index(value)
                finally:
                    self.complete = self.sequence
                    self.changed.notify_all()
                self.changed.wait_for(lambda: not any(not watch["closing"] for watch in self.active.values()),
                                      timeout=0.05)

    def index(self, value):
        rows = value.get("connections") if isinstance(value, dict) else None
        if not isinstance(rows, list):
            return
        targets = {}
        observed = time.time()
        for watch in self.active.values():
            targets.setdefault(watch["endpoint"], []).append(watch)
        for item in rows:
            metadata = item.get("metadata") if isinstance(item, dict) else None
            if not isinstance(metadata, dict) or not isinstance(item.get("id"), str):
                continue
            key = flow_key(metadata)
            if key is None or key[:2] not in targets:
                continue
            try:
                stamp = datetime.fromisoformat(item["start"].replace("Z", "+00:00"))
                if stamp.tzinfo is None:
                    continue
                started = stamp.timestamp()
            except (OSError, ValueError, OverflowError, KeyError, TypeError, AttributeError):
                continue
            policy = connection_policy(item)
            if policy is None or len(policy) > MAX_ROUTE_LOG_LINE:
                continue
            chains = item["chains"]
            record = dict(metadata=dict(zip(("host", "destinationPort", "sourceIP", "sourcePort"), key),
                                        network="tcp"), chains=[chains[0], chains[-1]] if len(chains) > 1 else chains,
                          rule=item["rule"][:256], rulePayload=item["rulePayload"][:256])
            for watch in targets[key[:2]]:
                if not watch["start"] <= started <= observed or watch["source"] not in (None, key[2]):
                    continue
                records = watch["records"]
                proof = (key, policy)
                if proof not in records and len(records) == MAX_CONNECTION_PROOFS:
                    watch["overflow"] = True
                else:
                    records[proof] = record


def connection_policy(item):
    chains = item.get('chains')
    if (not isinstance(chains, list) or not chains or len(chains) > 32
            or not all(isinstance(name, str) and 0 < len(name) <= 4096 for name in chains)
            or not isinstance(item.get('rule'), str) or not isinstance(item.get('rulePayload'), str)):
        return None
    return chains[0] if len(chains) == 1 else chains[-1] + '[' + chains[0] + ']'


class RouteLog:
    """Read each log byte once, with a small checkpoint for copy-truncate."""

    def __init__(self):
        self.lock = threading.Lock()
        self.targets = set()
        self.generation = 0
        self.reset()

    def reset(self, identity=None):
        self.identity = identity
        self.generation += 1
        self.stamp = None
        self.offset = 0
        self.checkpoint = b""
        self.partial = b""
        self.trailing = None
        self.oversized = False
        self.records = OrderedDict()
        self.evicted_until = -1

    def position(self, path, stream):
        info = os.fstat(stream.fileno())
        identity = path, info.st_dev, info.st_ino
        stamp = info.st_size, info.st_mtime_ns, info.st_ctime_ns
        if self.identity != identity or info.st_size < self.offset:
            self.reset(identity)
        elif stamp != self.stamp and self.checkpoint:
            stream.seek(self.offset - len(self.checkpoint))
            if stream.read(len(self.checkpoint)) != self.checkpoint:
                self.reset(identity)
        self.stamp = stamp
        return info.st_size

    def follow(self, endpoint):
        if endpoint not in self.targets and len(self.targets) == MAX_CONNECTION_PROOFS:
            raise ProbeFailure("obs", "too many route log targets in one probe round")
        self.targets.add(endpoint)

    def mark(self, path, host, port):
        if path is None:
            return None
        with self.lock:
            first = not self.targets
            self.follow((host, str(port)))
            try:
                with path.open("rb", buffering=0) as stream:
                    size = self.position(path, stream)
                    if first and size:
                        # The first request cannot use older lines.
                        stream.seek(max(0, size - ROUTE_LOG_CHECKPOINT))
                        self.checkpoint = stream.read(ROUTE_LOG_CHECKPOINT)
                        self.offset = size
                    return self.generation, size
            except OSError:
                self.reset()
                return self.generation, 0

    def append(self, data):
        base = self.offset - len(self.partial)
        self.offset += len(data)
        self.checkpoint = (self.checkpoint + data)[-ROUTE_LOG_CHECKPOINT:]
        *lines, self.partial = (self.partial + data).split(b"\n")
        for line in lines:
            if not self.oversized and len(line) <= MAX_ROUTE_LOG_LINE and (record := log_record(line)):
                if record[0][:2] in self.targets:
                    self.records[record] = base
                    self.records.move_to_end(record)
                    if len(self.records) > MAX_ROUTE_LOG_RECORDS:
                        _, self.evicted_until = self.records.popitem(last=False)
            base += len(line) + 1
            self.oversized = False
        if len(self.partial) > MAX_ROUTE_LOG_LINE:
            self.partial = b""
            self.oversized = True
        self.trailing = log_record(self.partial) if self.partial and not self.oversized else None

    def evidence(self, path, key, start):
        with self.lock:
            self.follow(key[:2])
            try:
                with path.open("rb", buffering=0) as stream:
                    size = self.position(path, stream)
                    if size > self.offset:
                        stream.seek(self.offset)
                        self.append(stream.read(min(ROUTE_LOG_READ, size - self.offset)))
            except OSError:
                self.reset()
                return [], True
            if start is not None and start[0] != self.generation:
                return [], True  # The new file cannot establish the earlier request's start.
            minimum = start[1] if start is not None else 0
            complete = self.offset >= size and self.evicted_until < minimum
            evidence = [policy for (flow, policy), offset in self.records.items()
                        if flow == key and offset >= minimum]
            if (self.trailing and self.offset - len(self.partial) >= minimum
                    and self.trailing[0] == key and self.trailing[1] not in evidence):
                evidence.append(self.trailing[1])
            return evidence, complete


class Probe:
    def __init__(self, settings, clock=time.monotonic, *, observations=None):
        self.settings, self.clock = settings, clock
        self.start = clock()
        self.deadline = self.start + settings["budget_seconds"]
        self.connections, self.route_log = observations if observations is not None else (ConnectionObservation(), RouteLog())
        self.timings = {}
        self.target_slots = 1
        self.fake_ips = {}
        self.fake_ip_failures = {}
        self.dns_workers = threading.local()
        self.diagnostics = dict.fromkeys(('data_plane_ok', 'dns_ok', 'tun_ok', 'route_ok',
                                         'config_ok', 'listener_ok'))
        self.route_sources = {}
        self.exit_identities = {}
        self.routing = {}
        self.core_mode = 'unknown'
        self.tun_name = None
        self.tun_attempts = []
        self.sessions = {}
        self.session_ms = {}
        self.session_reasons = {}
        self.dns_batch = None
        self.prior_http_failure = False
        self.remote_auth_rejected = False
        self.remote_cursor = 0
        self.dns_transport_leaf = None
        self.failure_stages = []
        self.snapshot = None

    def note_failure(self, stage):
        if stage != 'unknown' and (not self.failure_stages or self.failure_stages[-1] != stage):
            self.failure_stages.append(stage)

    def dns_leaf(self, name):
        self.diagnostics['dns_leaf'] = hashlib.sha256(name.encode()).hexdigest()[:12]
        observed = self.sessions.get(name)
        self.diagnostics['dns_leaf_session'] = observed or 'unmeasured'

    def remaining(self, maximum):
        remaining = min(maximum, self.deadline - self.clock())
        if remaining <= 0:
            raise ProbeFailure("obs", "total probe deadline exhausted")
        return remaining

    def command(self, argv, maximum=2.5):
        duration = self.remaining(maximum)
        cancelled = getattr(self.dns_workers, 'cancelled', None)
        if cancelled is not None:
            # Cancel losing probes without waiting for their command deadlines.
            try:
                with subprocess.Popen(argv, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True) as child:
                    deadline = self.clock() + duration
                    while not cancelled.is_set() and self.clock() < deadline:
                        try:
                            stdout, _ = child.communicate(timeout=min(0.05, max(0.001, deadline - self.clock())))
                            return stdout if child.returncode == 0 else ""
                        except subprocess.TimeoutExpired:
                            pass
                    child.kill()
            except OSError:
                pass
            return ""
        self.last_error = ""
        try:
            result = subprocess.run(argv, capture_output=True, text=True,
                                    timeout=duration, check=False)
            if result.returncode == 0:
                return result.stdout
            self.last_error = 'timeout' if result.returncode == 28 else 'transport'
            return ""
        except (OSError, subprocess.TimeoutExpired) as error:
            self.last_error = 'timeout' if isinstance(error, subprocess.TimeoutExpired) else 'unavailable'
            return ""

    def api(self, path, maximum=1.0, *, body=None, cleanup=False):
        duration = maximum if cleanup else self.remaining(maximum)
        connection = http.client.HTTPConnection("localhost", timeout=duration)
        timer = None
        expired = threading.Event()
        try:
            connection.sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            connection.sock.settimeout(duration)
            connection.sock.connect(self.settings["socket"])
            transport = connection.sock
            def expire():
                expired.set()
                try:
                    transport.shutdown(socket.SHUT_RDWR)
                except OSError:
                    pass
            timer = threading.Timer(duration if cleanup else self.remaining(duration), expire)
            timer.daemon = True
            timer.start()
            if body is None:
                connection.request("GET", path)
            else:
                connection.request("PUT", path, json.dumps(body), {'Content-Type': 'application/json'})
            response = connection.getresponse()
            value = response.read(8 * 1024 * 1024 + 1)
            if len(value) > 8 * 1024 * 1024:
                raise ValueError("controller response too large")
            if response.status == 409 and body is not None:
                raise ProbeFailure('obs', 'recorded leaf no longer matches the selector generation')
            if response.status != 200:
                raise ValueError('controller request failed')
            return json.loads(value)
        except (OSError, ValueError, http.client.HTTPException) as error:
            if expired.is_set():
                raise ProbeFailure('obs', 'controller reply unavailable before deadline') from None
            if isinstance(error, http.client.RemoteDisconnected) or getattr(error, "errno", None) in (
                    errno.ENOENT, errno.ECONNREFUSED, errno.ECONNRESET, errno.EPIPE):
                raise ProbeFailure('controller-unavailable', 'controller socket unavailable') from None
            raise ProbeFailure("obs", "controller reply unavailable or invalid") from None
        finally:
            if timer is not None:
                timer.cancel()
            connection.close()

    def initial_config(self, fast):
        deadline = self.clock() + self.remaining(2.0)
        while True:
            try:
                return self.api('/configs')
            except ProbeFailure as error:
                wait = min(0.15, deadline - self.clock())
                if fast or error.layer != 'controller-unavailable' or wait <= 0:
                    raise
                time.sleep(wait)

    def selector(self, group):
        if self.routing.get('routing_requested') == 'proxy-only' or self.routing.get('egress_requested'):
            return None, []
        if self.settings.get('dns_leaf_group'):
            record = self.api('/proxies/' + quote(group, safe=''))
        else:
            record = self.api('/proxies').get('proxies', {}).get(group, {})
        members, current = record.get('all'), record.get('now')
        if (record.get('type') != 'Selector' or not isinstance(members, list)
                or not all(isinstance(name, str) for name in members) or current not in members):
            return None, []
        index = members.index(current)
        return current, list(dict.fromkeys(members[index + 1:] + members[:index]))

    def leaf_candidates(self, url):
        current, members = self.selector('lf-remote')
        if current and self.settings.get('session_urls'):
            batch = self.sample_leaf_batch('remote', current, members)
            self.remote_auth_rejected = all(self.sessions.get(leaf) == 'node-auth' for leaf in [current, *members])
            # A working DNS transport is also a useful application candidate.
            members = list(dict.fromkeys([*([self.dns_transport_leaf] if self.dns_transport_leaf in members else []),
                                          *batch, *members]))
        if self.settings.get('session_urls') or self.sessions or self.dns_transport_leaf in members:
            def rank(name):
                outcome = self.sessions.get(name)
                if outcome == 'ok' or (outcome is None and name == self.dns_transport_leaf):
                    return 0
                return 2 if outcome == 'node-auth' else 1
            return sorted(members, key=rank)[:4]
        if not members or len(members) > 4 or self.deadline - self.clock() < 4:
            # A group delay contacts every member, including the current leaf.
            return members[:4]
        path = '/group/lf-remote/delay?url=' + quote(url, safe='') + '&timeout=1200'
        try:
            delays = self.api(path, 1.8)
        except ProbeFailure as error:
            if error.layer != 'obs':
                raise
            return members
        if not isinstance(delays, dict):
            return members
        return sorted(members, key=lambda name: delays[name] if type(delays.get(name)) is int
                      and delays[name] > 0 else float('inf'))

    def selection_binding(self, group, current):
        path = '/proxies/' + quote(group, safe='') + '/selection'
        observed = self.api(path)
        if observed.get('now') != current or not isinstance(observed.get('token'), str):
            raise ProbeFailure('obs', 'recorded leaf no longer matches the selector generation')
        return {'path': path, 'token': observed['token']}

    def try_leaf(self, binding, name, check):
        trial = self.api(binding['path'], body=dict(action='trial', token=binding['token'], name=name))
        committed = False
        try:
            result = check()
            if result:
                confirmed = self.api(binding['path'], body=dict(action='commit', token=trial['token']))
                binding['token'] = confirmed['token']
                committed = True
            return result
        finally:
            if not committed:
                # Even a killed probe cannot leave its trial in place. Mihomo
                # also owns the rollback timer if this request cannot arrive.
                try:
                    reverted = self.api(binding['path'], 0.45, body=dict(action='rollback', token=trial['token']),
                                        cleanup=True)
                    binding['token'] = reverted['token']
                except ProbeFailure:
                    binding['token'] = ''

    def timed(self, name, callback):
        start = self.clock()
        try:
            return callback()
        finally:
            self.timings[name] = round((self.clock() - start) * 1000)

    def request(self, argv, maximum, host, port, *, source=None):
        """Retain bounded live records while curl still owns its connection."""
        token = self.connections.start(self.api, host, port, source)
        try:
            output = self.command(argv, maximum)
        finally:
            records = self.connections.finish(token)
        return output, records

    def prove_route(self, log_path, host, port, address, records, stage, route_class='proxy', destination_port=80,
                    *, log_start=None):
        until = self.clock() + self.remaining(2.5)
        cancelled = getattr(self.dns_workers, 'cancelled', None)
        exact = (host, str(destination_port), address, str(port))
        live = {policy for item in records or () if flow_key(item.get('metadata') or {}) == exact
                and (policy := connection_policy(item))}
        unavailable = f'{stage} route proof unavailable for the exact source and target'
        while True:
            if cancelled is not None and cancelled.is_set():
                raise ProbeFailure('interrupted', 'unused probe cancelled')
            logs, complete = self.route_log.evidence(log_path, exact, log_start) if log_path else ([], True)
            if logs or live:
                proxies = self.api('/proxies').get('proxies', {})
                # A forbidden or conflicting exact-flow observation cannot authorize B.
                leaves = {}
                errors = []
                for source, text in ([('log', policy) for policy in logs] +
                                     [('connections', policy) for policy in sorted(live)]):
                    try:
                        _, leaf = effective_policy(text, proxies, route_class)
                        leaves.setdefault(leaf, source)
                    except ProbeFailure as error:
                        if error.layer == 'route':
                            raise
                        errors.append(error)
                if len(leaves) > 1 or leaves and errors:
                    raise ProbeFailure('route', unavailable + ' because observations disagree')
                if leaves and complete and records is not None:
                    leaf, source = next(iter(leaves.items()))
                    self.exit_identities[stage] = hashlib.sha256(leaf.encode()).hexdigest()
                    self.route_sources[stage] = source
                    return
                if errors:
                    raise errors[-1]
            if records is None:
                raise ProbeFailure('obs', unavailable)
            remaining = until - self.clock()
            if remaining <= 0:
                raise ProbeFailure('obs', unavailable)
            time.sleep(min(0.05, remaining))

    def tun_test(self, log_path=None):
        if not self.settings["require_tun"]:
            return
        self.diagnostics['tun_ok'] = False
        self.tun_name = self.application_dns(lambda name: self.tun_target(name, log_path))
        self.diagnostics['tun_ok'] = True

    def fake_ip(self, name):
        if name in self.fake_ips:
            return self.fake_ips[name]
        if name in self.fake_ip_failures:
            raise self.fake_ip_failures[name]
        dig = self.settings['dig']
        timeout = self.settings.get("dns_timeout_seconds", 3)
        network = ipaddress.ip_network(self.settings["fake_ip_net"], strict=False)
        cancelled = getattr(self.dns_workers, 'cancelled', None)
        for _ in range(2):
            if cancelled is not None and cancelled.is_set():
                raise ProbeFailure('interrupted', 'unused DNS candidate cancelled')
            try:
                answer = self.command([dig, f"+time={int(timeout)}", "+tries=1", "+short", "@127.0.0.1",
                                       "-p", str(self.settings["dns_port"]), name, "A"], timeout)
            except ProbeFailure as error:
                if error.layer != 'obs':
                    raise
                break
            for line in answer.splitlines():
                try:
                    address = ipaddress.ip_address(line.strip())
                except ValueError:
                    continue
                if address in network:
                    self.fake_ips[name] = str(address)
                    return str(address)
        error = ProbeFailure("dns", "managed DNS did not return a fake IP")
        self.fake_ip_failures[name] = error
        raise error

    def application_dns(self, check=None):
        if not self.settings.get('require_tun'):
            return
        self.diagnostics['dns_ok'] = False
        failures = []
        names = list(dict.fromkeys(self.settings.get('tun_probe_names', [self.settings['tun_probe_name']])))
        cancelled = threading.Event()

        def lookup(name):
            self.dns_workers.cancelled = cancelled
            self.fake_ip(name)

        with ThreadPoolExecutor(max_workers=min(4, len(names))) as workers:
            pending = {workers.submit(lookup, name): name for name in names}
            try:
                while pending:
                    started = self.clock()
                    done, _ = wait(pending, timeout=self.remaining(30), return_when=FIRST_COMPLETED)
                    self.timings['application_dns'] = self.timings.get('application_dns', 0) + round(
                        (self.clock() - started) * 1000)
                    if not done:
                        raise ProbeFailure('obs', 'total probe deadline exhausted')
                    for future in sorted(done, key=lambda item: names.index(pending[item])):
                        name = pending.pop(future)
                        try:
                            future.result()
                            if check is not None:
                                check(name)
                            return name
                        except ProbeFailure as error:
                            if error.layer in {'config', 'route', 'interrupted'}:
                                raise
                            failures.append(error)
            finally:
                cancelled.set()
                for future in pending:
                    future.cancel()
        raise next((error for error in failures if error.layer == 'dns'), failures[-1])

    def tun_target(self, name, log_path, *, url=None):
        diagnostic = url is not None
        # Keep the independent fake-IP flow, but use the configured HTTPS
        # resource instead of assuming HEAD / on port 80 is a health check.
        if not diagnostic:
            # The blocked policy permits root fake-IP HTTP(S) on 80/443.
            url = next((target for target in self.settings.get('urls', ())
                        if target.startswith('https://') and (endpoint := urlsplit(target)).hostname == name
                        and endpoint.port in (None, 443)),
                       f'http://{name}/')
        parsed = urlsplit(url)
        registered = not diagnostic and parsed.scheme == 'https'
        port = parsed.port or (443 if parsed.scheme == 'https' else 80)
        fake_ip = self.fake_ip(name)
        dig = self.settings['dig']
        timeout = self.settings.get("dns_timeout_seconds", 3)
        answered = False
        for _ in range(2):
            try:
                answer = self.command([dig, f"+time={int(timeout)}", "+tries=1", "+short", "@" + fake_ip,
                                       "-p", "53", name, "A"], timeout)
            except ProbeFailure as error:
                if error.layer != 'obs':
                    raise
                break
            if any(line.strip() == fake_ip for line in answer.splitlines()):
                answered = True
                break
        if not answered:
            raise ProbeFailure("dns", "TUN DNS self-test did not answer")
        if not diagnostic:
            self.diagnostics['dns_ok'] = True
        # A root fake-IP TCP flow is excluded from gost's REDIRECT. It exercises
        # the core's effective TUN/auto-redirect data path as well as DNS hijack.
        # Let the kernel allocate a fresh ephemeral port. A small, repeatedly
        # scanned range reuses ports across different fake-IP candidates; their
        # redirects share one endpoint and conntrack can then rewrite a port.
        log_start = self.route_log.mark(log_path, name, port)
        # Keep the first attempt short. A second endpoint on a two-hop
        # route may need the normal HTTP budget. Reserve time for proof and
        # keep the round deadline and lease expiry independent of this retry.
        limit = 2.5
        if (not diagnostic and self.routing.get('chain') and self.tun_attempts
                and self.tun_attempts[-1]['result'] == 'timeout'):
            limit = max(limit, min(5, self.settings['request_timeout_seconds'], self.deadline - self.clock() - 3))
        method = [] if registered else ['--head']
        output, records = self.timed('tun_http', lambda: self.request([self.settings["curl"], "--noproxy", "*", *method, "-sS",
                               "-o", "/dev/null", "--max-time", str(limit), "--max-filesize", "1048576",
                               "--resolve", f"{name}:{port}:{fake_ip}",
                               "-w", "%{http_code} %{local_port} %{local_ip}", url], limit + .2, name, port))
        if not diagnostic:
            names = self.settings.get('tun_probe_names', [])
            self.tun_attempts.append(dict(target=names.index(name) + 1 if name in names else 1,
                                          ms=self.timings['tun_http'], result='response'))
        fields = output.split()
        accepted = {"200", "204"} if registered else {"200", "204", "301", "302", "307", "308"}
        if len(fields) != 3 or fields[0] not in accepted \
                or not fields[1].isdigit():
            cause = getattr(self, 'last_error', '') or 'response'
            if not diagnostic:
                self.tun_attempts[-1]['result'] = cause
                if fields and re.fullmatch('[1-5][0-9]{2}', fields[0]):
                    self.tun_attempts[-1]['status'] = int(fields[0])
            raise ProbeFailure('obs', f'fake-IP TCP probe failed: {cause}')
        if not diagnostic:
            self.tun_attempts[-1]['result'] = 'ok'
        self.timed('domestic_route' if diagnostic else 'tun_route',
                   lambda: self.prove_route(log_path, name, fields[1], fields[2], records,
                          'domestic' if diagnostic else 'TUN',
                          'direct' if diagnostic else self.settings.get('tun_route_classes', {}).get(name, 'proxy'),
                          destination_port=port, log_start=log_start))

    def target(self, url, log_path, maximum=None):
        parsed = urlsplit(url)
        host = parsed.hostname
        if not host:
            raise ProbeFailure("config", "invalid health target URL")
        # Fresh source ports disambiguate the log from other local applications.
        if maximum is None:
            maximum = self.settings['request_timeout_seconds']
            if self.settings.get('session_urls'):
                # The reserve already covers DNS and the TUN proof.
                http_slots = max(1, self.target_slots - int(self.settings.get('require_tun', False)))
                maximum = min(maximum, max(1, (self.deadline - self.clock() - 8) / http_slots))
        timeout = self.remaining(min(maximum, self.remaining(30) / self.target_slots))
        if self.diagnostics['data_plane_ok'] is None:
            self.diagnostics['data_plane_ok'] = False
        self.diagnostics['route_ok'] = False
        port = parsed.port or (443 if parsed.scheme == 'https' else 80)
        source = self.settings.get('source_address', '127.0.0.1')
        log_start = self.route_log.mark(log_path, host, port)
        output, records = self.timed('mixed_http', lambda: self.request([self.settings["curl"], "-sS", "-o", "/dev/null", "-w",
                               "%{http_code} %{local_port}", "--max-time", str(timeout),
                               "--noproxy", "", "--local-port", "15010-15090",
                               "--interface", source, "-x",
                               f"http://127.0.0.1:{self.settings['mixed_port']}", url], timeout + 0.2,
                                      host, port, source=source))
        cancelled = getattr(self.dns_workers, 'cancelled', None)
        if cancelled is not None and cancelled.is_set():
            raise ProbeFailure('interrupted', 'unused probe cancelled')
        fields = output.split()
        if len(fields) != 2 or fields[0] not in {"200", "204"} or not fields[1].isdigit():
            raise ProbeFailure("obs", "mixed HTTP request failed")
        self.diagnostics['data_plane_ok'] = True
        self.timed('mixed_route', lambda: self.prove_route(log_path, host, fields[1], source, records, 'mixed',
                                                         destination_port=port, log_start=log_start))
        self.diagnostics['route_ok'] = True
        if url == self.settings.get('delay_primary'):
            self.diagnostics['delay_primary_ok'] = True
            self.diagnostics.pop('delay_fallback', None)

    def routing_binding(self):
        if not self.settings.get('routing_state'):
            return {}
        value = json.loads(Path(self.settings['routing_state']).read_text())
        if value.get('isolation_backend') != 'microvm' \
                or value.get('routing_requested') != self.settings['routing_mode'] \
                or value.get('routing_phase') not in ('verifying', 'ready') \
                or value.get('routing_policy_digest') != self.settings['expected']['managed-policy'] \
                or type(value.get('routing_epoch')) is not int or value['routing_epoch'] < 1 \
                or value.get('boot_id') != (Path(self.settings['runtime']) / 'boot-id').read_text().strip():
            raise ProbeFailure('config', 'routing policy or transaction differs')
        keys = ['isolation_backend', 'routing_requested', 'routing_epoch', 'routing_policy_digest']
        if (value['routing_requested'] == 'proxy-only' or value.get('chain')) and 'egress_epoch' in value:
            manifest = json.loads((Path(self.settings['effective_directory']) / 'source-manifest.json').read_text())
            if not re.fullmatch('[a-f0-9]{64}', str(value.get('egress_requested'))) \
                    or manifest.get('egress_id') != value['egress_requested']:
                raise ProbeFailure('config', 'egress snapshot differs from selected leaf')
            keys += ['egress_requested', 'egress_epoch']
        if value.get('chain'):
            manifest = json.loads((Path(self.settings['effective_directory']) / 'source-manifest.json').read_text())
            if manifest.get('chain') != value['chain']:
                raise ProbeFailure('config', 'chain snapshot differs')
            spec = importlib.util.spec_from_file_location('proxy_authorization', self.settings['authorization_module'])
            auth = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(auth)
            try:
                value['entry_stamp'] = auth.entry_stamp()
            except (ValueError, OSError) as error:
                raise ProbeFailure('listener', 'entry service unavailable') from error
            keys += ['chain', 'entry_stamp']
        return {key: value[key] for key in keys}

    def real_dns(self):
        port = self.settings.get('real_dns_port')
        if not port:
            return
        self.diagnostics['real_dns_ok'] = False
        fake = ipaddress.ip_network(self.settings['fake_ip_net'])
        for name in ([self.tun_name] if self.tun_name else list(self.fake_ips)):
            timeout = self.settings.get('dns_timeout_seconds', 3)
            for _ in range(2):
                try:
                    output = self.command([self.settings['dig'], f'+time={timeout}', '+tries=1', '+short',
                                           '@127.0.0.1', '-p', str(port), name, 'A'], timeout)
                except ProbeFailure as error:
                    if error.layer == 'interrupted':
                        raise
                    break
                addresses = []
                for line in output.splitlines():
                    try:
                        addresses.append(ipaddress.ip_address(line.strip()))
                    except ValueError:
                        pass
                if addresses and all(address not in fake and not (address.is_loopback or address.is_link_local
                        or address.is_multicast or address.is_unspecified) for address in addresses):
                    self.diagnostics['real_dns_ok'] = True
                    return
        raise ProbeFailure('dns', 'real-address DNS self-test did not answer')

    def ip_tunnel(self, fast):
        settings = self.settings.get('ip_tunnel')
        if not settings:
            return
        self.diagnostics['ip_tunnel_ok'] = False
        try:
            completed = subprocess.run([sys.executable, settings['module'], 'verify' if fast else 'probe'],
                                       input=json.dumps(settings), text=True, capture_output=True,
                                       timeout=self.remaining(5), check=True)
            outcome = json.loads(completed.stdout)
        except subprocess.TimeoutExpired:
            outcome = {'stage': 'deadline'}
        except (OSError, ValueError, subprocess.SubprocessError):
            outcome = {'stage': 'unavailable'}
        self.diagnostics['ip_tunnel'] = outcome
        if outcome['stage'] != ('path-verified' if fast else 'echo-verified'):
            raise ProbeFailure('tun', 'WireGuard path proof failed')
        self.diagnostics['ip_tunnel_ok'] = True

    def attempt_targets(self, log_path):
        delay = self.settings.get('mixed_hedge_seconds')
        if delay and len(self.settings['urls']) == 2 and self.deadline - self.clock() > 9 + delay:
            return self.hedged_targets(log_path, delay)
        failures = []
        primary = self.settings.get('delay_primary')
        failed_primary = False
        for number, url in enumerate(self.settings["urls"]):
            self.last_target = url
            self.target_slots = len(self.settings['urls']) - number + int(self.settings.get('require_tun', False))
            try:
                self.timed(f"target_{number}", lambda: self.target(url, log_path))
                if url == primary:
                    self.diagnostics['delay_primary_ok'] = True
                elif failed_primary and url == self.settings.get('delay_fallback'):
                    self.diagnostics['delay_fallback'] = hashlib.sha256((primary + '\n' + url).encode()).hexdigest()
                return True
            except ProbeFailure as error:
                if error.layer in {"route", "config", "interrupted"}:
                    raise
                if url == primary and failure_stage(error.detail) == 'mixed-request':
                    failed_primary = True
                    self.diagnostics['delay_primary_ok'] = False
                self.note_failure(failure_stage(error.detail))
                failures.append(error)
        raise failures[-1]

    def hedged_targets(self, log_path, delay):
        urls = self.settings['urls']
        cancel = threading.Event()
        finish_by = self.deadline - 8
        results = {}
        winner = None

        def attempt(index):
            # Each trial keeps its own proof while sharing reads for this round.
            trial = Probe(self.settings, clock=self.clock, observations=(self.connections, self.route_log))
            trial.deadline = finish_by
            trial.dns_workers.cancelled = cancel
            # The trial never measures the layers that the parent already
            # verified, such as listeners and configuration. Carry them over so
            # merging the trial cannot replace them with unset defaults.
            trial.diagnostics.update({key: value for key, value in self.diagnostics.items()
                                      if key not in TARGET_DIAGNOSTICS})
            error = None
            try:
                trial.target(urls[index], log_path, maximum=self.settings['request_timeout_seconds'])
            except ProbeFailure as failure:
                error = failure
            return trial, error

        terminal = {'config', 'route', 'interrupted'}
        with ThreadPoolExecutor(max_workers=2) as workers:
            futures = {workers.submit(attempt, 0): 0}
            try:
                done, _ = wait(futures, timeout=delay, return_when=FIRST_COMPLETED)
                primary = next(iter(done)).result() if done else None
                if primary is None or (primary[1] is not None and primary[1].layer not in terminal):
                    futures[workers.submit(attempt, 1)] = 1
                pending = set(futures)
                while pending:
                    done, pending = wait(pending, return_when=FIRST_COMPLETED)
                    for future in sorted(done, key=futures.get):
                        index = futures[future]
                        results[index] = trial, error = future.result()
                        self.timings[f'target_{index}'] = round((trial.clock() - trial.start) * 1000)
                        if error is not None and error.layer in terminal:
                            raise error
                        if error is None and winner is None:
                            winner = index
                    if winner is not None:
                        break
            finally:
                cancel.set()

        # A completed observation of a forbidden route wins even if the other
        # request passed. Ignore the cancellation of an unused request.
        for future, index in futures.items():
            if index not in results:
                trial, error = future.result()
                if error is not None and error.layer in {'config', 'route'}:
                    raise error
                if error is None or error.layer != 'interrupted':
                    results[index] = trial, error
        selected = winner if winner is not None else max(results)
        trial, error = results[selected]
        self.last_target = urls[selected]
        self.timings.update(trial.timings)
        self.diagnostics.update(trial.diagnostics)
        self.route_sources.update(trial.route_sources)
        self.exit_identities.update(trial.exit_identities)
        primary = self.settings.get('delay_primary')
        for index, (_, failure) in sorted(results.items()):
            if failure is None:
                continue
            stage = failure_stage(failure.detail)
            self.note_failure(stage)
            if urls[index] == primary and stage == 'mixed-request':
                self.diagnostics['delay_primary_ok'] = False
        if error is not None:
            raise error
        if self.diagnostics.get('delay_primary_ok') is False and urls[selected] == self.settings.get('delay_fallback'):
            self.diagnostics['delay_fallback'] = hashlib.sha256((primary + '\n' + urls[selected]).encode()).hexdigest()
        return True

    def rotate_leaf(self, log_path, url, dns_name=None):
        """Repair the DNS leaf without moving the selected application exit.

        The application selector is user-controlled. A dead exit must fail
        closed instead of silently changing the public egress IP.
        """
        current, members = self.selector('lf-remote')
        if not members:
            self.remote_auth_rejected = bool(current and self.sessions.get(current) == 'node-auth')
            return False
        if not dns_name:
            return False
        urls = list(dict.fromkeys([url, *self.settings['urls']]))
        dns_leaf, dns_alternatives = self.selector('lf-dns') if dns_name and self.settings.get('dns_leaf_group') else (None, [])
        dns = self.selection_binding('lf-dns', dns_leaf) if dns_alternatives else None

        def prove_http(candidate=None):
            limit = min(self.deadline - 1, self.clock() + 2.5)
            self.target_slots = 1
            for target in urls:
                remaining = limit - self.clock()
                if remaining <= 0.5:
                    break
                try:
                    self.target(target, log_path, maximum=remaining)
                    return candidate is None or self.exit_identities.get('mixed') == hashlib.sha256(
                        candidate.encode()).hexdigest()
                except ProbeFailure as error:
                    if failure_stage(error.detail) != 'mixed-request':
                        raise
            return False

        for name in self.leaf_candidates(url):
            if self.deadline - self.clock() <= 2:
                break
            if self.sessions.get(name) == 'node-auth':
                continue
            if dns_name is None:
                break
            # Repair the independent DNS path while the application
            # selector still points at its original leaf.
            if (name not in dns_alternatives or not dns or not dns['token']
                    or self.sessions.get(dns_leaf) in FAILED_DOH_SAMPLES and self.sessions.get(name) != 'ok'
                    or not self.try_leaf(dns, name, lambda: self.dns_answer(dns_name))):
                continue
            dns_name = None
            self.dns_transport_leaf = name
            self.dns_leaf(name)
            self.diagnostics['dns_leaf_rotated'] = True
            self.diagnostics['managed_dns_ok'] = True
            self.fake_ip_failures.clear()
            # DNS can restore the original application's full route.
            if prove_http():
                return True
        return False

    def blocked_rules(self):
        if (self.routing.get('routing_requested') != 'rules' or self.routing.get('egress_requested') or self.routing.get('chain')
                or not self.snapshot or self.core_mode != 'rule'):
            return False
        runtime = Path(self.settings['runtime'])
        try:
            return ((runtime / 'status').read_text().strip() == 'blocked'
                    and (runtime / 'intent').read_text().strip() == 'proxy'
                    and (runtime / 'authorized-config').read_text().strip() == self.snapshot
                    and not (runtime.parent / 'dns-policy/sleeping').exists()
                    and not (runtime.parent / 'netsec/failed').exists())
        except OSError:
            return False

    def blocked_selection(self):
        """Bind a failed mixed round to the strict selector before sending traffic."""
        if (not self.settings.get('recover_strict_exit') or not self.settings.get('require_tun')
                or not self.blocked_rules()):
            return None
        runtime = Path(self.settings['runtime'])
        try:
            current, members = self.selector('lf-remote')
            if not members:
                return None
            binding = self.selection_binding('lf-remote', current)
            token = hashlib.sha256(binding['token'].encode()).hexdigest()
            self.diagnostics['remote_selection'] = token
            previous = json.loads((runtime / 'health.json').read_text())
            if (previous['ok'] is not False or previous['digest'] != self.snapshot
                    or previous['boot_id'] != (runtime / 'boot-id').read_text().strip()
                    or previous['policy_version'] != int((runtime / 'version').read_text())
                    or previous.get('remote_selection') != token
                    or not 0 <= time.clock_gettime(time.CLOCK_BOOTTIME) - previous['monotonic_seconds'] <= 35
                    or not all(previous.get(key) == value for key, value in self.routing.items())):
                return None
            # A rolled-back trial is not evidence against the restored node.
            # Keep only the sampling position across its next failed round.
            if type(previous.get('remote_cursor')) is int:
                self.remote_cursor = previous['remote_cursor']
                self.diagnostics.setdefault('remote_cursor', self.remote_cursor)
            http_failure = (previous.get('managed_dns_ok') is True and previous.get('reason') in ('node', 'obs')
                            and previous.get('failure_stage') in ('leaf-unavailable', 'target-unavailable'))
            dns_failure = (previous.get('managed_dns_ok') is False and previous.get('reason') == 'dns'
                           and previous.get('failure_stage') == 'validator-dns')
            if not (http_failure or dns_failure) or 'mixed-request' not in previous['failure_stages']:
                return None
            self.prior_http_failure = http_failure
            return current, members, binding
        except (OSError, ValueError, TypeError, KeyError, AttributeError):
            return None

    def confirm_strict_selection(self):
        # A manual PUT may race either HTTP proof, including a same-name PUT.
        # A C -> B transition must use evidence for the final selection.
        token = self.diagnostics.get('remote_selection')
        if token is None:
            return
        current, _ = self.selector('lf-remote')
        if current:
            binding = self.selection_binding('lf-remote', current)
            identity = hashlib.sha256(current.encode()).hexdigest()
            if (hashlib.sha256(binding['token'].encode()).hexdigest() == token
                    and all(self.exit_identities.get(key) == identity for key in ('mixed', 'TUN'))):
                return
        raise ProbeFailure('obs', 'strict selection changed during verification')

    def observe_exit(self, binding, current):
        return self.api(binding['path'], 2.9, body=dict(
            action='observe', token=binding['token'], name=current)).get('exit')

    def observe_strict(self):
        # This extra sample is advisory. Never acquire the reference during
        # an outage, startup, or a probe through a different selector revision.
        if (not self.settings.get('recover_strict_exit') or self.routing.get('routing_requested') != 'rules'
                or self.routing.get('egress_requested') or self.deadline - self.clock() < 6):
            return
        try:
            if (Path(self.settings['runtime']) / 'status').read_text().strip() != 'proxy':
                return
            current, members = self.selector('lf-remote')
            if not current or not members:
                return
            identity = hashlib.sha256(current.encode()).hexdigest()
            if all(self.exit_identities.get(path) == identity for path in ('mixed', 'TUN')):
                binding = self.selection_binding('lf-remote', current)
                self.diagnostics['exit_check'] = self.observe_exit(binding, current)
        except (OSError, ProbeFailure) as error:
            if isinstance(error, ProbeFailure) and error.layer == 'interrupted':
                raise

    def remote_alternative(self, current, members, url, binding):
        """Independent HTTPS tests qualify candidates only for exit comparison."""
        if not members or not url.startswith('https://'):
            return None
        # Nearby labels often describe the same pool. They only affect
        # sampling order. The core compares actual exits before any trial.
        label = current.casefold()
        ordered = sorted(self.interleaved(members),
                         key=lambda name: -len(os.path.commonprefix((label, name.casefold()))))
        offset = self.remote_cursor % len(ordered) if type(self.remote_cursor) is int else 0
        rotating = (ordered[offset:] + ordered[:offset])[:5]
        preferred = self.survey(members)[:2]
        if self.dns_transport_leaf in members:
            preferred.insert(0, self.dns_transport_leaf)
        candidates = list(dict.fromkeys(rotating[:3] + preferred[:2] + rotating[3:]))[:5]

        def check(name):
            path = '/proxies/' + quote(name, safe='') + '/health-delay?' + urlencode(dict(url=url))
            try:
                return self.api(path, 2.5).get('ok')
            except ProbeFailure as error:
                if error.layer == 'interrupted':
                    raise
                return None

        def compare(name):
            try:
                return self.api(binding['path'], 2.9, body=dict(
                    action='compare', token=binding['token'], name=name))
            except ProbeFailure as error:
                if error.layer == 'interrupted':
                    raise
                return {}

        with ThreadPoolExecutor(max_workers=6) as pool:
            if self.diagnostics.get('managed_dns_ok') is False:
                # A named URL would depend on the broken resolver. The core's
                # comparison uses fixed addresses and verified HTTPS. A match
                # here is diagnostic only, never grounds for a selector write.
                choices = rotating[:2]
            else:
                live, *results = pool.map(check, [current, *candidates])
                healthy = [name for name, ok in zip(candidates, results) if ok is True]
                self.diagnostics['remote_leaf_ok'] = live
                self.diagnostics['alternatives_ok'] = len(healthy)
                choices = healthy[:2] if live is False else []
            # Advance only past leaves actually considered. Static DNS
            # favorites must not take up a comparison on every round.
            for index, name in enumerate(rotating[:3]):
                self.diagnostics['remote_cursor'] = (offset + index + 1) % len(ordered)
                if len(choices) == 2 and name == choices[-1]:
                    break
            if not choices:
                return None
            results = list(pool.map(compare, choices))
        if self.diagnostics.get('managed_dns_ok') is False:
            self.diagnostics['alternatives_ok'] = sum(item.get('exit') == 'matched' for item in results)
        for name, result in sorted(zip(choices, results), key=lambda pair: pair[1].get('same_city') is not True):
            if result.get('exit') == 'matched':
                self.diagnostics['exit_check'] = 'matched'
                if name in rotating[:3]:
                    self.diagnostics['remote_cursor'] = (offset + rotating.index(name) + 1) % len(ordered)
                return name
        verdicts = [item.get('exit') for item in results]
        self.diagnostics['exit_check'] = next((key for key in EXIT_ISSUES if key in verdicts), 'unavailable')
        return None

    def application_selection(self):
        remote = self.api('/proxies/lf-remote/selection')
        group = remote.get('match')
        if not group or group in ('lf-dns', 'lf-remote') or self.routing.get('routing_requested') != 'rules':
            return None
        current, members = self.selector(group)
        strict, alternatives = self.selector('lf-remote')
        eligible = set(alternatives + [strict])
        if not current or current not in eligible:
            return None
        members = [name for name in members if name in eligible and name != current]
        if not members:
            return None
        return current, members, self.selection_binding(group, current)

    def recover_strict(self, selection, url, log_path):
        """In C only, try a proven remote leaf without changing the MATCH group."""
        if not selection or not self.blocked_rules():
            return False
        current, members, binding = selection
        if self.diagnostics.get('managed_dns_ok') is not True:
            if self.diagnostics.get('managed_dns_ok') is False and self.deadline - self.clock() >= 3.2:
                self.remote_alternative(current, members, url, binding)
            return False
        if self.deadline - self.clock() < 6:
            return False
        candidate = self.remote_alternative(current, members, url, binding)
        # The last failed mixed target might be unavailable through every
        # node. Use at most one other registered endpoint for the same batch.
        if (not candidate and self.diagnostics.get('remote_leaf_ok') is False
                and self.diagnostics.get('alternatives_ok') == 0 and self.deadline - self.clock() >= 8):
            other = next((item for item in self.settings['urls'] if item != url and item.startswith('https://')), None)
            if other:
                url = other
                candidate = self.remote_alternative(current, members, url, binding)
        if not candidate or self.deadline - self.clock() < 4 or self.blocked_selection() != selection:
            return False
        identity = hashlib.sha256(candidate.encode()).hexdigest()

        def prove():
            self.target_slots = 1
            self.target(url, log_path, maximum=2.5)
            self.timed('tun', lambda: self.tun_test(log_path))
            self.timed('real_dns', self.real_dns)
            if not all(self.exit_identities.get(path) == identity for path in ('mixed', 'TUN')):
                raise ProbeFailure('route', 'recovery probe used a different remote leaf')
            if self.routing_binding() != self.routing or not self.blocked_rules():
                raise ProbeFailure('interrupted', 'routing changed during recovery')
            return True

        try:
            committed = self.try_leaf(binding, candidate, prove)
        finally:
            # Both commit and rollback advance the controller revision.
            self.diagnostics['remote_selection'] = hashlib.sha256(binding['token'].encode()).hexdigest()
        if committed:
            self.diagnostics['remote_leaf_rotated'] = True
            self.diagnostics['remote_leaf_ok'] = True
            return True
        return False

    def dns_answer(self, name, maximum=3.0):
        if not self.settings.get('dns_leaf_group'):
            # A cold validator may need one bounded leaf attempt before the
            # direct validation material path answers.
            answer = self.command([self.settings['dig'], '+time=3', '+tries=1', '+short', '@127.0.0.1',
                                   '-p', str(self.settings['dns_port']), name, 'A'], maximum)
            for line in answer.splitlines():
                try:
                    if ipaddress.ip_address(line).version == 4:
                        return True
                except ValueError:
                    pass
            return False
        # The controller resolver returns real records without the fake-IP middleware.
        try:
            response = self.api('/dns/query?' + urlencode(dict(name=name, type='A')), maximum)
        except ProbeFailure as error:
            if error.layer != 'obs':
                raise
            return False
        if response.get('Status') != 0:
            return False
        fake = ipaddress.ip_network(self.settings.get('fake_ip_net', '198.18.0.0/15'), strict=False)
        for record in response.get('Answer') or []:
            try:
                address = ipaddress.ip_address(record['data'])
                if record.get('type') == 1 and address.version == 4 and address not in fake:
                    return True
            except (KeyError, TypeError, ValueError):
                continue
        return False

    def sample_sessions(self, names, *, current_first=False):
        targets = self.settings.get('session_urls', [])
        pending = [name for name in names if name not in self.sessions]
        until = self.deadline - (DNS_TRIAL_RESERVE if current_first else 1)
        if not targets or not pending or until - self.clock() < SESSION_MIN_REMAINING:
            return
        survey = current_first and self.settings.get('survey_dns')
        working_session = threading.Event() if current_first and not survey else None

        def sample(name):
            reason = None
            for index, target in enumerate(targets):
                # A background trial needs only one working alternative. Always
                # let the current node try its other endpoints before retiring it.
                if index and working_session is not None and name != names[0] and working_session.is_set():
                    return None
                if until - self.clock() < SESSION_MIN_REMAINING:
                    # An incomplete background check cannot justify a switch.
                    return None
                path = '/proxies/' + quote(name, safe='') + '/session?' + urlencode(dict(url=target))
                started = self.clock()
                try:
                    reply = self.api(path, SESSION_MIN_REMAINING)
                    result = reply.get('session')
                except ProbeFailure as error:
                    if error.layer != 'obs':
                        raise
                    # A missing controller reply is not a failed leaf.
                    reason = 'incomplete'
                    continue
                if result == 'ok':
                    self.session_ms[name] = max(1, round((self.clock() - started) * 1000))
                    if working_session is not None:
                        working_session.set()
                if result in ('ok', 'node-auth'):
                    return result
                if result != 'session-unavailable':
                    reason = 'incomplete'
                elif reason != 'incomplete':
                    issue = reply.get('reason')
                    reason = issue if issue in ('timeout', 'transport', 'tls-certificate', 'http-status') else 'other'
            if reason and reason != 'incomplete':
                self.session_reasons[name] = reason
                return 'session-unavailable'
            return None

        with ThreadPoolExecutor(max_workers=DNS_RECOVERY_BATCH) as workers:
            probes = {}
            if current_first and not survey:
                current = names[0]
                if current in pending:
                    pending.remove(current)
                    probes[current] = workers.submit(sample, current)
                    done, _ = wait([probes[current]], timeout=DNS_SAMPLE_HEAD_START)
                    if done and probes[current].result() not in FAILED_DOH_SAMPLES:
                        pending.clear()
                elif self.sessions[current] not in FAILED_DOH_SAMPLES:
                    return
            probes.update((name, workers.submit(sample, name)) for name in pending)
            for name, future in probes.items():
                outcome = future.result()
                if outcome:
                    self.sessions[name] = outcome
        measured = list(self.sessions.values())
        self.diagnostics['leaf_sessions'] = {result: measured.count(result)
                                            for result in ('ok', 'node-auth', 'session-unavailable')}
        self.diagnostics['session_failures'] = dict(Counter(self.session_reasons.values()))

    def survey(self, names, *, update=False):
        """Rank only the current catalog. A prior session can nominate, never authorize."""
        if not (self.settings.get('survey_dns') and self.snapshot
                and self.routing.get('routing_requested') == 'rules' and not self.routing.get('egress_requested')):
            return []
        runtime = Path(self.settings['runtime'])
        path = runtime / 'dns-sessions.json'
        now = time.clock_gettime(time.CLOCK_BOOTTIME)
        binding = dict(self.routing, boot_id=(runtime / 'boot-id').read_text().strip(), digest=self.snapshot)
        try:
            data = json.loads(path.read_text())
            previous = data['samples'] if data['binding'] == binding else {}
        except (OSError, ValueError, KeyError, TypeError):
            previous = {}
        samples, good = {}, []
        for name in names:
            key = hashlib.sha256(name.encode()).hexdigest()
            record = previous.get(key) if isinstance(previous, dict) else None
            if name in self.sessions:
                record = [now, self.session_ms.get(name, 0) if self.sessions[name] == 'ok' else 0]
            if (isinstance(record, list) and len(record) == 2 and type(record[0]) in (int, float)
                    and type(record[1]) is int and 0 <= record[1] <= 1000 * SESSION_MIN_REMAINING
                    and 0 <= now - record[0] < (1800 if record[1] else 60)):
                samples[key] = record
                if record[1] > 0:
                    good.append((int((now - record[0]) // 300), record[1], name))
        if update:
            self.diagnostics.update(dns_survey_total=len(names), dns_survey_tested=len(samples),
                                    dns_survey_ok=len(good))
            try:
                with tempfile.NamedTemporaryFile(mode='w', dir=runtime, delete=False) as stream:
                    json.dump(dict(binding=binding, samples=samples), stream)
                Path(stream.name).replace(path)
            except OSError:
                pass
        return [item[2] for item in sorted(good)]

    @staticmethod
    def interleaved(leaves):
        width = (len(leaves) + 2) // 3
        return [leaves[i] for column in range(width) for i in range(column, len(leaves), width)]

    def sample_leaf_batch(self, group, current, leaves, *, current_first=False):
        """Advance past previously sampled alternatives within the same routing transaction."""
        if not (self.snapshot and self.routing and self.settings.get('session_urls')):
            self.sample_sessions([current, *leaves[:3]], current_first=current_first)
            return leaves[:3]
        runtime = Path(self.settings['runtime'])
        path = runtime / f'{group}-leaf-cursor.json'
        binding = dict(self.routing, boot_id=(runtime / 'boot-id').read_text().strip(), digest=self.snapshot)
        # Interleave thirds of the subscription so adjacent regional outages
        # do not consume every sample in the first recovery rounds.
        ordered = self.interleaved(leaves)
        identities = [hashlib.sha256(name.encode()).hexdigest() for name in ordered]
        try:
            record = json.loads(path.read_text())
            offset = identities.index(record['last']) + 1 if record['binding'] == binding else 0
        except (OSError, ValueError, KeyError, TypeError):
            offset = 0
        size = DNS_RECOVERY_BATCH - 1 if group == 'dns' and not current_first and self.blocked_rules() else 3
        rotating = (ordered[offset:] + ordered[:offset])[:size]
        # Keep a slot for unexplored regions even after many good samples.
        pending = runtime / 'source-refresh-pending'
        preferred = [] if current_first and not pending.exists() else self.survey(leaves)[:2]
        alternatives = list(dict.fromkeys(preferred + rotating))[:size]
        self.sample_sessions([current, *alternatives], current_first=current_first)
        if group == 'dns':
            self.survey([current, *leaves], update=True)
        if current_first and not self.settings.get('survey_dns') and self.sessions.get(current) not in FAILED_DOH_SAMPLES:
            return []
        measured = [leaf for leaf in rotating if leaf in alternatives and leaf in self.sessions]
        if measured:
            record = dict(binding=binding, last=hashlib.sha256(measured[-1].encode()).hexdigest())
            temporary = path.with_suffix('.new')
            try:
                temporary.write_text(json.dumps(record))
                temporary.replace(path)
            except OSError:
                pass
        return sorted(alternatives, key=lambda leaf: self.session_ms.get(leaf, float('inf')))

    def recover_dns(self, name):
        self.diagnostics['managed_dns_ok'] = False
        current, leaves = self.selector('lf-dns') if self.settings.get('dns_leaf_group') else (None, [])
        if current:
            self.dns_leaf(current)
        # A negative answer for a single site need not be a transport failure.
        other = next((urlsplit(url).hostname for url in self.settings['urls']
                      if urlsplit(url).hostname not in (None, name)), None)

        def resolved():
            started = self.clock()
            try:
                if self.dns_answer(name, 1.5 if other else 3.0):
                    return name
                if other and self.deadline - self.clock() >= 2.5 and self.dns_answer(other, 1.5):
                    return other
                return None
            finally:
                self.timings['validator_dns'] = self.timings.get('validator_dns', 0) + round(
                    (self.clock() - started) * 1000)

        def sample():
            batch = self.timed('session_sample', lambda: self.sample_leaf_batch('dns', current, leaves))
            self.dns_batch = (current, batch, binding['token'])
            self.dns_leaf(current)
            self.diagnostics['dns_candidates_ok'] = sum(self.sessions.get(leaf) == 'ok' for leaf in batch)
            return batch

        blocked = bool(current and self.blocked_rules())
        binding = None
        if (blocked and leaves and self.settings.get('session_urls') and not self.prior_http_failure
                and self.deadline - self.clock() >= 4):
            # Only a failed path pays for recovery. DoH uses literal addresses,
            # so it can survey leaves while the local validator is still cold.
            binding = self.selection_binding('lf-dns', current)
            with ThreadPoolExecutor(max_workers=1) as pool:
                pending = pool.submit(sample)
                ready = resolved()
                if not ready:
                    self.note_failure('validator-dns')
                alternatives = pending.result()
        else:
            ready = resolved()
            if not ready:
                self.note_failure('validator-dns')
        if not ready and current and self.deadline - self.clock() >= 4:
            if binding is None:
                binding = self.selection_binding('lf-dns', current)
                alternatives = sample()
            # A prior success can nominate a candidate, never authorize it.
            candidates = [leaf for leaf in alternatives if self.sessions.get(leaf) == 'ok']
            if not self.settings.get('session_urls') and self.sessions.get(current) != 'ok':
                candidates += [leaf for leaf in alternatives if leaf not in self.sessions]
            if not candidates:
                self.diagnostics['dns_recovery'] = ('incomplete' if any(
                    leaf not in self.sessions for leaf in alternatives) else 'no-session')
            if blocked:
                candidates = candidates[:2]
            for index, leaf in enumerate(candidates):
                if self.deadline - self.clock() < 3.5 or not binding['token']:
                    self.diagnostics['dns_recovery'] = 'budget'
                    break

                def check():
                    answer = resolved()
                    if answer:
                        return answer
                    # A TLS session alone cannot prove a DNS answer. Only keep
                    # the last authenticated replacement in the same blocked
                    # transaction. Never displace a working session for this.
                    if (blocked and self.sessions.get(current) in FAILED_DOH_SAMPLES
                            and self.sessions.get(leaf) == 'ok'
                            and (index + 1 == len(candidates) or self.deadline - self.clock() < 4)
                            and self.blocked_rules() and self.routing_binding() == self.routing):
                        return True
                    return None

                result = self.try_leaf(binding, leaf, check)
                if result:
                    current = leaf
                    self.dns_leaf(leaf)
                    self.diagnostics['dns_leaf_rotated'] = True
                    if isinstance(result, str):
                        ready = result
                        self.diagnostics['dns_recovery'] = 'validated'
                    else:
                        self.diagnostics['dns_recovery'] = 'cold-validator'
                    break
                self.diagnostics['dns_recovery'] = 'rolled-back'
        if not ready:
            if current:
                self.diagnostics.setdefault('dns_recovery', 'budget' if leaves else 'unchanged')
            raise ProbeFailure('dns', 'managed validator did not resolve the probe name')
        self.dns_transport_leaf = current
        self.diagnostics['managed_dns_ok'] = True
        self.fake_ip_failures.clear()
        return ready

    def observe_dns_leaf(self, current, leaves, *, outage=False):
        """Retire a failed DNS selection even if the alternate resolver kept B healthy."""
        self.dns_leaf(current)
        if (self.routing.get('routing_requested', 'rules') != 'rules' or self.routing.get('egress_requested')
                or not self.settings.get('session_urls')
                or self.deadline - self.clock() < (6 if outage else DNS_TRIAL_RESERVE + SESSION_MIN_REMAINING)):
            return
        runtime = Path(self.settings['runtime'])
        checked = runtime / 'dns-leaf-observed'
        try:
            interval = 30 if self.settings.get('survey_dns') else 60
            if outage:
                interval = 10
                checked = runtime / 'dns-leaf-outage-observed'
            if checked.exists() and 0 <= time.time() - checked.stat().st_mtime < interval:
                # The supervisor calls the download gate after this round.
                # Recheck the transport once per new pending refresh.
                pending = runtime / 'source-refresh-pending'
                if (outage or not self.settings.get('survey_dns') or not pending.exists()
                        or pending.stat().st_mtime_ns <= checked.stat().st_mtime_ns):
                    return
            checked.touch(mode=0o600)
        except OSError:
            return
        binding = self.selection_binding('lf-dns', current)
        if self.dns_batch is not None:
            if (current, binding['token']) != (self.dns_batch[0], self.dns_batch[2]):
                return
            sampled = self.dns_batch[1]
        else:
            sampled = self.timed('session_sample', lambda:
                self.sample_leaf_batch('dns', current, leaves, current_first=not outage))
        self.dns_leaf(current)
        if self.sessions.get(current) not in FAILED_DOH_SAMPLES:
            return
        candidate = next((leaf for leaf in sampled if self.sessions.get(leaf) == 'ok'), None)
        if candidate and self.deadline - self.clock() >= (3 if outage else DNS_TRIAL_RESERVE):
            name = urlsplit(self.settings['urls'][0]).hostname
            def prove():
                return self.dns_answer(name) and (not outage or self.blocked_rules())
            if self.try_leaf(binding, candidate, prove):
                self.dns_leaf(candidate)
                self.dns_transport_leaf = candidate
                self.diagnostics['dns_leaf_rotated'] = True
                self.diagnostics['dns_recovery'] = 'validated'
            else:
                self.diagnostics['dns_recovery'] = 'rolled-back'
            self.diagnostics['dns_candidates_ok'] = sum(self.sessions.get(leaf) == 'ok' for leaf in sampled)

    def application_path(self):
        answered = self.system_dns_probe(self.settings.get('application_dns_check'))
        if answered is None:
            return
        self.diagnostics['application_dns_ok'] = answered
        if not answered:
            raise ProbeFailure('application', 'system resolver did not answer the probe name')

    def system_dns_probe(self, argv):
        status = Path(self.settings['runtime']) / 'status'
        if not argv or self.deadline - self.clock() < 3.5:
            return
        try:
            if status.read_text().strip() != 'proxy':
                return
            try:
                result = subprocess.run(argv, capture_output=True, timeout=self.remaining(3.5), check=False)
                answered = result.returncode == 0
            except (OSError, subprocess.TimeoutExpired):
                answered = False
            if status.read_text().strip() != 'proxy':
                return
        except OSError:
            return
        return answered

    def rules_outage(self, error):
        """Identify a failed foreign path under the current Rules authority."""
        if (self.routing.get('chain') or not self.settings.get('authorization_module')
                or self.routing.get('routing_requested') != 'rules'
                or self.core_mode != 'rule' or error.layer not in ('obs', 'dns', 'node', 'application')
                or 'mixed-request' not in self.failure_stages or self.diagnostics['route_ok'] is True):
            return False
        # Observation loss, listener mismatch and ambiguous routing proof do
        # not qualify for the specific remote-outage decision.
        if failure_stage(error.detail) not in ('mixed-request', 'leaf-unavailable', 'node-auth',
                'session-unavailable', 'target-unavailable', 'validator-dns', 'application-dns'):
            return False
        try:
            spec = importlib.util.spec_from_file_location('proxy_authorization', self.settings['authorization_module'])
            auth = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(auth)
            return auth.rules_lease_active(Path(self.settings['runtime']).parent)
        except (OSError, ValueError, TypeError, KeyError):
            return False

    def domestic_path(self, log_path):
        url = self.settings.get('domestic_probe_url')
        if not url:
            return
        self.diagnostics['domestic_dns_ok'] = self.system_dns_probe(self.settings.get('domestic_dns_check'))
        if self.deadline - self.clock() < 3.5:
            return
        try:
            self.tun_target(urlsplit(url).hostname, log_path, url=url)
            self.diagnostics['domestic_route_ok'] = True
        except ProbeFailure as error:
            if error.layer == 'interrupted':
                raise
            self.diagnostics['domestic_route_ok'] = False

    def data_paths(self, log_path):
        recovered = False
        selection = self.blocked_selection()
        try:
            self.attempt_targets(log_path)
        except ProbeFailure as error:
            self.note_failure(failure_stage(error.detail))
            url = getattr(self, 'last_target', self.settings['urls'][0])
            name = urlsplit(url).hostname
            if failure_stage(error.detail) != 'mixed-request' or not name or self.deadline - self.clock() < 2:
                raise
            recovered = True
            dns_error = None
            resolved_name = None
            try:
                resolved_name = self.recover_dns(name)
            except ProbeFailure as failure:
                if failure.layer != 'dns':
                    raise
                self.note_failure(failure_stage(failure.detail))
                dns_error = failure
            # In C the previous round already sampled DNS. Reserve enough
            # time for a real trial before spending the rest on another
            # background survey. A DNS repair gets the original route first.
            attempted = (selection is not None and resolved_name == name
                         and not self.diagnostics.get('dns_leaf_rotated'))
            if attempted and self.timed('strict_recovery', lambda: self.recover_strict(selection, url, log_path)):
                return
            # A cached validator answer can coexist with a dead DoH transport.
            # Normal background sampling is skipped during a failed mixed round.
            if (resolved_name and self.settings.get('survey_dns')
                    and not self.diagnostics.get('dns_leaf_rotated') and self.deadline - self.clock() >= 6):
                blocked = self.blocked_rules()
                if blocked or self.rules_outage(error):
                    leaf, alternatives = self.selector('lf-dns')
                    if leaf and alternatives:
                        self.observe_dns_leaf(leaf, alternatives, outage=blocked)
            # A DNS recovery can make the current leaf usable again.
            if resolved_name and resolved_name != name:
                url = next(target for target in self.settings['urls'] if urlsplit(target).hostname == resolved_name)
            if not dns_error and (self.diagnostics.get('dns_leaf_rotated') or resolved_name and resolved_name != name):
                try:
                    self.target_slots = 1
                    self.target(url, log_path, maximum=2.5)
                except ProbeFailure as retry_error:
                    if failure_stage(retry_error.detail) != 'mixed-request':
                        raise
                else:
                    error = None
            if dns_error and self.settings.get('session_urls'):
                # Do not resample lf-remote as if it were another lf-dns
                # batch, or undo a warming selection with a second trial.
                if selection is not None:
                    self.timed('strict_recovery', lambda: self.recover_strict(selection, url, log_path))
                if self.sessions and set(self.sessions.values()) == {'node-auth'}:
                    self.leaf_candidates(url)
                    if self.remote_auth_rejected:
                        raise ProbeFailure('node', 'sampled leaves rejected authentication') from None
                raise dns_error from None
            if error and not (dns_error and self.timed('leaf_recovery', lambda: self.rotate_leaf(log_path, url, name))):
                observed = set(self.sessions.values())
                if self.remote_auth_rejected:
                    raise ProbeFailure('node', 'sampled leaves rejected authentication') from None
                if dns_error:
                    raise dns_error from None
                if not attempted and self.timed('strict_recovery', lambda: self.recover_strict(selection, url, log_path)):
                    return
                self.timed('application_path', self.application_path)
                if 'ok' in observed:
                    raise ProbeFailure('obs', 'sampled sessions passed but HTTP targets did not respond') from None
                raise ProbeFailure('node', 'managed proxy path did not answer the mixed request') from None
        def transparent_paths():
            self.timed('tun', lambda: self.tun_test(log_path))
            self.timed('real_dns', self.real_dns)
        try:
            transparent_paths()
        except ProbeFailure as error:
            if error.layer not in ('dns', 'obs'):
                raise
            name = self.tun_name or next(iter(self.fake_ip_failures), self.settings.get('tun_probe_name'))
            if error.layer == 'dns' and name and self.settings.get('dns_leaf_group') \
                    and self.deadline - self.clock() >= 4:
                self.recover_dns(name)
                transparent_paths()
                recovered = True
            else:
                self.timed('application_path', self.application_path)
                raise
        if recovered:
            try:
                self.timed('application_path', self.application_path)
            except ProbeFailure as error:
                if error.layer != 'application':
                    raise

    def delay_diagnosis(self):
        if self.diagnostics.get('delay_primary_ok') is not False or self.deadline - self.clock() < 4:
            return
        try:
            host = urlsplit(self.settings['delay_primary']).hostname
            self.diagnostics['delay_primary_dns_ok'] = self.dns_answer(host)
        except ProbeFailure as error:
            if error.layer == 'interrupted':
                raise

    def run(self, fast=False, *, initial_fd=None):
        self.routing = self.routing_binding()
        if not fast and self.settings.get('digest_file'):
            try:
                self.snapshot = Path(self.settings['digest_file']).read_text().strip()
            except FileNotFoundError:
                pass
        def listeners():
            try:
                groups = ['core'] + (['real-dns'] if self.settings.get('real_dns_port') else [])
                result = subprocess.run([self.settings['listener_check'], *groups],
                                        capture_output=True, timeout=self.remaining(4.5), check=False)
            except (OSError, subprocess.SubprocessError):
                return False
            if result.returncode == 1:
                raise ProbeFailure('config', 'managed TCP/UDP listener identity mismatch') from None
            if result.returncode not in (0, 2):
                raise ProbeFailure('config', 'listener check terminated unexpectedly')
            return result.returncode == 0
        self.diagnostics['listener_ok'] = False
        self.diagnostics['listener_ok'] = self.timed('listeners', listeners)
        self.diagnostics['config_ok'] = False
        initial = self.initial_config(fast)
        self.core_mode = initial.get('mode', 'unknown')
        fingerprint = self.timed("config", lambda: check_config(initial, self.settings))
        self.diagnostics['config_ok'] = True
        if not self.diagnostics['listener_ok']:
            raise ProbeFailure('observer-unavailable', 'listener observation unavailable')
        if not fast and self.routing.get('egress_requested'):
            graph = self.api('/proxies')['proxies']
            selected = graph['lf-remote']['now']
            self.diagnostics['node_udp_supported'] = not self.routing.get('chain') and graph[selected].get('udp') is True
        if fast:
            self.timed('ip_tunnel', lambda: self.ip_tunnel(fast=True))
            return fingerprint
        self.timed('ip_tunnel', lambda: self.ip_tunnel(fast=False))
        if initial_fd is not None:
            # Only suppress an overlapping fast check. The final JSON still
            # requires live data paths and a second config and routing check.
            try:
                os.write(initial_fd, b'checked\n')
            except OSError:
                pass
        with tempfile.TemporaryDirectory(prefix="health-", dir=self.settings["runtime"]) as temporary:
            log_path = Path(temporary) / "logs"
            with log_path.open("w") as stream:
                reader = subprocess.Popen([self.settings["curl"], "--noproxy", "*", "-NsS",
                                           "--max-time", str(self.remaining(30)), "--unix-socket",
                                           self.settings["socket"], "http://localhost/logs?level=info"],
                                          stdout=stream, stderr=subprocess.DEVNULL)
            try:
                time.sleep(min(0.15, self.remaining(0.15)))
                outage = None
                try:
                    self.data_paths(log_path)
                except ProbeFailure as error:
                    if not self.rules_outage(error):
                        raise
                    outage = error
                if self.settings.get('dns_leaf_group') and 'dns_leaf' not in self.diagnostics and self.deadline - self.clock() > 1.5:
                    try:
                        leaf, alternatives = self.selector('lf-dns')
                        if leaf:
                            if outage is None and not self.blocked_rules():
                                self.observe_dns_leaf(leaf, alternatives)
                            else:
                                self.dns_leaf(leaf)
                    except ProbeFailure as error:
                        if error.layer not in ('obs', 'controller-unavailable'):
                            raise
                if outage is None:
                    self.observe_strict()
                    self.confirm_strict_selection()
                self.diagnostics['config_ok'] = False
                final = check_config(self.api("/configs"), self.settings)
                if final != fingerprint:
                    raise ProbeFailure("config", "configuration changed during the probe")
                if self.routing_binding() != self.routing:
                    raise ProbeFailure('config', 'routing changed during the probe')
                self.diagnostics['config_ok'] = True
                if outage is not None:
                    self.note_failure(failure_stage(outage.detail))
                    self.domestic_path(log_path)
                    raise ProbeFailure('rules-degraded', 'remote path unavailable during an active Rules lease')
                self.delay_diagnosis()
                return final
            finally:
                reader.terminate()
                try:
                    reader.wait(timeout=0.5)
                except subprocess.TimeoutExpired:
                    reader.kill()
                    reader.wait()


def main():
    def cancelled(_signal, _frame):
        raise ProbeFailure("interrupted", "probe cancelled by supervisor")
    signal.signal(signal.SIGTERM, cancelled)
    with open(sys.argv[1]) as stream:
        settings = json.load(stream)
    probe = Probe(settings)
    fast = "--fast" in sys.argv[2:]
    result = {"ok": False, "reason": "obs", "scope": {
        "listener_transports": ["tcp", "udp"],
        "requests": [] if fast else ["mixed-tcp"] + (["fake-ip-tcp"] if settings.get("require_tun") else [])
            + (['real-address-dns'] if settings.get('real_dns_port') else [])
            + (['icmp4-echo', 'icmp6-echo'] if settings.get('ip_tunnel') else []),
        "udp_data_plane": "not-probed",
    }}
    try:
        initial_fd = 3 if '--report-initial' in sys.argv[2:] else None
        result.update(ok=True, reason="", fingerprint=probe.run(fast=fast, initial_fd=initial_fd))
    except ProbeFailure as error:
        result.update(reason=error.layer, detail=error.detail, failure_stage=failure_stage(error.detail))
        probe.note_failure(result['failure_stage'])
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as error:
        result.update(detail=f"probe error: {type(error).__name__}")
    result.update(probe.diagnostics | probe.routing, core_mode=probe.core_mode,
                  exit_identities=probe.exit_identities, route_sources=probe.route_sources,
                  duration_ms=round((time.monotonic() - probe.start) * 1000), layers=probe.timings)
    if not result['ok']:
        result['failure_stages'] = probe.failure_stages
        result['startup_data_failure'] = result['reason'] in ('obs', 'dns', 'node', 'controller-unavailable') and all(
            result.get(key) is True for key in ('listener_ok', 'config_ok')) and (
                result['reason'] == 'node' or result.get('data_plane_ok') is False
                and 'validator-dns' in probe.failure_stages)
    if os.geteuid() == 0 and not fast and result.get('reason') != 'interrupted':
        classification = result.get('reason')
        if classification not in ('node', 'application', 'tun', 'dns', 'config', 'route', 'obs', 'rules-degraded',
                                  'controller-unavailable', 'observer-unavailable', 'direct-mode', 'no-tun', 'core-gone'):
            classification = 'obs'
        if not result['ok']:
            stages = ' -> '.join(probe.failure_stages) or 'unknown'
            snapshot = probe.snapshot[:12] if probe.snapshot else 'unknown'
            print(f'proxy health warning: {classification} · {stages} · snapshot {snapshot}', file=sys.stderr)
            if 'alternatives_ok' in result:
                verdict = result.get('exit_check')
                if verdict not in (*EXIT_ISSUES, 'matched'):
                    verdict = 'not-compared'
                print(f"strict recovery candidates={result['alternatives_ok']} exit={verdict}", file=sys.stderr)
        record = {key: result[key] for key in ('ok', 'reason', 'duration_ms', 'layers')}
        if probe.tun_attempts:
            record['tun_attempts'] = probe.tun_attempts
            if len(probe.tun_attempts) > 1 or not result['ok']:
                attempts = ','.join(f"{a['target']}={a.get('status', a['result'])}/{a['ms']}ms" for a in probe.tun_attempts)
                print(f"transparent HTTP attempts {attempts} proof={probe.diagnostics['tun_ok']}", file=sys.stderr)
        record.update(probe.diagnostics, route_sources=probe.route_sources)
        record.update(probe.routing, core_mode=probe.core_mode)
        record['failure_stage'] = result.get('failure_stage', 'unknown')
        if not result['ok']:
            record['failure_stages'] = result['failure_stages']
        record['at'] = time.time()
        path = None
        try:
            runtime = Path(settings['runtime'])
            record['boot_id'] = (runtime / 'boot-id').read_text().strip()
            record['digest'] = probe.snapshot
            observations = runtime / 'health-observations.json'
            try:
                history = json.loads(observations.read_text())
                history = [item for item in history if isinstance(item, dict)
                           and item.get('boot_id') == record['boot_id']][-19:]
            except (OSError, ValueError, TypeError):
                history = []
            with tempfile.NamedTemporaryFile(mode='w', prefix='.health-failure-', dir=runtime, delete=False) as stream:
                path = Path(stream.name)
                json.dump(history + [record], stream)
            path.chmod(0o644)
            path.replace(observations)
            if not result['ok']:
                with tempfile.NamedTemporaryFile(mode='w', prefix='.health-failure-', dir=runtime, delete=False) as stream:
                    path = Path(stream.name)
                    json.dump(record, stream)
                path.chmod(0o644)
                path.replace(runtime / 'health-failure.json')
        except (OSError, KeyError):
            # Failure to persist diagnostics cannot turn a failed probe into ok.
            pass
        finally:
            if path is not None:
                path.unlink(missing_ok=True)
    print(json.dumps(result, separators=(",", ":")))
    return 0 if result["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
