"""Serve the local Mihomo console and provide its terminal entry points."""

import argparse
import collections
from contextlib import contextmanager
import ctypes
import fcntl
import getpass
import hashlib
import hmac
import http.client
from http.server import BaseHTTPRequestHandler, HTTPServer
import importlib.util
import json
import math
import os
from pathlib import Path
import re
import select
import secrets
import signal
import socket
import socketserver
import stat
import struct
import subprocess
import sys
import tempfile
import threading
import time
from urllib.parse import quote, urlencode, urlsplit


BROKER = "/run/mihomo-control/control.sock"
REQUEST_LIMIT = 32768
REPLY_LIMIT = 2 * 1024 * 1024
CONTROLLER_REPLY_LIMIT = 8 * 1024 * 1024
DELAY_PROBE_MS = 4500
BATCH_DELAY_MS = 2200
GROUP_DELAY_SECONDS = 40
STARTUP_SECONDS = 5
SESSION_SECONDS = 6 * 60 * 60
PAIR_SECONDS = 120
BROKER_SECONDS = 565
SOURCE_ID = re.compile(r"[a-z0-9][a-z0-9-]{0,63}\Z")
DIGEST = re.compile(r"[0-9a-f]{64}\Z")
ERROR_CODE = re.compile(r"[a-z0-9][a-z0-9-]{0,79}\Z")
STATE_CODE = re.compile(r"[a-z0-9][a-z0-9_-]{0,79}\Z")
SECRET = re.compile(r"[a-zA-Z0-9_-]{32,48}\Z")
PALETTES = ("valley", "wuling")
APPEARANCES = ("light", "dark")
LANGUAGES = ("zh", "en")
BACKGROUNDS = ("terrain", "space")
DEFAULT_PREFERENCES = {"palette": "valley", "appearance": "dark", "language": "en", "background": "space"}
CURRENT_SETTINGS = Path("/etc/mihomo-console/settings.json")

ASSETS = {
    "/": ("index.html", "text/html; charset=utf-8"),
    "/console.css": ("console.css", "text/css; charset=utf-8"),
    "/console.js": ("console.js", "text/javascript; charset=utf-8"),
    "/terrain.js": ("terrain.js", "text/javascript; charset=utf-8"),
    "/space.js": ("space.js", "text/javascript; charset=utf-8"),
    "/space-gl.js": ("space-gl.js", "text/javascript; charset=utf-8"),
    "/space-bodies.js": ("space-bodies.js", "text/javascript; charset=utf-8"),
    "/space-galaxy.js": ("space-galaxy.js", "text/javascript; charset=utf-8"),
    "/space-deep.js": ("space-deep.js", "text/javascript; charset=utf-8"),
    "/space-render.js": ("space-render.js", "text/javascript; charset=utf-8"),
    "/space-planets.js": ("space-planets.js", "text/javascript; charset=utf-8"),
    "/space-clouds.js": ("space-clouds.js", "text/javascript; charset=utf-8"),
    "/space-remnants.js": ("space-remnants.js", "text/javascript; charset=utf-8"),
    "/points.js": ("points.js", "text/javascript; charset=utf-8"),
    "/vessel.js": ("vessel.js", "text/javascript; charset=utf-8"),
    "/sketches.js": ("sketches.js", "text/javascript; charset=utf-8"),
    "/radar.js": ("radar.js", "text/javascript; charset=utf-8"),
}
READ_ACTIONS = {
    "/api/status": "status",
    "/api/sources": "source.list",
    "/api/nodes": "nodes.list",
    "/api/egress": "egress.list",
    "/api/chain": "chain.list",
    "/api/rule-egress": "routing.summary",
}


def render_index(template, preferences):
    marker = b'<html lang="zh-CN" data-palette="valley" data-appearance="dark">'
    if marker not in template:
        return template
    language = preferences.get("language", DEFAULT_PREFERENCES["language"])
    appearance = preferences["appearance"]
    background = preferences.get("background", DEFAULT_PREFERENCES["background"])
    tag = (f'<html lang="{"en" if language == "en" else "zh-CN"}"'
           f' data-palette="{preferences["palette"]}"'
           f' data-appearance="{appearance}"'
           f' data-language="{language}" data-background="{background}">').encode()
    return template.replace(marker, tag, 1)


class RequestError(Exception):
    def __init__(self, code, status=400):
        self.code = code
        self.status = status


def public_state(value):
    """Expose a safe state word, normalizing backend underscores for the UI."""
    if not isinstance(value, str) or not STATE_CODE.fullmatch(value):
        return None
    return value.replace("_", "-")


def json_bytes(value):
    return json.dumps(value, ensure_ascii=True, separators=(",", ":"), allow_nan=False).encode()


def strict_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("duplicate key")
        result[key] = value
    return result


def json_object(data):
    try:
        value = json.loads(data, object_pairs_hook=strict_object)
    except (ValueError, RecursionError) as error:
        raise RequestError("invalid-request") from error
    if not isinstance(value, dict):
        raise RequestError("invalid-request")
    return value


def socket_request(path, data, timeout, *, active=None):
    request = json_bytes(data) + b"\n"
    if len(request) > REQUEST_LIMIT:
        raise RequestError("invalid-request-length", 413)
    with socket.socket(socket.AF_UNIX) as sock:
        sock.settimeout(timeout)
        sock.connect(path)
        sock.sendall(request)
        if active is not None:
            deadline = time.monotonic() + timeout
            while not select.select([sock], [], [], .15)[0]:
                if not active():
                    raise RequestError("speed-cancelled", 409)
                if time.monotonic() >= deadline:
                    raise TimeoutError
        with sock.makefile("rb") as reader:
            reply = reader.readline(REPLY_LIMIT + 1)
        if not reply.endswith(b"\n") or len(reply) > REPLY_LIMIT:
            raise RequestError("invalid-backend-response", 502)
    return json_object(reply)


def broker(action, args, session=None, *, active=None):
    if session is not None:
        args = {**args, "_session": session}
    try:
        if active is None:
            response = socket_request(BROKER, {"action": action, **args}, BROKER_SECONDS)
        else:
            response = socket_request(BROKER, {"action": action, **args}, 55, active=active)
    except TimeoutError as error:
        raise RequestError("backend-timeout", 504) from error
    except OSError as error:
        raise RequestError("broker-unavailable", 503) from error
    if response.get("ok") is True:
        return response.get("result")
    error = response.get("error")
    if not isinstance(error, str) or not ERROR_CODE.fullmatch(error):
        raise RequestError("invalid-backend-response", 502)
    authorization_errors = ("authorization-denied", "authorization-cancelled", "authorization-timeout",
                            "proxy-enable-required",
                            "local-session-required", "authentication-agent-unavailable")
    raise RequestError(error, 403 if error in authorization_errors else 409)


class ControllerConnection(http.client.HTTPConnection):
    def __init__(self, uid, timeout):
        super().__init__("localhost", timeout=timeout)
        self.path = f"/run/user/{uid}/mihomo/controller.sock"

    def connect(self):
        self.sock = socket.socket(socket.AF_UNIX)
        self.sock.settimeout(self.timeout)
        self.sock.connect(self.path)


def controller(settings, method, path, body=None, *, timeout=8, empty_status=None):
    connection = ControllerConnection(settings["desktop_uid"], timeout)
    try:
        connection.request(method, path, body=json_bytes(body) if body is not None else None,
                           headers={"Content-Type": "application/json"})
        reply = connection.getresponse()
        payload = reply.read(CONTROLLER_REPLY_LIMIT + 1)
        if reply.status in (401, 403):
            raise RequestError("controller-denied", 403)
        if reply.status == 429:
            raise RequestError("controller-busy", 409)
        if reply.status == empty_status:
            return {}
        if reply.status >= 400:
            raise RequestError("controller-request-failed", 409)
        if not payload:
            return {}
        if len(payload) > CONTROLLER_REPLY_LIMIT:
            raise RequestError("invalid-backend-response", 502)
        return json_object(payload)
    except (OSError, http.client.HTTPException) as error:
        raise RequestError("controller-unavailable", 503) from error
    finally:
        connection.close()


def node_catalog(settings):
    proxies = controller(settings, "GET", "/proxies").get("proxies")
    if not isinstance(proxies, dict):
        raise RequestError("invalid-backend-response", 502)
    return proxies


def public_nodes(settings):
    catalog = node_catalog(settings)
    result = []
    for name, record in catalog.items():
        if not node_name(name) or not isinstance(record, dict):
            continue
        names = record.get("all")
        if not isinstance(names, list) or record.get("type") != "Selector":
            continue
        members = []
        for member in names:
            node = catalog.get(member, {}) if node_name(member) else {}
            if not isinstance(node, dict) or not node:
                continue
            history = node.get("history")
            recent = history[-1] if isinstance(history, list) and history else {}
            delay = recent.get("delay") if isinstance(recent, dict) else None
            kind = node.get("type")
            members.append({
                "name": member,
                "type": kind[:48] if isinstance(kind, str) else None,
                "delay": delay if type(delay) is int and 0 < delay <= 60000 else None,
            })
        selected = record.get("now")
        result.append({"name": name, "selected": selected if node_name(selected) else None,
                       "members": members})
    result.sort(key=lambda group: (group["name"] != "lf-remote", group["name"].casefold()))
    leaves = [{"name": name, **node_summary(node)} for name, node in catalog.items()
              if node_name(name) and speed_leaf(node)]
    return {"groups": result, "leaves": leaves}


def speed_leaf(node):
    return (isinstance(node, dict) and str(node.get("type", "")).lower() in
            ("shadowsocks", "socks5", "http", "vmess", "vless", "trojan", "hysteria2", "tuic", "anytls"))


def node_name(value):
    return (isinstance(value, str) and 0 < len(value) <= 256
            and all(ord(char) >= 32 and ord(char) != 127 for char in value))


def delay_ms(value):
    return value if type(value) is int and 0 < value <= 60000 else None


def node_summary(node):
    result = {}
    if not isinstance(node, dict):
        return result
    kind = node.get("type")
    if node_name(kind):
        result["type"] = kind[:48]
    history = node.get("history")
    recent = history[-1] if isinstance(history, list) and history else {}
    delay = recent.get("delay") if isinstance(recent, dict) else None
    if type(delay) is int and 0 < delay <= 60000:
        result["delay"] = delay
    return result


GROUP_TYPES = ("Selector", "URLTest", "Fallback", "LoadBalance")


def resolve_leaf(proxies, name):
    """Follow nested selector groups to the leaf that actually handles traffic."""
    seen = set()
    while node_name(name) and name not in seen:
        seen.add(name)
        record = proxies.get(name)
        if not isinstance(record, dict):
            return name, None
        if record.get("type") not in GROUP_TYPES:
            return name, record
        name = record.get("now")
    return None, None


def rule_egress(settings):
    """Read the selected node of the catch-all rule without exposing the ruleset."""
    rules = controller(settings, "GET", "/rules").get("rules")
    if not isinstance(rules, list) or not rules or not isinstance(rules[-1], dict):
        return {}
    kind = rules[-1].get("type")
    if not isinstance(kind, str) or kind.upper() not in ("MATCH", "FINAL"):
        return {}
    target = rules[-1].get("proxy")
    if not node_name(target):
        return {}
    proxies = node_catalog(settings)
    record = proxies.get(target)
    if isinstance(record, dict) and record.get("type") in GROUP_TYPES:
        selected, leaf = resolve_leaf(proxies, record.get("now"))
        if not node_name(selected):
            return {"group": target}
        result = {"group": target, "node": selected}
        result.update(node_summary(leaf))
        return result
    if isinstance(record, dict):
        result = {"group": target, "node": target}
        result.update(node_summary(record))
        return result
    return {"group": target}


def node_action(settings, action, args):
    if action == "nodes.list":
        return public_nodes(settings)

    catalog = node_catalog(settings)
    if args.get("recovery"):
        remote = catalog.get("lf-remote")
        allowed = remote.get("all") if isinstance(remote, dict) and remote.get("type") == "Selector" else None
        if not isinstance(allowed, list):
            raise RequestError("controller-denied", 403)
        eligible = {name for name in allowed if node_name(name) and speed_leaf(catalog.get(name))}
        if action == "nodes.delay":
            name = args["name"]
            if name not in eligible:
                raise RequestError("node-not-in-group")
            value = controller(settings, "GET", f"/proxies/{quote(name, safe='')}/recovery-delay", timeout=12)
            return recovery_delay_result(value)
    if action in ("nodes.use", "nodes.delay-group"):
        group = args["group"]
        record = catalog.get(group)
        members = record.get("all") if isinstance(record, dict) and record.get("type") == "Selector" else None
        if not isinstance(members, list):
            raise RequestError("node-not-in-group")
        if action == "nodes.use":
            name = args["name"]
            if name not in members:
                raise RequestError("node-not-in-group")
            controller(settings, "PUT", "/proxies/" + quote(group, safe=""), {"name": name})
            return {"selected": name}

        if args.get("recovery"):
            names = eligible.intersection(name for name in members if node_name(name))
            if not names:
                raise RequestError("node-not-in-group")
            delays = controller(settings, "GET", f"/proxies/{quote(group, safe='')}/recovery-delay",
                                timeout=GROUP_DELAY_SECONDS)
            sessions = {name: recovery_delay_result(value) for name, value in delays.items() if name in names}
            return {"delays": {name: value["delay"] for name, value in sessions.items()}, "sessions": sessions}
        query = urlencode({"timeout": BATCH_DELAY_MS, "url": settings["delay_url"]})
        # The managed core budgets up to 30 additional seconds for queued probes.
        # Its group endpoint returns 504 when no member produces a result.
        delays = controller(settings, "GET", f"/group/{quote(group, safe='')}/delay?{query}",
                            timeout=GROUP_DELAY_SECONDS, empty_status=504)
        return {"delays": {name: delay_ms(delays.get(name)) for name in members
                           if node_name(name) and isinstance(catalog.get(name), dict)}}

    name = args["name"]
    if name not in catalog:
        raise RequestError("node-not-found")
    query = urlencode({"timeout": DELAY_PROBE_MS, "url": settings["delay_url"]})
    value = controller(settings, "GET", f"/proxies/{quote(name, safe='')}/delay?{query}")
    return {"delay": delay_ms(value.get("delay"))}


CHAIN_ROLES = ("entry", "exit", "identity", "identity_entry")
BACKUP_FIELDS = {role + "_backup" for role in CHAIN_ROLES}


def backup_ids(value):
    return isinstance(value, list) and all(map(valid_digest, value)) and len(value) == len(set(value))


def public_location(value):
    if (isinstance(value, dict) and isinstance(value.get("country"), str)
            and re.fullmatch("[A-Z]{2}", value["country"]) and node_name(value.get("city"))
            and (value.get("region") == "" or node_name(value.get("region")))):
        return {key: value[key] for key in ("country", "region", "city")}
    return None


def public_chain(value):
    if (isinstance(value, dict) and valid_digest(value.get("entry")) and valid_digest(value.get("exit"))
            and (value.get("identity") is None or valid_digest(value["identity"]))
            and ("identity_entry" not in value or value.get("identity") and valid_digest(value["identity_entry"]))):
        result = {key: value.get(key) for key in CHAIN_ROLES if key != "identity_entry" or key in value}
        for field, validate in (("anchors", valid_digest), ("backups", backup_ids)):
            choices = value.get(field)
            if isinstance(choices, dict):
                result[field] = {k: v for k, v in choices.items() if k in CHAIN_ROLES and validate(v)}
        return result
    return None


def public_status(settings):
    try:
        process = subprocess.run([settings["status"], "--json"], stdout=subprocess.PIPE,
                                 stderr=subprocess.DEVNULL, timeout=5, check=True)
    except (OSError, subprocess.SubprocessError) as error:
        raise RequestError("status-unavailable", 503) from error
    if len(process.stdout) > REPLY_LIMIT:
        raise RequestError("invalid-backend-response", 502)
    state = json_object(process.stdout)
    fields = (
        "mode", "ready", "phase", "reason", "routing_applied", "routing_requested",
        "routing_phase", "routing_epoch", "egress_requested", "verification", "alarm",
        "dns_mode", "dns_validation", "source_recovery_cache",
    )
    public = {}
    target = urlsplit(settings.get("delay_url", ""))
    if target.scheme == "https" and target.hostname:
        public["delay_target"] = target.hostname
    if state.get("isolation_backend") == "microvm":
        public["isolation_backend"] = state["isolation_backend"]
    if public_chain(state.get("chain")):
        public["chain"] = public_chain(state["chain"])
        public["identity_ready"] = state.get("identity_ready") is True
        comparison = state.get("chain_recovery")
        if (isinstance(comparison, dict) and comparison.get("role") in (None, *CHAIN_ROLES)
                and comparison.get("result") in ("ready", "ready-ipv4", "unobserved", "unavailable", "different",
                                                 "no-candidate", "unknown-city", "matched", "responsive")):
            public["chain_recovery"] = {key: comparison.get(key) for key in ("role", "result")}
            for key in ("at", "next_retry"):
                if type(comparison.get(key)) is int and 0 < comparison[key] < 4102444800:
                    public["chain_recovery"][key] = comparison[key]
        issues = ("ok", "ok-ipv4", "ipv4", "ipv6", "ipv4-timeout", "ipv6-timeout", "dns", "unreachable",
                  "incomplete", "upstream", "entry-service", "core-service")
        checks = state.get("chain_checks")
        if (isinstance(checks, dict) and type(checks.get("at")) is int
                and checks.get("phase") in ("baseline", "live", "local") and isinstance(checks.get("checks"), dict)):
            public["chain_checks"] = dict(at=checks["at"], phase=checks["phase"], checks={
                k: v for k, v in checks["checks"].items() if k in CHAIN_ROLES and v in issues})
            city_issues = ("missing-v4", "missing-v6", "missing-both", "country-mismatch", "family-mismatch", "different")
            if isinstance(checks.get("city_issues"), dict):
                public["chain_checks"]["city_issues"] = {k: v for k, v in checks["city_issues"].items()
                                                         if k in CHAIN_ROLES and v in city_issues}
        fault = state.get("chain_fault")
        if (isinstance(fault, dict) and type(fault.get("at")) is int and fault.get("role") in CHAIN_ROLES
                and fault.get("issue") in issues and valid_digest(fault.get("node"))):
            public["chain_fault"] = {k: fault[k] for k in ("at", "role", "node", "issue")}
    auto = state.get("auto_update")
    if "chain" in public:
        public["source_schedule"] = "paused-chain"
    elif (isinstance(auto, dict) and auto.get("state") == "controlled"
          and auto.get("schedule") in ("scheduled", "queued", "waiting-stable", "waiting-health", "waiting-protection")):
        public["source_schedule"] = auto["schedule"]
    for key in fields:
        if key not in state:
            continue
        value = state[key]
        if type(value) in (bool, int) or value is None:
            public[key] = value
            continue
        item = public_state(value)
        if item is not None:
            public[key] = item
    for key, names in (
        ("authorization_lease", ("active", "remaining")),
        ("last_proxy_health", ("ok", "reason", "failure_stage", "failure_stages",
                                "failure_streak", "duration_ms", "data_plane_ok", "tun_ok",
                                "route_ok", "dns_ok", "managed_dns_ok", "application_dns_ok",
                                "dns_leaf_session", "remote_recovered_at", "dns_switched_at", "dns_survey_total",
                                "dns_survey_ok", "dns_survey_tested", "remote_leaf_ok", "alternatives_ok", "exit_check")),
        ("profile_refresh", ("result", "phase")),
        ("source_fetch", ("result", "phase", "application", "http_status")),
    ):
        record = state.get(key)
        if not isinstance(record, dict):
            continue
        item = {}
        for field in names:
            if field not in record:
                continue
            value = record[field]
            if type(value) in (bool, int):
                item[field] = value
                continue
            if field == "failure_stages" and isinstance(value, list):
                stages = [code for code in (public_state(entry) for entry in value[:8])
                          if code is not None]
                item[field] = stages
                continue
            code = public_state(value)
            if code is not None:
                item[field] = code
        if key == "profile_refresh" and record.get("reason") == "operator authorization required":
            item["reason"] = "authorization-required"
        if key == "source_fetch" and type(record.get("at")) in (int, float) and 0 < record["at"] < 4102444800:
            item["at"] = int(record["at"])
        if key in ("profile_refresh", "source_fetch"):
            issues = record.get("selection_issues")
            codes = ("choice-missing", "peer-changed", "group-unconfirmed", "group-changed",
                     "members-changed", "default-changed", "selection-unconfirmed", "cache-unconfirmed")
            if isinstance(issues, dict) and issues and all(role in ("lf-remote", "MATCH") and code in codes
                                                           for role, code in issues.items()):
                item["selection_issues"] = issues
        public[key] = item
    health = state.get("last_proxy_health")
    if isinstance(health, dict) and health.get("dns_recovery") in (
            "no-session", "incomplete", "cold-validator", "validated", "unchanged", "budget", "rolled-back"):
        public["last_proxy_health"]["dns_recovery"] = health["dns_recovery"]
    if (isinstance(health, dict) and type(health.get("dns_candidates_ok")) is int
            and 0 <= health["dns_candidates_ok"] <= 7):
        public["last_proxy_health"]["dns_candidates_ok"] = health["dns_candidates_ok"]
    if isinstance(health, dict) and valid_digest(health.get("digest")) and health.get("core_stamp"):
        public["node_generation"] = hashlib.sha256(json_bytes([health["digest"], health["core_stamp"]])).hexdigest()
    # Identify the running subscription before the independent source list
    # arrives. Ordinary snapshot refreshes keep this marker unchanged.
    source = state.get("source_trust")
    if (isinstance(source, dict) and valid_identifier(source.get("source_id"))
            and isinstance(source.get("revision"), str) and re.fullmatch("[a-f0-9]{12}", source["revision"])):
        public["node_source"] = hashlib.sha256(json_bytes([source["source_id"], source["revision"]])).hexdigest()
    # This is a historical desktop sample. Never expose target URLs, controller
    # selections or other metadata from the probe record.
    sample = state.get("application_health")
    if (public.get("mode") == "proxy" and public.get("routing_applied") == "rules"
            and isinstance(sample, dict) and isinstance(sample.get("checks"), dict)
            and type(sample.get("at")) in (int, float) and 0 < sample["at"] < 4102444800):
        checks = {key: sample["checks"][key] for key in ("rules-https", "strict-https")
                  if sample["checks"].get(key) in ("passed", "failed", "not-probed")}
        if checks:
            public["application_health"] = {"at": int(sample["at"]), "checks": checks}
            if sample.get("exit_check") in ("ready", "ready-ipv4", "different", "matched", "unavailable", "unobserved",
                                            "ipv4-unavailable", "ipv6-unavailable", "unknown-city"):
                public["application_health"]["exit_check"] = sample["exit_check"]
            if type(sample.get("alternatives_ok")) is int and 0 <= sample["alternatives_ok"] <= 5:
                public["application_health"]["alternatives_ok"] = sample["alternatives_ok"]
            recovered = sample.get("recovered_at")
            if type(recovered) in (int, float) and 0 < recovered <= sample["at"]:
                public["application_health"]["recovered_at"] = int(recovered)
    if (public.get("ready") is True or public.get("mode") == "blocked") and settings.get("authorization"):
        public["speed_binding"] = speed_binding(settings)
    return public


def speed_binding(settings):
    spec = importlib.util.spec_from_file_location("speed_authorization", settings["authorization"])
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module.speed_binding(public_snapshot=True)


def path_delay_result(value):
    if not isinstance(value, dict):
        raise RequestError("invalid-backend-response", 502)
    if value.get("error") in ("overlapping-chain-endpoints", "chain-node-unavailable"):
        return {"error": value["error"]}
    result = {"delay": delay_ms(value.get("delay"))}
    if value.get("attempts") == 2:
        result["fallback"] = True
        if value.get("primary") in ("timeout", "transport", "tls-certificate"):
            result["primary"] = value["primary"]
    if not result["delay"] and value.get("reason") in ("timeout", "transport", "tls-certificate", "policy",
                                                       "failed", "dns", "dial", "http-status", "node-auth",
                                                       "session-unavailable", "budget"):
        result["reason"] = value["reason"]
    return result


def recovery_delay_result(value):
    # A running core from the previous generation can still return milliseconds.
    result = path_delay_result({"delay": value} if type(value) is int else value)
    if "error" in result:
        raise RequestError("invalid-backend-response", 502)
    if not result["delay"]:
        result.setdefault("reason", "session-unavailable")
    return result


def speed_result(value, args):
    if isinstance(value, dict):
        status = value.get("status")
        reason = value.get("reason")
        if status in ("failed", "cancelled", "timeout"):
            result = {"status": status}
            if status == "failed" and reason in ("connect", "tls", "http", "rate-limit", "forbidden",
                                                 "interrupted", "invalid", "unsupported"):
                result["reason"] = reason
            return result
        size = (4 if args["sample"] == "single" else 1) << 20
        if args["direction"] == "upload":
            size //= 2
        elapsed, setup = value.get("elapsed_ms"), value.get("setup_ms")
        # Accept only an entire test or its separately verified first request.
        short = args["sample"] == "single" and reason in ("budget", "timeout", "interrupted")
        if short:
            size //= 16
        if (status == "ok" and (short or reason is None) and type(value.get("bytes")) is int and value["bytes"] == size
                and all(type(n) in (int, float) and 0 <= n <= 22000 and math.isfinite(n)
                        for n in (elapsed, setup)) and elapsed > 0):
            result = {"status": "ok", "bytes": size, "setup_ms": round(setup, 1),
                      "elapsed_ms": elapsed, "mbps": size * 8 / (elapsed * 1000)}
            if short:
                result["reason"] = reason
            return result
    raise RequestError("invalid-backend-response", 502)


def valid_identifier(value):
    return isinstance(value, str) and bool(SOURCE_ID.fullmatch(value))


def valid_digest(value):
    return isinstance(value, str) and bool(DIGEST.fullmatch(value))


def https_url(value):
    return isinstance(value, str) and value.startswith("https://") and len(value) <= 8192


def validate_action(action, args):
    if action in ("source.refresh", "proxy.on", "proxy.off", "source.list", "egress.list",
                  "status", "nodes.list", "routing.summary", "chain.list"):
        required, optional = {}, {}
    elif action in ("source.use", "source.revoke"):
        required, optional = {"id": valid_identifier}, {}
    elif action == "source.import":
        required = {"id": valid_identifier}
        optional = {"url": https_url, "definition": lambda value: isinstance(value, dict), "revision": valid_digest}
    elif action == "proxy.routing":
        required, optional = {"mode": lambda value: value in ("rules", "proxy-only")}, {
            "egress": valid_digest, "binding": valid_digest,
            "chain": lambda value: value in ("on", "off", "keep"), "entry": valid_digest, "exit": valid_digest,
            "identity": lambda value: value == "follow" or valid_digest(value),
            "identity_entry": lambda value: value == "follow" or valid_digest(value),
            **dict.fromkeys(BACKUP_FIELDS, backup_ids)}
    elif action == "proxy.recover":
        required, optional = {"cached": lambda value: type(value) is bool}, {}
    elif action == "egress.use":
        required, optional = {"id": valid_digest}, {"binding": valid_digest}
    elif action == "egress.delay":
        required, optional = {"binding": valid_digest}, {"id": valid_digest}
    elif action == "nodes.use":
        required, optional = {"group": node_name, "name": node_name}, {}
    elif action == "nodes.delay":
        required, optional = {"name": node_name}, {"recovery": lambda value: type(value) is bool}
    elif action == "nodes.delay-group":
        required, optional = {"group": node_name}, {"recovery": lambda value: type(value) is bool}
    elif action == "speed.measure":
        if "entry" in args:
            required = {"generation": valid_digest, "binding": valid_digest, "entry": valid_digest,
                        "sample": lambda s: s == "batch", "direction": lambda d: d in ("download", "upload", "delay", "web-delay")}
            optional = {"exit": valid_digest}
        else:
            required = {"generation": valid_digest, "sample": lambda s: s in ("single", "batch"),
                        "direction": lambda d: d in ("download", "upload") or d == "delay" and "id" in args}
            required.update({"id": valid_digest, "binding": valid_digest} if "id" in args else {"name": node_name})
            optional = {}
        if args.get("direction") == "delay" and args.get("sample") == "batch":
            optional["more"] = lambda ids: isinstance(ids, list) and 1 <= len(ids) <= 11 and all(map(valid_digest, ids))
    else:
        raise RequestError("unknown-action", 404)

    if (not required.keys() <= args.keys() <= required.keys() | optional.keys()
            or any(not (required | optional)[key](value) for key, value in args.items())):
        raise RequestError("invalid-request")
    if action == "source.import" and ("url" in args) == ("definition" in args):
        raise RequestError("invalid-request")
    if action == "proxy.routing" and "chain" in args:
        if ("binding" not in args or ("entry" in args) != (args["chain"] == "on")
                or ("exit" in args) != (args["chain"] == "on")
                or args.get("identity") == "follow" and args.get("identity_entry") not in (None, "follow")
                or ({"identity", "identity_entry"} | BACKUP_FIELDS) & args.keys() and args["chain"] == "off"
                or "egress" in args and (args["chain"] != "off" or args["mode"] != "proxy-only")):
            raise RequestError("invalid-request")
    elif action == "proxy.routing" and (set(CHAIN_ROLES) & args.keys() or BACKUP_FIELDS & args.keys()
                                        or ("egress" in args) != (args["mode"] == "proxy-only")):
        raise RequestError("egress-required", 409)


def perform(settings, action, args, *, session=None):
    validate_action(action, args)
    if action == "status":
        return public_status(settings)
    if action == "routing.summary":
        return rule_egress(settings)
    if action.startswith("nodes."):
        return node_action(settings, action, args)
    return broker(action, args, session)


def sanitized_result(action, value):
    if action in ("status", "nodes.list", "nodes.use", "nodes.delay", "nodes.delay-group"):
        return value
    if action == "source.list":
        if not isinstance(value, dict) or not isinstance(value.get("sources"), list):
            raise RequestError("invalid-backend-response", 502)
        public = {key: public_state(value.get(key))
                  for key in ("selected", "active_source", "verification")}
        public["sources"] = [
            {"id": item["id"], "revision": item["revision"],
             "settled_digest": item.get("settled_digest")
             if valid_digest(item.get("settled_digest")) else None}
            for item in value["sources"] if isinstance(item, dict)
            and valid_identifier(item.get("id")) and valid_digest(item.get("revision"))
        ]
        return public
    if action in ("egress.list", "chain.list"):
        if (not isinstance(value, dict) or not valid_digest(value.get("binding"))
                or not isinstance(value.get("nodes"), list)):
            raise RequestError("invalid-backend-response", 502)
        nodes = [{"id": item["id"],
                  "name": item["name"] if node_name(item.get("name")) else None,
                  "protocol": item["protocol"] if node_name(item.get("protocol")) else None,
                  **({"source": item["source"], "location": public_location(item.get("location"))}
                     if action == "chain.list" and valid_identifier(item.get("source")) else {})}
                 for item in value["nodes"] if isinstance(item, dict) and valid_digest(item.get("id"))]
        result = {"binding": value["binding"], "nodes": nodes}
        if action == "chain.list":
            if value.get("mode") not in ("rules", "proxy-only") or not valid_identifier(value.get("source")):
                raise RequestError("invalid-backend-response", 502)
            result.update(mode=value["mode"], source=value["source"], chain=public_chain(value.get("chain")))
            if isinstance(value.get("observed"), dict):
                result["observed"] = {role: public_location(city) for role, city in value["observed"].items()
                                      if role in CHAIN_ROLES}
            result["geolocation"] = "IP Geolocation by DB-IP (https://db-ip.com)"
            for field in ("single_egress", "identity_preference", "identity_entry_preference"):
                if valid_digest(value.get(field)):
                    result[field] = value[field]
        return result
    if action == "egress.delay":
        if (not isinstance(value, dict) or not valid_digest(value.get("binding"))
                or not isinstance(value.get("delays"), dict)):
            raise RequestError("invalid-backend-response", 502)
        return {"binding": value["binding"], "delays": {identity: delay_ms(delay)
                for identity, delay in value["delays"].items() if valid_digest(identity)}}
    if action == "routing.summary":
        if not isinstance(value, dict):
            raise RequestError("invalid-backend-response", 502)
        public = {}
        for key in ("group", "node", "type"):
            if node_name(value.get(key)):
                public[key] = value[key][:256]
        if type(value.get("delay")) is int and 0 < value["delay"] <= 60000:
            public["delay"] = value["delay"]
        return public
    item = public_state(value.get("result")) if isinstance(value, dict) else None
    return {"result": item} if item is not None else {}


def session_time():
    return time.clock_gettime(time.CLOCK_BOOTTIME)


class Sessions:
    def __init__(self):
        self.lock = threading.Lock()
        self.pair_codes = {}
        self.tokens = {}
        self.failures = collections.deque(maxlen=15)
        self.starting_until = session_time() + STARTUP_SECONDS
        self.stopped = False
        self.transfers = {}

    def prune(self, now):
        self.pair_codes = {key: until for key, until in self.pair_codes.items() if until > now}
        self.tokens = {key: until for key, until in self.tokens.items() if until > now}
        while self.failures and self.failures[0] + 60 <= now:
            self.failures.popleft()

    def live(self):
        with self.lock:
            return self._live(session_time())

    def _live(self, now):
        self.prune(now)
        if not (self.starting_until > now or self.pair_codes or self.tokens):
            self.stopped = True
        return not self.stopped

    def new_pair(self):
        with self.lock:
            now = session_time()
            if not self._live(now):
                raise RequestError("console-stopped")
            code = secrets.token_urlsafe(24)
            self.pair_codes = {code: now + PAIR_SECONDS}
            # Only the newest generated code and the single token it later
            # produces may remain valid.
            self.tokens.clear()
            self.starting_until = 0
            return code

    def revoke(self):
        with self.lock:
            self.pair_codes.clear()
            self.tokens.clear()
            self.stopped = True

    def pair(self, code):
        with self.lock:
            now = session_time()
            self.prune(now)
            if len(self.failures) == self.failures.maxlen:
                raise RequestError("pair-rate-limit", 429)
            match = next((key for key in self.pair_codes if hmac.compare_digest(key, code)), None)
            if match is None:
                self.failures.append(now)
                raise RequestError("invalid-pairing-code", 401)
            del self.pair_codes[match]
            self.tokens = {secrets.token_urlsafe(32): now + SESSION_SECONDS}
            return next(iter(self.tokens))

    def authorize(self, token):
        with self.lock:
            self.prune(session_time())
            if not any(hmac.compare_digest(key, token) for key in self.tokens):
                raise RequestError("session-required", 401)

    @contextmanager
    def transfer(self, token):
        ticket = secrets.token_hex(32)
        with self.lock:
            self.prune(session_time())
            if token not in self.tokens:
                raise RequestError("session-required", 401)
            if len(self.transfers) >= 4:
                raise RequestError("controller-busy", 409)
            self.transfers[ticket] = (token, False)
        try:
            yield ticket
        finally:
            with self.lock:
                self.transfers.pop(ticket, None)

    def transferring(self, ticket, *, claim=False):
        with self.lock:
            self.prune(session_time())
            token, claimed = self.transfers.get(ticket, (None, False))
            if token not in self.tokens or claim and claimed:
                return False
            if claim:
                self.transfers[ticket] = (token, True)
            return True


class LimitedThreads(socketserver.ThreadingMixIn):
    daemon_threads = True

    def __init__(self, *args, limit, **kwargs):
        self.slots = threading.BoundedSemaphore(limit)
        super().__init__(*args, **kwargs)

    def process_request(self, request, address):
        if not self.slots.acquire(blocking=False):
            self.shutdown_request(request)
            return
        try:
            super().process_request(request, address)
        except BaseException:
            self.slots.release()
            raise

    def process_request_thread(self, request, address):
        try:
            super().process_request_thread(request, address)
        finally:
            self.slots.release()

    def handle_error(self, request, address):
        # Tracebacks from malformed client input could include credentials.
        pass


class LocalHTTP(LimitedThreads, HTTPServer):
    allow_reuse_address = False
    timeout = 0.5

    def __init__(self, *args, **kwargs):
        self.preferences_lock = threading.Lock()
        super().__init__(*args, **kwargs)


class PairSocket(LimitedThreads, socketserver.UnixStreamServer):
    daemon_threads = False


class SpeedHandler(socketserver.BaseRequestHandler):
    def handle(self):
        self.request.settimeout(2)
        _, uid, _ = struct.unpack("3i", self.request.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, 12))
        if uid != 0:
            return
        with self.request.makefile("rb") as reader:
            command = reader.readline(72)
        if re.fullmatch(rb"speed [0-9a-f]{64}\n", command):
            if self.server.sessions.transferring(command[6:-1].decode(), claim=True):
                self.request.sendall(b"ok\n")


class PairHandler(socketserver.BaseRequestHandler):
    def handle(self):
        self.request.settimeout(2)
        _, uid, _ = struct.unpack("3i", self.request.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, 12))
        if uid != os.getuid():
            return
        with self.request.makefile("rb") as reader:
            command = reader.readline(8)
        if command == b"revoke\n":
            self.server.sessions.revoke()
            self.request.sendall(json_bytes({"ok": True}) + b"\n")
            return
        if command != b"pair\n":
            return
        try:
            code = self.server.sessions.new_pair()
        except RequestError as error:
            self.request.sendall(json_bytes({"error": error.code}) + b"\n")
            return
        response = {"url": self.server.origin, "code": code, "console": os.path.realpath(__file__)}
        assets = getattr(self.server, "assets_path", None)
        if assets:
            response["assets"] = assets
        self.request.sendall(json_bytes(response) + b"\n")


class Handler(BaseHTTPRequestHandler):
    def setup(self):
        self.request.settimeout(5)
        super().setup()

    def log_message(self, *args):
        pass

    def log_error(self, *args):
        pass

    def send_error(self, code, *unused):
        self.reply(code, {"ok": False, "error": "invalid-http-request"})

    def reply(self, code, body, content_type="application/json; charset=utf-8"):
        data = json_bytes(body) if isinstance(body, dict) else body
        self.send_response_only(code)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Connection", "close")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Security-Policy",
                         "default-src 'none'; script-src 'self'; style-src 'self'; connect-src 'self'; "
                         "img-src 'self'; base-uri 'none'; frame-ancestors 'none'; form-action 'self'")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Cross-Origin-Resource-Policy", "same-origin")
        self.send_header("Cross-Origin-Opener-Policy", "same-origin")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        self.wfile.write(data)
        self.close_connection = True

    def one(self, key):
        values = self.headers.get_all(key, ())
        return values[0] if len(values) == 1 else None

    def verify_host(self):
        if self.one("Host") != self.server.expected_host:
            raise RequestError("wrong-host", 421)

    def verify_token(self):
        token = self.one("Authorization")
        if not token or not token.startswith("Bearer ") or not SECRET.fullmatch(token[7:]):
            raise RequestError("session-required", 401)
        self.server.sessions.authorize(token[7:])
        return token[7:]

    def measure_speed(self, token, args):
        validate_action("speed.measure", args)
        settings = self.server.settings
        status = public_status(settings)
        recovery = status.get("mode") == "blocked"
        mode = status.get("routing_requested") if recovery else status.get("routing_applied")
        if (not (recovery or status.get("mode") == "proxy" and status.get("ready") is True)
                or mode not in ("proxy-only", "rules")
                or ("entry" not in args and (status.get("chain") or ("id" in args) != (mode == "proxy-only")))
                or recovery and args["direction"] == "web-delay"
                or status.get("speed_binding") != args["generation"]):
            raise RequestError("controller-denied", 409)
        if "name" in args and not speed_leaf(node_catalog(settings).get(args["name"])):
            raise RequestError("node-not-found", 409)
        with self.server.sessions.transfer(token) as ticket:
            def active():
                return (self.server.sessions.transferring(ticket)
                        and not select.select([self.connection], [], [], 0)[0])
            value = broker("speed.measure", {**args, "ticket": ticket}, self.server.session, active=active)
            if not active() or speed_binding(settings) != args["generation"]:
                raise RequestError("speed-cancelled", 409)
            if args["direction"] in ("delay", "web-delay"):
                if "more" in args:
                    rows = value.get("results")
                    if not isinstance(rows, list) or len(rows) != 1 + len(args["more"]):
                        raise RequestError("invalid-backend-response", 502)
                    return {"results": [path_delay_result(row) for row in rows]}
                return path_delay_result(value)
            return speed_result(value, args)

    def post_data(self):
        if self.headers.get_all("Transfer-Encoding"):
            raise RequestError("invalid-request")
        if self.one("Content-Type") != "application/json":
            raise RequestError("expected-json", 415)
        length = self.one("Content-Length")
        if not length or not re.fullmatch(r"[0-9]{1,5}", length) or not 0 < int(length) <= REQUEST_LIMIT:
            raise RequestError("invalid-request-length", 413)
        data = self.rfile.read(int(length))
        if len(data) != int(length):
            raise RequestError("invalid-request")
        return json_object(data)

    def asset(self, url):
        name, content_type = ASSETS[url]
        directory = asset_directory(self.server.settings, self.server.asset_directory)
        try:
            return (directory / name).read_bytes(), content_type
        except OSError:
            if url in self.server.assets:
                return self.server.assets[url]
            raise RequestError("not-found", 404)

    def do_GET(self):
        try:
            self.verify_host()
            if self.path == "/":
                data, content_type = self.asset("/")
                self.reply(200, render_index(data, self.server.preferences), content_type)
                return
            if self.path in ASSETS:
                data, content_type = self.asset(self.path)
                self.reply(200, data, content_type)
                return
            if self.path == "/api/preferences":
                self.reply(200, {"ok": True, "result": self.server.preferences})
                return
            action = READ_ACTIONS.get(self.path)
            if not action:
                raise RequestError("not-found", 404)
            self.verify_token()
            self.verify_session()
            result = sanitized_result(action, perform(self.server.settings, action, {}, session=self.server.session))
            self.reply(200, {"ok": True, "result": result})
        except RequestError as error:
            self.reply(error.status, {"ok": False, "error": error.code})

    def do_POST(self):
        try:
            self.verify_host()
            if self.one("Origin") != self.server.origin:
                raise RequestError("wrong-origin", 403)
            if self.path == "/api/pair":
                data = self.post_data()
                code = data.get("code")
                if data.keys() != {"code"} or not isinstance(code, str) or not SECRET.fullmatch(code):
                    raise RequestError("invalid-pairing-code", 401)
                self.verify_session()
                result = {"token": self.server.sessions.pair(code), "expires_in": SESSION_SECONDS}
            elif self.path == "/api/preferences":
                self.verify_token()
                data = self.post_data()
                if (not {"palette", "appearance", "language"} <= data.keys() <= DEFAULT_PREFERENCES.keys()
                        or data.get("palette") not in PALETTES
                        or data.get("appearance") not in APPEARANCES
                        or data.get("language") not in LANGUAGES
                        or ("background" in data and data["background"] not in BACKGROUNDS)):
                    raise RequestError("invalid-request")
                if self.server.preferences_path is None:
                    raise RequestError("preferences-unavailable", 500)
                self.verify_session()
                with self.server.preferences_lock:
                    result = dict(data)
                    result.setdefault("background", self.server.preferences["background"])
                    try:
                        save_preferences(self.server.preferences_path, result)
                    except OSError as error:
                        raise RequestError("preferences-unavailable", 500) from error
                    self.server.preferences = result
            elif self.path == "/api/action":
                token = self.verify_token()
                data = self.post_data()
                action = data.pop("action", None)
                if not isinstance(action, str) or action in READ_ACTIONS.values():
                    raise RequestError("invalid-request")
                if (action == "egress.use" or action == "proxy.routing" and data.get("mode") == "proxy-only") \
                        and "binding" not in data:
                    raise RequestError("egress-selection-changed", 409)
                self.verify_session()
                if action == "speed.measure":
                    result = self.measure_speed(token, data)
                else:
                    result = sanitized_result(action, perform(self.server.settings, action, data, session=self.server.session))
            else:
                raise RequestError("not-found", 404)
            self.reply(200, {"ok": True, "result": result})
        except RequestError as error:
            self.reply(error.status, {"ok": False, "error": error.code})

    def verify_session(self):
        active = local_session_active(self.server.settings, self.server.session) if self.server.session else False
        if active is None:
            raise RequestError("session-check-unavailable", 503)
        if not active:
            self.server.sessions.revoke()
            raise RequestError("session-required", 401)


def session_property(settings, session, key):
    try:
        process = subprocess.run(
            [settings["loginctl"], "show-session", session, "--property", key, "--value"],
            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=2, check=True,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    value = process.stdout.decode("ascii", errors="replace").strip()
    return value if re.fullmatch(r"[a-zA-Z0-9_-]{1,40}", value) else None


def local_session_active(settings, identity):
    """Return None when logind cannot determine the session state."""
    try:
        process = subprocess.run(
            [settings["loginctl"], "show-session", "--all", "-p", "Active", "-p", "Remote", "-p", "LockedHint",
             "-p", "User", "-p", "Seat", "-p", "Type", "--", identity],
            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=2, check=True, text=True,
        )
    except subprocess.CalledProcessError:
        # A logged-out session cannot be queried. Confirm that it disappeared
        # so a temporary D-Bus failure does not revoke a live session.
        sessions = listed_sessions(settings)
        if sessions is not None and all(record.get("session") != identity for record in sessions):
            return False
        return None
    except (OSError, subprocess.TimeoutExpired):
        return None
    fields = dict(line.split("=", 1) for line in process.stdout.splitlines() if "=" in line)
    if not {"User", "Seat", "Remote", "Active", "LockedHint", "Type"} <= fields.keys():
        return None
    return (fields.get("User") == str(settings["desktop_uid"]) and bool(fields.get("Seat"))
            and fields.get("Remote") == "no" and fields.get("Active") == "yes"
            and fields.get("LockedHint") == "no" and fields.get("Type") in ("wayland", "x11"))


def runtime_directory(uid):
    # A terminal can run outside logind (user-manager scope, SSH, tmux). The
    # private socket directory does not need a login session; fall back to a
    # checked per-UID directory under /tmp only when the runtime dir is absent.
    candidates = [
        Path(f"/run/user/{uid}/mihomo-console"),
        Path(tempfile.gettempdir()) / f"mihomo-console-{uid}",
    ]
    for path in candidates:
        try:
            path.mkdir(mode=0o700, parents=True, exist_ok=True)
        except OSError:
            continue
        info = path.lstat()
        if (stat.S_ISDIR(info.st_mode) and info.st_uid == uid
                and stat.S_IMODE(info.st_mode) == 0o700):
            return path
    raise RequestError("unsafe-runtime-directory")


def preferences_path(uid):
    candidates = []
    state_home = os.environ.get("XDG_STATE_HOME")
    if state_home and os.path.isabs(state_home):
        candidates.append(Path(state_home) / "mihomo-ui" / "preferences.json")
    try:
        home = Path.home()
    except RuntimeError:
        home = None
    if home is not None and home.is_absolute():
        candidates.append(home / ".local" / "state" / "mihomo-ui" / "preferences.json")
    try:
        candidates.append(runtime_directory(uid) / "preferences.json")
    except RequestError:
        pass
    for path in candidates:
        try:
            path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            info = path.parent.lstat()
        except OSError:
            continue
        if (stat.S_ISDIR(info.st_mode) and info.st_uid == uid
                and stat.S_IMODE(info.st_mode) & 0o077 == 0):
            return path
    raise RequestError("unsafe-state-directory")


def load_preferences(path):
    try:
        value = json.loads(path.read_bytes(), object_pairs_hook=strict_object)
    except (OSError, ValueError, RecursionError):
        return dict(DEFAULT_PREFERENCES)
    if (not isinstance(value, dict)
            or not {"palette", "appearance"} <= set(value) <= set(DEFAULT_PREFERENCES)
            or value.get("palette") not in PALETTES
            or value.get("appearance") not in APPEARANCES):
        return dict(DEFAULT_PREFERENCES)
    language = value.get("language")
    background = value.get("background")
    return {
        "palette": value["palette"],
        "appearance": value["appearance"],
        "language": language if language in LANGUAGES else DEFAULT_PREFERENCES["language"],
        "background": background if background in BACKGROUNDS else DEFAULT_PREFERENCES["background"],
    }


def save_preferences(path, preferences):
    data = json_bytes(preferences)
    descriptor, temporary = tempfile.mkstemp(prefix=".preferences-", dir=str(path.parent))
    try:
        with os.fdopen(descriptor, "wb") as file:
            file.write(data)
            file.flush()
            os.fsync(file.fileno())
        os.chmod(temporary, 0o600)
        os.replace(temporary, path)
    finally:
        try:
            os.unlink(temporary)
        except FileNotFoundError:
            pass


def asset_directory(settings, fallback):
    configured = settings.get("assets")
    if not configured:
        return fallback
    try:
        current = json.loads(CURRENT_SETTINGS.read_bytes())
    except (OSError, ValueError):
        current = None
    if isinstance(current, dict):
        candidate = Path(str(current.get("assets", "")))
        if candidate.is_dir():
            return candidate
    return Path(configured)


def settings_are_current(settings):
    try:
        current = json.loads(CURRENT_SETTINGS.read_bytes())
    except (OSError, ValueError):
        return True
    if not isinstance(current, dict):
        return True
    console = current.get("console")
    if isinstance(console, str) and os.path.realpath(console) != os.path.realpath(__file__):
        return False
    return True


def terminate_console_server(path):
    target = os.fsencode(str(path))
    for entry in Path("/proc").iterdir():
        if not entry.name.isdigit():
            continue
        pid = int(entry.name)
        if pid == os.getpid():
            continue
        try:
            if entry.stat().st_uid != os.getuid():
                continue
            arguments = (entry / "cmdline").read_bytes().split(b"\0")
        except OSError:
            continue
        if arguments and arguments[-1] == b"":
            arguments.pop()
        if target not in arguments or b"_serve" not in arguments:
            continue
        try:
            os.kill(pid, signal.SIGTERM)
        except OSError:
            continue
        deadline = time.monotonic() + 2
        while time.monotonic() < deadline:
            if not (entry / "cmdline").exists():
                break
            time.sleep(.05)
        else:
            try:
                os.kill(pid, signal.SIGKILL)
            except OSError:
                pass
    try:
        info = path.lstat()
        if stat.S_ISSOCK(info.st_mode) and info.st_uid == os.getuid():
            path.unlink()
    except FileNotFoundError:
        pass


def listed_sessions(settings):
    try:
        process = subprocess.run(
            [settings["loginctl"], "list-sessions", "--json=short"],
            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=2, check=True,
        )
        sessions = json.loads(process.stdout)
    except (OSError, subprocess.SubprocessError, ValueError):
        return None
    if isinstance(sessions, list) and all(isinstance(record, dict) and isinstance(record.get("session"), str)
                                          for record in sessions):
        return sessions
    return None


def temporary_session(settings):
    identity = session_property(settings, "self", "Id")
    if identity:
        return identity if local_session_active(settings, identity) else None

    # A terminal started by the user manager may be outside the login scope.
    # Resolve that case only when this user has one unambiguous local seat.
    choices = []
    for record in listed_sessions(settings) or []:
        if record.get("uid") != settings["desktop_uid"] or not record.get("seat"):
            continue
        identity = record["session"]
        if re.fullmatch(r"[a-zA-Z0-9_-]{1,40}", identity) and local_session_active(settings, identity):
            choices.append(identity)
    return choices[0] if len(choices) == 1 else None


@contextmanager
def terminal_authorization(settings, action, args):
    admin = (action in ("source.import", "source.revoke", "source.use", "proxy.on", "proxy.off", "proxy.routing")
             or action == "proxy.recover" and not args["cached"])
    if not admin:
        yield
        return
    # A terminal launched from a user-manager scope can be outside logind.
    # Keep graphical logins on their native Polkit agent, but let a sessionless
    # tty start pkttyagent so this exact process can still be authorized.
    if session_property(settings, "self", "Type") not in (None, "tty"):
        yield
        return
    try:
        terminal_fd = os.open("/dev/tty", os.O_RDWR | os.O_CLOEXEC)
    except OSError:
        yield
        return
    with os.fdopen(terminal_fd, "r+b", buffering=0) as terminal:
        # Polkit requires the process start time together with its numeric PID.
        fields = Path("/proc/self/stat").read_text().rsplit(")", 1)[1].split()
        agent = None
        read_fd, write_fd = os.pipe()
        try:
            try:
                agent = subprocess.Popen(
                    [settings["pkttyagent"], "--process", f"{os.getpid()},{fields[19]}",
                     "--notify-fd", str(write_fd), "--fallback"],
                    stdin=terminal, stdout=terminal, stderr=terminal, pass_fds=(write_fd,),
                )
            finally:
                os.close(write_fd)
            select.select([read_fd], [], [], 3)
            yield
        finally:
            os.close(read_fd)
            if agent is not None and agent.poll() is None:
                agent.terminate()
                try:
                    agent.wait(timeout=3)
                except subprocess.TimeoutExpired:
                    agent.kill()
                    agent.wait()


def start_user_service(settings, name, command, *, exit_type="main"):
    # The user manager owns the cgroup even if the launching terminal closes.
    environment = [f"--setenv={key}={os.environ[key]}" for key in (
        "WAYLAND_DISPLAY", "DISPLAY", "XAUTHORITY", "XDG_CURRENT_DESKTOP",
        "XDG_SESSION_TYPE", "XDG_STATE_HOME",
    ) if key in os.environ]
    subprocess.run(
        [settings["systemd_run"], "--user", "--quiet", "--collect", "--service-type=exec",
         "--expand-environment=no", f"--unit={name}-{secrets.token_hex(8)}.service",
         f"--property=ExitType={exit_type}", *environment, "--", *command],
        stdin=subprocess.DEVNULL, timeout=STARTUP_SECONDS, check=True,
    )


def open_browser(settings, url):
    browser = settings.get("browser")
    if browser and (os.environ.get("WAYLAND_DISPLAY") or os.environ.get("DISPLAY")):
        try:
            # Give a newly launched browser its own service lifetime.
            start_user_service(settings, "mihomo-webui-browser", [browser, url], exit_type="cgroup")
        except (OSError, subprocess.SubprocessError):
            pass


@contextmanager
def console_tray(web):
    try:
        import gi
        gi.require_version("Gtk", "3.0")
        gi.require_version("AyatanaAppIndicator3", "0.1")
        from gi.repository import AyatanaAppIndicator3, GLib, Gtk
    except (ImportError, ValueError):
        yield None
        return
    if not Gtk.init_check()[0]:
        yield None
        return

    def open_webui(_item):
        active = local_session_active(web.settings, web.session)
        if active is False:
            web.sessions.revoke()
        if active and web.sessions.live():
            open_browser(web.settings, web.origin)

    menu = Gtk.Menu()
    for label, callback in (("Open WebUI", open_webui), ("Exit", lambda _item: web.sessions.revoke())):
        item = Gtk.MenuItem.new_with_label(label)
        item.connect("activate", callback)
        menu.append(item)
    menu.show_all()

    indicator = AyatanaAppIndicator3.Indicator.new(
        "mihomo-webui", "network-vpn-symbolic", AyatanaAppIndicator3.IndicatorCategory.APPLICATION_STATUS,
    )
    indicator.set_title("Mihomo WebUI")
    indicator.set_menu(menu)
    indicator.set_status(AyatanaAppIndicator3.IndicatorStatus.ACTIVE)
    try:
        yield GLib
    finally:
        indicator.set_status(AyatanaAppIndicator3.IndicatorStatus.PASSIVE)


def run_console(web):
    next_check = 0

    def live():
        nonlocal next_check
        now = time.monotonic()
        if now >= next_check:
            if not settings_are_current(web.settings):
                print("Mihomo WebUI: console generation changed", file=sys.stderr)
                web.sessions.revoke()
            elif local_session_active(web.settings, web.session) is False:
                print("Mihomo WebUI: desktop session locked or inactive", file=sys.stderr)
                web.sessions.revoke()
            next_check = now + 8
        return web.sessions.live()

    with console_tray(web) as glib:
        if glib is None:
            while live():
                web.handle_request()
            return

        loop = glib.MainLoop()

        def check_lifetime():
            if not live():
                loop.quit()
            return glib.SOURCE_CONTINUE

        def handle_http(_channel, _condition):
            if web.sessions.live():
                web.handle_request()
            else:
                loop.quit()
            return glib.SOURCE_CONTINUE

        channel = glib.IOChannel.unix_new(web.fileno())
        listener = glib.io_add_watch(channel, glib.PRIORITY_DEFAULT, glib.IO_IN, handle_http)
        watchdog = glib.timeout_add(250, check_lifetime)
        try:
            if live():
                loop.run()
        finally:
            glib.source_remove(watchdog)
            glib.source_remove(listener)


def perform_serve(settings, control_path, session):
    libc = ctypes.CDLL(None, use_errno=True)
    if libc.prctl(38, 1, 0, 0, 0) != 0:  # PR_SET_NO_NEW_PRIVS
        raise OSError(ctypes.get_errno(), "cannot restrict service privileges")
    os.umask(0o077)
    with LocalHTTP(("127.0.0.1", 0), Handler, limit=12) as web:
        assets = Path(settings["assets"])
        web.asset_directory = assets
        web.index_template = (assets / "index.html").read_bytes()
        web.assets = {url: ((assets / name).read_bytes(), content_type)
                      for url, (name, content_type) in ASSETS.items() if url != "/"}
        web.expected_host = f"127.0.0.1:{web.server_port}"
        web.origin = f"http://{web.expected_host}"
        web.sessions = Sessions()
        web.settings = settings
        web.session = session
        try:
            web.preferences_path = preferences_path(settings["desktop_uid"])
            web.preferences = load_preferences(web.preferences_path)
        except (OSError, RequestError):
            web.preferences_path = None
            web.preferences = dict(DEFAULT_PREFERENCES)
        callback = f"\0lf-mihomo-speed-{os.getuid()}-{os.getpid()}"
        with PairSocket(callback, SpeedHandler, limit=5) as speed, PairSocket(str(control_path), PairHandler, limit=2) as ipc:
            identity = control_path.lstat()
            serving = False
            try:
                control_path.chmod(0o600)
                ipc.origin = web.origin
                ipc.sessions = web.sessions
                ipc.assets_path = os.path.realpath(settings["assets"])
                speed.sessions = web.sessions
                threading.Thread(target=speed.serve_forever, kwargs={"poll_interval": 0.1}, daemon=True).start()
                threading.Thread(target=ipc.serve_forever, kwargs={"poll_interval": 0.1}, daemon=True).start()
                serving = True
                run_console(web)
            finally:
                web.sessions.revoke()
                try:
                    current = control_path.lstat()
                    if (current.st_ino, current.st_dev) == (identity.st_ino, identity.st_dev):
                        control_path.unlink()
                except FileNotFoundError:
                    pass
                finally:
                    if serving:
                        ipc.shutdown()
                        speed.shutdown()


def pair_code(path):
    with socket.socket(socket.AF_UNIX) as sock:
        sock.settimeout(2)
        sock.connect(str(path))
        _, uid, _ = struct.unpack("3i", sock.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, 12))
        if uid != os.getuid():
            raise RequestError("unsafe-runtime-directory")
        sock.sendall(b"pair\n")
        with sock.makefile("rb") as reader:
            response = json_object(reader.readline(1024))
        if response.get("error") == "console-stopped":
            raise RequestError("console-stopped")
        if not re.fullmatch(r"http://127\.0\.0\.1:[0-9]{1,5}", response.get("url", "")):
            raise RequestError("invalid-backend-response")
        if not SECRET.fullmatch(response.get("code", "")):
            raise RequestError("invalid-backend-response")
        return response


def revoke_code(path):
    with socket.socket(socket.AF_UNIX) as sock:
        sock.settimeout(2)
        sock.connect(str(path))
        _, uid, _ = struct.unpack("3i", sock.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, 12))
        if uid != os.getuid():
            raise RequestError("unsafe-runtime-directory")
        sock.sendall(b"revoke\n")
        with sock.makefile("rb") as reader:
            response = json_object(reader.readline(1024))
        if response.get("ok") is not True:
            raise RequestError("invalid-backend-response")


def revoke_console(settings):
    session = temporary_session(settings)
    if not session:
        raise RequestError("local-session-required")
    path = runtime_directory(settings["desktop_uid"]) / f"session-{session}.sock"
    try:
        info = path.lstat()
    except FileNotFoundError:
        print("Mihomo WebUI: no active console session")
        return
    if not stat.S_ISSOCK(info.st_mode) or info.st_uid != settings["desktop_uid"]:
        raise RequestError("unsafe-runtime-directory")
    try:
        revoke_code(path)
    except (FileNotFoundError, ConnectionRefusedError):
        print("Mihomo WebUI: no active console session")
        return
    print("Mihomo WebUI: all paired sessions revoked")


def launch(settings_file, settings):
    uid = settings["desktop_uid"]
    session = temporary_session(settings)
    if not session:
        raise RequestError("local-session-required")
    directory = runtime_directory(uid)
    key = f"session-{session}"
    path = directory / f"{key}.sock"
    lock_fd = os.open(directory / f"{key}.lock", os.O_CREAT | os.O_CLOEXEC | os.O_NOFOLLOW, 0o600)
    with os.fdopen(lock_fd, "rb") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        deadline = time.monotonic() + STARTUP_SECONDS
        while True:
            try:
                credentials = pair_code(path)
            except FileNotFoundError:
                break
            except ConnectionRefusedError:
                try:
                    info = path.lstat()
                except FileNotFoundError:
                    break
                if not stat.S_ISSOCK(info.st_mode) or info.st_uid != uid:
                    raise RequestError("unsafe-runtime-directory")
                path.unlink(missing_ok=True)
                break
            except RequestError as error:
                if error.code != "console-stopped" or time.monotonic() >= deadline:
                    raise
                time.sleep(0.05)
            else:
                if (credentials.get("console") == os.path.realpath(__file__)
                        and credentials.get("assets") == os.path.realpath(settings["assets"])):
                    return credentials
                terminate_console_server(path)
                break
        try:
            start_user_service(settings, "mihomo-webui",
                               [settings["server"], settings_file, "_serve", str(path), session])
        except (OSError, subprocess.SubprocessError) as error:
            raise RequestError("console-unavailable") from error
        deadline = time.monotonic() + STARTUP_SECONDS
        while time.monotonic() < deadline:
            try:
                return pair_code(path)
            except (FileNotFoundError, ConnectionRefusedError):
                time.sleep(0.05)
        raise RequestError("console-unavailable")


def display_console(settings_file, settings):
    credentials = launch(settings_file, settings)
    print("Mihomo WebUI: " + credentials["url"])
    print("Pairing code: " + credentials["code"])
    open_browser(settings, credentials["url"])


def cli_args(name):
    parser = argparse.ArgumentParser(prog=f"mihomo-{name}")
    if name == "source":
        commands = parser.add_subparsers(dest="action", required=True)
        commands.add_parser("list")
        commands.add_parser("refresh")
        for action in ("use", "revoke"):
            commands.add_parser(action).add_argument("id")
        source_import = commands.add_parser("import")
        source_import.add_argument("id")
        source_import.add_argument("--revision")
        source_input = source_import.add_mutually_exclusive_group()
        source_input.add_argument("--stdin", action="store_true")
        source_input.add_argument("--definition-stdin", action="store_true")
    elif name == "node":
        commands = parser.add_subparsers(dest="action", required=True)
        commands.add_parser("list").add_argument("--fixed", action="store_true")
        use = commands.add_parser("use")
        use.add_argument("group")
        use.add_argument("name", nargs="?")
        use.add_argument("--fixed", action="store_true")
        delay = commands.add_parser("delay")
        delay.add_argument("name")
        delay.add_argument("--recovery", action="store_true", help="Test a managed HTTPS session in blocked Rules mode")
    elif name == "routing":
        parser.add_argument("mode", choices=("rules", "proxy-only"), nargs="?")
        parser.add_argument("egress", nargs="?")
        parser.add_argument("--chain", nargs="+", metavar="ARG",
                            help="list, on ENTRY_ID EXIT_ID, or off. Return to single-hop routing with "
                                 "rules --chain off or proxy-only [EGRESS_ID] --chain off")
        parser.add_argument("--identity-exit", metavar="ID|follow")
        parser.add_argument("--identity-entry", metavar="ID|follow",
                            help="Use a dedicated entry for an independent identity exit, or share the system entry")
        for role in CHAIN_ROLES:
            parser.add_argument("--" + role.replace("_", "-") + "-backup", action="append", metavar="ID|none",
                                help="Repeat to set ordered reserves after automatic candidates, or none to clear")
    elif name == "recover":
        parser.add_argument("--cached", action="store_true")
    elif name == "on":
        parser.add_argument("--no-ui", action="store_true")
    elif name == "ui":
        parser.add_argument("--revoke", action="store_true")
    return parser


def cli_operation(name, parsed):
    if name == "source":
        action = parsed.action
        args = {"id": parsed.id} if action in ("import", "use", "revoke") else {}
        if action == "import":
            if parsed.revision:
                args["revision"] = parsed.revision
            if parsed.definition_stdin:
                data = sys.stdin.buffer.read(REQUEST_LIMIT + 1)
                if len(data) > REQUEST_LIMIT:
                    raise RequestError("invalid-request-length", 413)
                args["definition"] = json_object(data)
            else:
                if parsed.stdin:
                    args["url"] = sys.stdin.readline(8193).rstrip("\n")
                else:
                    try:
                        terminal = os.open("/dev/tty", os.O_RDONLY | os.O_CLOEXEC)
                    except OSError as error:
                        raise RequestError("terminal-or-stdin-required") from error
                    os.close(terminal)
                    args["url"] = getpass.getpass("订阅 URL：")
        return "source." + action, args
    if name == "node":
        if parsed.action == "list":
            return ("egress.list" if parsed.fixed else "nodes.list"), {}
        if parsed.action == "delay":
            return "nodes.delay", {"name": parsed.name, "recovery": parsed.recovery}
        if parsed.fixed and parsed.name is None:
            return "egress.use", {"id": parsed.group}
        return "nodes.use", {"group": parsed.group, "name": parsed.name}
    if name == "routing":
        backups = {key: getattr(parsed, key) for key in BACKUP_FIELDS if getattr(parsed, key)}
        if parsed.chain == ["list"] and not (parsed.mode or parsed.identity_exit or parsed.identity_entry or backups):
            return "chain.list", {}
        if not (parsed.mode or parsed.chain or parsed.identity_exit or parsed.identity_entry or backups):
            raise RequestError("invalid-request")
        args = {"mode": parsed.mode} | ({"egress": parsed.egress} if parsed.egress else {})
        if parsed.chain or parsed.identity_exit or parsed.identity_entry or backups or (parsed.mode == "proxy-only" and not parsed.egress):
            action, *pair = parsed.chain or ["keep"]
            if (action not in ("on", "off", "keep") or len(pair) != (2 if action == "on" else 0)
                    or action == "off" and (parsed.identity_exit or parsed.identity_entry or backups)):
                raise RequestError("invalid-request")
            catalog = sanitized_result("chain.list", broker("chain.list", {}))
            args.update(mode=parsed.mode or catalog["mode"], binding=catalog["binding"], chain=action)
            args.update({key: [] if value == ["none"] else value for key, value in backups.items()})
            if pair:
                args.update(entry=pair[0], exit=pair[1])
            if parsed.identity_exit:
                args.update(identity=parsed.identity_exit)
            if parsed.identity_entry:
                args.update(identity_entry=parsed.identity_entry)
            if action == "off":
                fixed = args.get("egress", catalog.get("single_egress"))
                if args["mode"] == "proxy-only" and not fixed:
                    raise RequestError("egress-required", 409)
                print("Disable chain and restore Firefox Identity to the strict inlet. " +
                      ("Fixed exit " + fixed if args["mode"] == "proxy-only" else "Rules may allow DIRECT."), file=sys.stderr)
        return "proxy.routing", args
    if name == "recover":
        return "proxy.recover", {"cached": parsed.cached}
    return f"proxy.{name}", {}


def main():
    settings_file, name, *argv = sys.argv[1:]
    settings = json.loads(Path(settings_file).read_bytes())
    if os.getuid() != settings["desktop_uid"] or os.getuid() != os.geteuid():
        raise RequestError("desktop-user-required")
    if name == "_serve":
        path, session = argv
        if not session or not local_session_active(settings, session):
            raise RequestError("local-session-required")
        perform_serve(settings, Path(path), session)
        return
    parsed = cli_args(name).parse_args(argv)
    if name == "ui":
        if parsed.revoke:
            revoke_console(settings)
            return
        display_console(settings_file, settings)
        return
    action, args = cli_operation(name, parsed)
    validate_action(action, args)
    with terminal_authorization(settings, action, args):
        result = perform(settings, action, args)
    if action == "egress.list":
        result = result["nodes"]
    elif action == "chain.list":
        result = sanitized_result(action, result)
    if result is not None:
        print(json.dumps(result, ensure_ascii=True, indent=2))
    if name == "on" and not parsed.no_ui:
        try:
            display_console(settings_file, settings)
        except (OSError, RequestError, ValueError) as error:
            # The proxy transaction already succeeded; a missing desktop session
            # only means this terminal cannot host the optional WebUI.
            message = error.code if isinstance(error, RequestError) else "console-unavailable"
            print(f"Mihomo: proxy is active, but the WebUI is unavailable: {message}",
                  file=sys.stderr)
            print("Run mihomo-ui from an active local desktop session, or use mihomo-on --no-ui.",
                  file=sys.stderr)


if __name__ == "__main__":
    try:
        main()
    except (OSError, RequestError, ValueError, EOFError) as error:
        message = error.code if isinstance(error, RequestError) else "console-unavailable"
        print(f"Mihomo: {message}", file=sys.stderr)
        if message in ("local-session-required", "authentication-agent-unavailable"):
            command = sys.argv[2] if len(sys.argv) > 2 else ""
            fallback = {"off": "sudo proxy-control off", "on": "sudo proxy-control on"}.get(command)
            if fallback:
                print(f"Fallback without a desktop agent: {fallback}", file=sys.stderr)
            elif command == "ui":
                print("Open mihomo-ui from an active local desktop session, or use the mihomo CLI.",
                      file=sys.stderr)
            elif command == "ui":
                print("Run mihomo-ui from an active local desktop session.", file=sys.stderr)
        raise SystemExit(1)
