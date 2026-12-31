"""Test the desktop listener with synthetic controller and broker responses."""

import argparse
from contextlib import ExitStack, contextmanager, nullcontext, redirect_stderr, redirect_stdout
import http.client
import importlib.util
import io
import json
import os
from pathlib import Path
import subprocess
import stat
import sys
import tempfile
import threading
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch
from urllib.parse import parse_qs, quote, urlsplit


HERE = Path(__file__).parent
spec = importlib.util.spec_from_file_location("mihomo_console", HERE / "console.py")
console = importlib.util.module_from_spec(spec)
spec.loader.exec_module(console)

SECRET_URL = "https://fixture.invalid/subscription?secret=private"
EGRESS_A = "a" * 64
EGRESS_B = "b" * 64
FIXED_NODES = [
    {"id": EGRESS_A, "name": "东京 · 01", "protocol": "vless", "secret": SECRET_URL},
    {"id": EGRESS_B, "name": "香港 · 02", "protocol": "trojan"},
]
STATUS = {
    "mode": "proxy", "ready": True, "phase": "ready", "reason": SECRET_URL,
    "isolation_backend": "microvm", "routing_requested": "rules", "routing_applied": "rules", "routing_phase": "ready",
    "verification": "ok", "dns_mode": "proxy", "dns_validation": "local-dnssec",
    "authorization_lease": {"active": True, "remaining": 48, "private_path": SECRET_URL},
    "last_proxy_health": {"tun_ok": True, "dns_ok": True, "data_plane_ok": True},
    "profile_refresh": {"result": "accepted", "provider": SECRET_URL},
    "raw_config": {"subscription": SECRET_URL},
}
SOURCES = {
    "selected": "primary", "active_source": "primary", "verification": "accepted",
    "sources": [
        {"id": "primary", "revision": EGRESS_A, "settled_digest": EGRESS_B, "url": SECRET_URL},
        {"id": "backup", "revision": EGRESS_B, "settled_digest": None},
    ],
}
NODES = {
    "lf-remote": {"type": "Selector", "now": "东京 · 01", "all": ["东京 · 01", "香港 · 02"]},
    "东京 · 01": {"type": "Vless", "history": [{"delay": 42, "url": SECRET_URL}]},
    "香港 · 02": {"type": "Trojan", "history": [{"delay": 67}], "server": SECRET_URL},
}


def fake_broker(action, args, session=None):
    if action == "source.list":
        return SOURCES
    if action == "egress.list":
        return {"nodes": FIXED_NODES, "binding": EGRESS_B}
    return {"result": "applied", "private": SECRET_URL}


@contextmanager
def fixture():
    with ExitStack() as stack:
        web = stack.enter_context(console.LocalHTTP(("127.0.0.1", 0), console.Handler, limit=4))
        web.expected_host = f"127.0.0.1:{web.server_port}"
        web.origin = f"http://{web.expected_host}"
        web.sessions = console.Sessions()
        web.session = "fixture"
        web.settings = {"status": "/fixture/proxy-status", "desktop_uid": os.getuid()}
        state_directory = stack.enter_context(tempfile.TemporaryDirectory())
        web.preferences_path = Path(state_directory) / "preferences.json"
        web.preferences = console.load_preferences(web.preferences_path)
        web.asset_directory = HERE / "static"
        web.index_template = (HERE / "static" / "index.html").read_bytes()
        web.assets = {url: ((HERE / "static" / name).read_bytes(), media)
                      for url, (name, media) in console.ASSETS.items() if url != "/"}
        stack.enter_context(patch.object(console, "local_session_active", return_value=True))
        stack.enter_context(patch.object(console, "broker", side_effect=fake_broker))
        stack.enter_context(patch.object(console, "node_catalog", return_value=NODES))
        stack.enter_context(patch.object(
            console.subprocess, "run",
            return_value=subprocess.CompletedProcess([], 0, stdout=json.dumps(STATUS).encode()),
        ))
        thread = threading.Thread(target=web.serve_forever, daemon=True)
        thread.start()
        try:
            yield web
        finally:
            web.shutdown()
            thread.join()


class LifetimeTests(unittest.TestCase):
    def test_watchdog_ignores_timeout_but_stops_on_confirmed_lock(self):
        settings = {"loginctl": "loginctl", "desktop_uid": os.getuid()}
        fields = (f"User={os.getuid()}\nSeat=seat0\nRemote=no\nActive=yes\nType=wayland\n")
        web = SimpleNamespace(settings=settings, session="fixture", sessions=console.Sessions(),
                              handle_request=Mock())
        web.sessions.pair(web.sessions.new_pair())
        with patch.object(console, "console_tray", return_value=nullcontext()), \
                patch.object(console, "settings_are_current", return_value=True), \
                patch.object(console.time, "monotonic", side_effect=[0, 8, 16]), \
                patch.object(console.subprocess, "run", side_effect=[
                    subprocess.TimeoutExpired("loginctl", 2),
                    subprocess.CompletedProcess([], 0, fields + "LockedHint=no\n"),
                    subprocess.CompletedProcess([], 0, fields + "LockedHint=yes\n"),
                ]), redirect_stderr(io.StringIO()):
            console.run_console(web)
        self.assertEqual(web.handle_request.call_count, 2)
        self.assertFalse(web.sessions.live())

    def test_failed_lookup_distinguishes_logout_from_logind_failure(self):
        settings = {"loginctl": "loginctl", "desktop_uid": os.getuid()}
        failure = subprocess.CalledProcessError(1, "loginctl")
        with patch.object(console.subprocess, "run", side_effect=[
            failure, subprocess.CompletedProcess([], 0, b"[]"),
            failure, subprocess.TimeoutExpired("loginctl", 2),
        ]):
            self.assertIs(console.local_session_active(settings, "fixture"), False)
            self.assertIsNone(console.local_session_active(settings, "fixture"))

    def test_launch_uses_a_user_service_and_the_session_socket(self):
        credentials = {"url": "http://127.0.0.1:12345", "code": "a" * 32}
        settings = {"desktop_uid": os.getuid(), "server": "/fixture/server", "systemd_run": "/bin/systemd-run"}
        with tempfile.TemporaryDirectory() as directory, \
                patch.object(console, "runtime_directory", return_value=Path(directory)), \
                patch.object(console, "temporary_session", return_value="fixture"), \
                patch.object(console, "pair_code", side_effect=[FileNotFoundError, credentials]) as pair, \
                patch.object(console.subprocess, "run") as run, \
                patch.dict(console.os.environ, {"WAYLAND_DISPLAY": "wayland-0"}):
            self.assertEqual(console.launch("/fixture/settings", settings), credentials)
        path = Path(directory) / "session-fixture.sock"
        pair.assert_called_with(path)
        command = run.call_args.args[0]
        self.assertEqual(command[:5], ["/bin/systemd-run", "--user", "--quiet", "--collect", "--service-type=exec"])
        self.assertIn("--setenv=WAYLAND_DISPLAY=wayland-0", command)
        self.assertEqual(command[-6:], ["--", "/fixture/server", "/fixture/settings", "_serve", str(path), "fixture"])


class ConsoleTests(unittest.TestCase):
    def setUp(self):
        self.web = self.enterContext(fixture())

    def request(self, path, body=None, *, headers=None):
        connection = http.client.HTTPConnection("127.0.0.1", self.web.server_port, timeout=3)
        try:
            base = {"Host": self.web.expected_host}
            payload = None
            if body is not None:
                base.update({"Origin": self.web.origin, "Content-Type": "application/json"})
                payload = json.dumps(body).encode()
            connection.request("POST" if body is not None else "GET", path, payload,
                               headers=base | (headers or {}))
            response = connection.getresponse()
            return response.status, response.headers, json.loads(response.read())
        finally:
            connection.close()

    def pair(self):
        code = self.web.sessions.new_pair()
        status, _, data = self.request("/api/pair", {"code": code})
        self.assertEqual(status, 200)
        return code, {"Authorization": "Bearer " + data["result"]["token"]}

    def test_loopback_ephemeral_and_unauthenticated_rejection(self):
        self.assertEqual(self.web.server_address[0], "127.0.0.1")
        self.assertGreater(self.web.server_address[1], 0)
        status, headers, data = self.request("/api/status")
        self.assertEqual(status, 401)
        self.assertEqual(data, {"ok": False, "error": "session-required"})
        self.assertIn("no-store", headers["Cache-Control"])

    def test_pairing_origin_host_and_one_use(self):
        code = self.web.sessions.new_pair()
        self.assertEqual(self.request("/api/pair", {"code": code},
                                      headers={"Host": "fixture.invalid"})[0], 421)
        self.assertEqual(self.request("/api/pair", {"code": code},
                                      headers={"Origin": "https://fixture.invalid"})[0], 403)
        status, _, data = self.request("/api/pair", {"code": code})
        self.assertEqual(status, 200)
        self.assertEqual(data["result"]["expires_in"], 6 * 60 * 60)
        self.assertEqual(self.request("/api/pair", {"code": code})[0], 401)

    def test_lock_invalidates_token_even_after_unlock(self):
        _, token = self.pair()
        with patch.object(console, "local_session_active", return_value=False):
            self.assertEqual(self.request("/api/status", headers=token)[0], 401)
        self.assertEqual(self.request("/api/status", headers=token)[0], 401)
        self.assertFalse(self.web.sessions.live())

    def test_lock_rejects_actions(self):
        _, token = self.pair()
        with patch.object(console, "local_session_active", return_value=False):
            self.assertEqual(self.request("/api/action", {"action": "proxy.on"}, headers=token)[0], 401)
        self.assertEqual(self.request("/api/status", headers=token)[0], 401)

    def test_session_check_failure_rejects_actions_without_revoking_token(self):
        _, token = self.pair()
        with patch.object(console, "local_session_active", return_value=None):
            status, _, body = self.request("/api/action", {"action": "proxy.on"}, headers=token)
        self.assertEqual(status, 503)
        self.assertEqual(body["error"], "session-check-unavailable")
        self.assertEqual(self.request("/api/status", headers=token)[0], 200)

    def test_new_pair_revokes_the_previous_code_and_token(self):
        sessions = console.Sessions()
        first = sessions.new_pair()
        token = sessions.pair(first)
        sessions.authorize(token)
        second = sessions.new_pair()
        with self.assertRaises(console.RequestError):
            sessions.pair(first)
        with self.assertRaises(console.RequestError):
            sessions.authorize(token)
        sessions.authorize(sessions.pair(second))

    def test_revoke_clears_codes_and_tokens(self):
        sessions = console.Sessions()
        token = sessions.pair(sessions.new_pair())
        code = sessions.new_pair()
        sessions.revoke()
        with self.assertRaises(console.RequestError):
            sessions.authorize(token)
        with self.assertRaises(console.RequestError):
            sessions.pair(code)
        self.assertFalse(sessions.live())
        with self.assertRaisesRegex(console.RequestError, "console-stopped"):
            sessions.new_pair()

    def test_unpaired_console_exits_when_its_code_expires(self):
        with patch.object(console, "session_time", return_value=100) as clock:
            sessions = console.Sessions()
            code = sessions.new_pair()
            clock.return_value += console.PAIR_SECONDS - 1
            self.assertTrue(sessions.live())
            clock.return_value += 1
            with self.assertRaisesRegex(console.RequestError, "invalid-pairing-code"):
                sessions.pair(code)
            self.assertFalse(sessions.live())

    def test_paired_console_lives_for_six_hours_without_idle_timeout(self):
        with patch.object(console, "session_time", return_value=100) as clock:
            sessions = console.Sessions()
            code = sessions.new_pair()
            clock.return_value += console.PAIR_SECONDS - 1
            token = sessions.pair(code)
            clock.return_value += console.SESSION_SECONDS - 1
            self.assertTrue(sessions.live())
            sessions.authorize(token)
            clock.return_value += 1
            with self.assertRaisesRegex(console.RequestError, "session-required"):
                sessions.authorize(token)
            with self.assertRaisesRegex(console.RequestError, "console-stopped"):
                sessions.new_pair()
            self.assertFalse(sessions.live())

    def test_pair_socket_revoke_clears_sessions(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "pair.sock"
            sessions = console.Sessions()
            token = sessions.pair(sessions.new_pair())
            server = console.PairSocket(str(path), console.PairHandler, limit=2)
            server.sessions = sessions
            server.origin = "http://127.0.0.1:1"
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                console.revoke_code(path)
                with self.assertRaises(console.RequestError):
                    sessions.authorize(token)
                with self.assertRaisesRegex(console.RequestError, "console-stopped"):
                    console.pair_code(path)
            finally:
                server.shutdown()
                thread.join()
                server.server_close()

    def test_speed_needs_pairing_live_generation_and_a_real_leaf(self):
        request = dict(action="speed.measure", name="东京 · 01", direction="download",
                       sample="batch", generation=EGRESS_A)
        self.web.settings["authorization"] = "test"
        self.assertEqual(self.request("/api/action", request)[0], 401)
        _, headers = self.pair()
        self.enterContext(patch.object(console, "speed_binding", return_value=EGRESS_A))
        forward = self.enterContext(patch.object(console, "broker"))
        with patch.object(console, "node_catalog", return_value=NODES | {
                "DIRECT": {"type": "Direct"}, "auto": {"type": "URLTest"}, "x": {"type": "Reject"}}):
            leaves = self.request("/api/nodes", headers=headers)[2]["result"]["leaves"]
            self.assertEqual([n["name"] for n in leaves], ["东京 · 01", "香港 · 02"])
            self.assertNotIn(SECRET_URL, str(leaves))
            for changes in (dict(url=SECRET_URL), dict(bytes=1), dict(direction="both"), dict(sample="long"),
                            dict(id=EGRESS_B), dict(name="DIRECT"), dict(name="auto"), dict(name="lf-remote"),
                            dict(name="missing"), dict(generation=EGRESS_B)):
                self.assertGreaterEqual(self.request("/api/action", request | changes, headers=headers)[0], 400)
        for mode in ("direct", "blocked"):
            with patch.object(console, "public_status", return_value=STATUS | dict(mode=mode, speed_binding=None)):
                self.assertEqual(self.request("/api/action", request, headers=headers)[0], 409)
        forward.assert_not_called()

    def test_parallel_tickets_have_independent_ownership_and_cancellation(self):
        _, headers = self.pair()
        sessions = self.web.sessions
        token = headers["Authorization"].split()[1]
        with ExitStack() as stack:
            tickets = [stack.enter_context(sessions.transfer(token)) for _ in range(3)]
            with sessions.transfer(token) as last:
                for ticket in [*tickets, last]:
                    self.assertTrue(sessions.transferring(ticket, claim=True))
                    self.assertFalse(sessions.transferring(ticket, claim=True))
                with self.assertRaisesRegex(console.RequestError, "controller-busy"):
                    stack.enter_context(sessions.transfer(token))
            self.assertFalse(sessions.transferring(last))
            self.assertTrue(all(sessions.transferring(ticket) for ticket in tickets))
            sessions.revoke()
            self.assertFalse(any(sessions.transferring(ticket) for ticket in tickets))

    def test_blocked_batch_measurements_keep_order_and_reject_stale_results(self):
        _, headers = self.pair()
        request = dict(action="speed.measure", entry=EGRESS_A, more=[EGRESS_B], binding=EGRESS_B,
                       generation=EGRESS_A, direction="delay", sample="batch")
        current = STATUS | dict(mode="blocked", ready=False, speed_binding=EGRESS_A)
        self.enterContext(patch.object(console, "public_status", return_value=current))
        generation = self.enterContext(patch.object(console, "speed_binding", return_value=EGRESS_A))
        self.enterContext(patch.object(console, "broker", return_value={"results": [
            {"delay": 42, "private": SECRET_URL}, {"delay": None, "reason": "timeout", "attempts": 2}]}))
        for mode in ("rules", "proxy-only"):
            current["routing_requested"] = mode
            code, _, body = self.request("/api/action", request, headers=headers)
            self.assertEqual(code, 200)
            self.assertEqual(body["result"]["results"], [{"delay": 42}, {"delay": None, "reason": "timeout", "fallback": True}])
        for change in (dict(more=[]), dict(more=[EGRESS_B]*12), dict(more=[SECRET_URL]), dict(direction="upload")):
            self.assertEqual(self.request("/api/action", request | change, headers=headers)[0], 400)
        generation.return_value = EGRESS_B
        self.assertEqual(self.request("/api/action", request, headers=headers)[0], 409)

    def test_speed_per_direction_ticket_and_generation(self):
        _, headers = self.pair()
        sessions = self.web.sessions
        def transfer(action, args, session, *, active):
            self.assertEqual((action, session), ("speed.measure", "fixture"))
            self.assertTrue(active())
            self.assertTrue(sessions.transferring(args["ticket"], claim=True))
            self.assertFalse(sessions.transferring(args["ticket"], claim=True))
            size = (4 if args["sample"] == "single" else 1) << 20
            return dict(status="ok", elapsed_ms=500, setup_ms=100,
                        bytes=size if args["direction"] == "download" else size // 2, secret=SECRET_URL)
        self.enterContext(patch.object(console, "broker", side_effect=transfer))
        current = self.enterContext(patch.object(console, "speed_binding", return_value=EGRESS_A))
        for target, selector in (("rules", dict(name="东京 · 01")), ("proxy-only", dict(id=EGRESS_A, binding=EGRESS_B))):
            status = STATUS | dict(speed_binding=EGRESS_A, routing_applied=target)
            with patch.object(console, "public_status", return_value=status):
                for direction, sample, mbps in (("download", "single", 67.108864), ("upload", "batch", 8.388608)):
                    request = dict(action="speed.measure", **selector, generation=EGRESS_A, direction=direction, sample=sample)
                    code, _, body = self.request("/api/action", request, headers=headers)
                    self.assertEqual(code, 200, body)
                    self.assertNotIn(SECRET_URL, str(body))
                    self.assertAlmostEqual(body["result"]["mbps"], mbps)
                    self.assertFalse(sessions.transfers)
                current.return_value = EGRESS_B
                self.assertEqual(self.request("/api/action", request, headers=headers)[0], 409)
                current.return_value = EGRESS_A
        with sessions.transfer(headers["Authorization"].split()[1]) as ticket:
            sessions.revoke()
            self.assertFalse(sessions.transferring(ticket))

    def test_chain_measurement_requires_a_live_generation_and_a_paired_session(self):
        _, headers = self.pair()
        request = dict(action="speed.measure", entry=EGRESS_A, exit=EGRESS_B, binding=EGRESS_B,
                       generation=EGRESS_A, direction="delay", sample="batch")
        self.assertEqual(self.request("/api/action", request)[0], 401)
        current = STATUS | dict(speed_binding=EGRESS_A, chain=dict(entry=EGRESS_A, exit=EGRESS_B))
        self.enterContext(patch.object(console, "public_status", return_value=current))
        self.enterContext(patch.object(console, "speed_binding", return_value=EGRESS_A))
        sent = self.enterContext(patch.object(console, "broker", return_value={"delay": 17, "secret": SECRET_URL}))
        for invalid in (dict(name="unbound"), dict(id=EGRESS_A), dict(entry=SECRET_URL),
                        dict(sample="single"), dict(target=SECRET_URL), dict(generation=EGRESS_B)):
            self.assertGreaterEqual(self.request("/api/action", request | invalid, headers=headers)[0], 400)
        for change in (dict(mode="direct"), dict(mode="blocked", speed_binding=None), dict(ready=False)):
            with patch.dict(current, change):
                self.assertEqual(self.request("/api/action", request, headers=headers)[0], 409)
        sent.assert_not_called()
        web = dict(request, direction="web-delay")
        for extra in (dict(more=[EGRESS_A]), dict(url=SECRET_URL)):
            self.assertEqual(self.request("/api/action", web | extra, headers=headers)[0], 400)
        with patch.dict(current, mode="blocked", ready=False, routing_requested="rules"):
            self.assertEqual(self.request("/api/action", web, headers=headers)[0], 409)
        sent.assert_not_called()
        self.assertEqual(self.request("/api/action", web, headers=headers)[2]["result"], {"delay": 17})
        self.assertEqual(sent.call_args.args[1]["direction"], "web-delay")
        with patch.object(console, "broker", side_effect=[
                {"reason": "timeout", "primary": "timeout", "attempts": 2, "address": SECRET_URL},
                {"attempts": 1, "delay": 78, "reason": "ok", "target": SECRET_URL}]):
            self.assertEqual(self.request("/api/action", request, headers=headers)[2]["result"],
                             {"delay": None, "fallback": True, "reason": "timeout", "primary": "timeout"})
            self.assertEqual(self.request("/api/action", web, headers=headers)[2]["result"], {"delay": 78})
        for mode in ("rules", "proxy-only"):
            current["routing_applied"] = mode
            code, _, body = self.request("/api/action", request, headers=headers)
            self.assertEqual((code, body["result"]), (200, {"delay": 17}))
            self.assertIn("ticket", sent.call_args.args[1])
            self.assertEqual(sent.call_args.args[1]["exit"], EGRESS_B)
            for value, expected in [
                (dict(delay=18, attempts=2), dict(delay=18, fallback=True)),
                (dict(delay=18, attempts=2, primary="timeout"), dict(delay=18, fallback=True, primary="timeout")),
                (dict(delay=18, attempts=2, primary=SECRET_URL), dict(delay=18, fallback=True)),
                (dict(delay=None, attempts=2, reason="timeout"), dict(delay=None, fallback=True, reason="timeout")),
                (dict(delay=None, attempts=SECRET_URL, reason=SECRET_URL), dict(delay=None)),
            ]:
                with patch.object(console, "broker", return_value=value):
                    code, _, body = self.request("/api/action", request, headers=headers)
                    self.assertEqual((code, body["result"]), (200, expected))
            with patch.object(console, "broker", return_value=dict(status="ok", bytes=1 << 20, setup_ms=25,
                                                                   elapsed_ms=500, secret=SECRET_URL)):
                code, _, body = self.request("/api/action", request | dict(direction="download"), headers=headers)
                self.assertEqual(code, 200, body)
                self.assertAlmostEqual(body["result"]["mbps"], 16.777216)
                self.assertNotIn(SECRET_URL, str(body))

    def test_bad_speed_samples_never_return_zero_rates(self):
        args = dict(sample="batch", direction="download")
        for status in ("cancelled", "failed", "timeout"):
            self.assertEqual(console.speed_result(dict(status=status, bytes=0), args), dict(status=status))
        sample = dict(status="ok", bytes=1 << 20, setup_ms=10, elapsed_ms=300)
        for change in (dict(bytes=1), dict(elapsed_ms=0), dict(setup_ms=float("nan")), dict(status="untrusted")):
            with self.assertRaises(console.RequestError):
                console.speed_result(sample | change, args)

    def test_speed_preserves_only_complete_short_samples_and_known_reasons(self):
        args = dict(sample="single", direction="download")
        for reason in ("connect", "tls", "rate-limit", "forbidden", "http", "interrupted", "invalid"):
            failure = dict(status="failed", reason=reason)
            self.assertEqual(console.speed_result(failure | dict(secret=SECRET_URL), args), failure)
        self.assertEqual(console.speed_result(dict(status="failed", reason=SECRET_URL), args), {"status": "failed"})
        sample = dict(status="ok", bytes=256 << 10, setup_ms=12, elapsed_ms=1000, reason="budget")
        for direction, amount in (("download", 256), ("upload", 128)):
            for reason in ("budget", "timeout", "interrupted"):
                result = console.speed_result(sample | dict(bytes=amount << 10, reason=reason),
                                              args | dict(direction=direction))
                self.assertAlmostEqual(result["mbps"], amount * 1024 * 8 / 1e6)
                self.assertEqual(result["reason"], reason)
        for change in (dict(bytes=1), dict(bytes=4 << 20), dict(reason=None), dict(reason="tls"), dict(reason=SECRET_URL)):
            with self.assertRaises(console.RequestError):
                console.speed_result(sample | change, args)
        with self.assertRaises(console.RequestError):
            console.speed_result(sample, args | dict(sample="batch"))

    def test_group_delay_uses_one_managed_request_and_reports_missing_results(self):
        _, token = self.pair()
        group = "测试 / 规则组"
        catalog = {**NODES, group: NODES["lf-remote"]}
        self.web.settings["delay_url"] = "https://fixture.invalid/generate_204"
        action = {"action": "nodes.delay-group", "group": group}
        with patch.object(console, "node_catalog", return_value=catalog), \
                patch.object(console, "ControllerConnection") as connection:
            reply = connection.return_value.getresponse.return_value
            reply.status = 200
            reply.read.return_value = console.json_bytes({"东京 · 01": 21, SECRET_URL: 200})
            status, _, body = self.request("/api/action", action, headers=token)
            self.assertEqual(status, 200)
            self.assertEqual(body["result"], {"delays": {"东京 · 01": 21, "香港 · 02": None}})
            connection.assert_called_once_with(os.getuid(), 40)
            request = connection.return_value.request
            request.assert_called_once()
            method, url = request.call_args.args
            self.assertEqual(method, "GET")
            self.assertEqual(urlsplit(url).path, f"/group/{quote(group, safe='')}/delay")
            self.assertEqual(parse_qs(urlsplit(url).query),
                             {"timeout": ["2200"], "url": [self.web.settings["delay_url"]]})

            reply.status = 504
            reply.read.return_value = b'{"message":"all proxies timeout"}'
            status, _, body = self.request("/api/action", action, headers=token)
            self.assertEqual(status, 200)
            self.assertEqual(body["result"], {"delays": {"东京 · 01": None, "香港 · 02": None}})

    def test_recovery_delay_excludes_nonremote_members_and_never_takes_a_url(self):
        _, token = self.pair()
        group = "选择 / 应用"
        catalog = {**NODES, group: dict(type="Selector", all=["东京 · 01", "DIRECT", "local"]),
                   "DIRECT": dict(type="Direct"), "local": dict(type="Socks5")}
        action = dict(action="nodes.delay-group", group=group, recovery=True)
        with patch.object(console, "node_catalog", return_value=catalog), patch.object(
                console, "controller", return_value={"东京 · 01": dict(delay=35, attempts=2, primary="timeout",
                                                                     private=SECRET_URL),
                                                      "香港 · 02": 4, "local": 1}) as get:
            self.assertEqual(self.request("/api/action", action)[0], 401)
            self.assertEqual(self.request("/api/action", action, headers=token)[2]["result"],
                             {"delays": {"东京 · 01": 35},
                              "sessions": {"东京 · 01": {"delay": 35, "fallback": True, "primary": "timeout"}}})
            get.assert_called_once_with(self.web.settings, "GET",
                                        f"/proxies/{quote(group, safe='')}/recovery-delay", timeout=40)
            get.reset_mock()
            for args in [dict(action="nodes.delay", name="local", recovery=True),
                         dict(action="nodes.delay", name="DIRECT", recovery=True),
                         dict(action, url=SECRET_URL), dict(action, recovery=1)]:
                self.assertEqual(self.request("/api/action", args, headers=token)[0], 400)
            get.assert_not_called()
            get.return_value = {"delay": 33}
            self.assertEqual(console.perform({}, "nodes.delay", dict(name="东京 · 01", recovery=True)), {"delay": 33})
            self.assertTrue(get.call_args.args[2].endswith("/recovery-delay"))
            for reason in ("timeout", "transport", "tls-certificate", "node-auth", "budget", SECRET_URL):
                get.return_value = {"reason": reason, "raw": SECRET_URL}
                sample = console.perform({}, "nodes.delay", dict(name="东京 · 01", recovery=True))
                self.assertEqual(sample, {"delay": None, "reason": reason if reason != SECRET_URL else "session-unavailable"})
            self.assertEqual(console.recovery_delay_result(12), {"delay": 12})
            self.assertEqual(console.recovery_delay_result(0), {"delay": None, "reason": "session-unavailable"})

    def test_group_delay_requires_a_paired_session_and_a_selector(self):
        _, token = self.pair()
        with patch.object(console, "controller") as controller:
            action = {"action": "nodes.delay-group", "group": "lf-remote"}
            self.assertEqual(self.request("/api/action", action)[0], 401)
            action["group"] = "东京 · 01"
            _, _, body = self.request("/api/action", action, headers=token)
            self.assertEqual(body["error"], "node-not-in-group")
            controller.assert_not_called()

    def test_chain_status_never_exports_observation_addresses(self):
        raw = dict(STATUS, chain=dict(entry=EGRESS_A, exit=EGRESS_B, secret=SECRET_URL),
                   chain_checks=dict(at=1700000000, phase="live", checks=dict(entry="ok-ipv4", exit="ipv6-timeout",
                                                                             identity=SECRET_URL, alias="ok"),
                                     city_issues=dict(entry="family-mismatch", exit=SECRET_URL, other="different")),
                   chain_fault=dict(at=1700000000, role="exit", issue="dns", node=EGRESS_B, ip="8.8.8.8"),
                   chain_recovery=dict(result="ready-ipv4", role="entry", at=1700000000, next_retry=1700000060,
                                       addresses=["8.8.8.8"]),
                   last_proxy_health=dict(data_plane_ok=True, managed_dns_ok=False, dns_recovery="cold-validator",
                                          dns_candidates_ok=1, alternatives_ok=2, private=SECRET_URL))
        with patch.object(console.subprocess, "run", return_value=subprocess.CompletedProcess(
                [], 0, stdout=json.dumps(raw).encode())):
            public = console.public_status(self.web.settings)
        self.assertEqual(public["chain_recovery"], {"result": "ready-ipv4", "role": "entry",
                                                   "at": 1700000000, "next_retry": 1700000060})
        self.assertEqual(public["chain_checks"]["checks"], {"entry": "ok-ipv4", "exit": "ipv6-timeout"})
        self.assertEqual(public["chain_checks"]["city_issues"], {"entry": "family-mismatch"})
        self.assertEqual(public["chain_fault"], dict(at=1700000000, role="exit", issue="dns", node=EGRESS_B))
        self.assertNotIn("8.8.8.8", str(public))
        self.assertNotIn(SECRET_URL, str(public))
        self.assertEqual(public["last_proxy_health"], dict(data_plane_ok=True, managed_dns_ok=False,
                                                         dns_recovery="cold-validator", dns_candidates_ok=1, alternatives_ok=2))
        raw["chain_recovery"].update(at=True, next_retry=SECRET_URL)
        raw["last_proxy_health"]["dns_recovery"] = "unknown-private-value"
        raw["last_proxy_health"]["dns_candidates_ok"] = SECRET_URL
        with patch.object(console.subprocess, "run", return_value=subprocess.CompletedProcess(
                [], 0, stdout=json.dumps(raw).encode())):
            public = console.public_status(self.web.settings)
        self.assertEqual(public["chain_recovery"], {"result": "ready-ipv4", "role": "entry"})
        self.assertNotIn("dns_recovery", public["last_proxy_health"])
        self.assertNotIn("dns_candidates_ok", public["last_proxy_health"])

    def test_chain_cli_and_web_share_an_atomic_bound_request(self):
        location = dict(country="JP", region="Tokyo", city="Shibuya City")
        catalog = dict(binding=EGRESS_B, mode="rules", source="example", password=SECRET_URL,
                       observed={"entry": dict(location, ip=SECRET_URL)},
                       nodes=[dict(id=EGRESS_A, name="Example", protocol="ss", source="secondary", url=SECRET_URL,
                                   location=dict(location, address=SECRET_URL))])
        args = console.cli_args("routing").parse_args(["proxy-only", "--chain", "on", EGRESS_A, EGRESS_B,
                                                     "--identity-exit", "c" * 64, "--entry-backup", "d" * 64,
                                                     "--entry-backup", "e" * 64, "--identity-backup", "f" * 64])
        with patch.object(console, "broker", return_value=catalog):
            action, fields = console.cli_operation("routing", args)
        self.assertEqual(fields, dict(mode="proxy-only", binding=EGRESS_B, chain="on", entry=EGRESS_A,
                                      exit=EGRESS_B, identity="c" * 64, entry_backup=["d" * 64, "e" * 64],
                                      identity_backup=["f" * 64]))
        _, token = self.pair()
        with patch.object(console, "broker", return_value=catalog):
            response = self.request("/api/chain", headers=token)
            self.assertEqual(response[0], 200)
            self.assertEqual(response[2]["result"]["nodes"][0]["source"], "secondary")
            self.assertEqual(response[2]["result"]["nodes"][0]["location"], location)
            self.assertEqual(response[2]["result"]["observed"], {"entry": location})
            self.assertNotIn(SECRET_URL, str(response[2]))
        with patch.object(console, "broker", return_value={"result": "applied"}) as broker:
            self.assertEqual(self.request("/api/action", dict(fields, action=action), headers=token)[0], 200)
            broker.assert_called_once_with(action, fields, "fixture")
        for invalid in (dict(fields, chain="off"), dict(fields, egress=EGRESS_B), dict(fields, entry=SECRET_URL),
                        dict(fields, exit_backup=SECRET_URL), dict(fields, exit_backup=[SECRET_URL]),
                        dict(fields, entry_backup=[EGRESS_A, EGRESS_A]), dict(mode="rules", entry_backup=[])):
            with self.assertRaises(console.RequestError):
                console.validate_action(action, invalid)
        with patch.object(console, "broker", return_value=catalog):
            split = console.cli_args("routing").parse_args(["--identity-entry", "f" * 64, "--identity-exit", "c" * 64,
                                                            "--identity-entry-backup", "d" * 64])
            _, choices = console.cli_operation("routing", split)
            console.validate_action(action, choices)
            self.assertEqual(choices, dict(mode="rules", chain="keep", binding=EGRESS_B, identity="c" * 64,
                                           identity_entry="f" * 64, identity_entry_backup=["d" * 64]))
            for invalid in (dict(identity="follow"), dict(identity_entry=SECRET_URL), dict(identity_entry_backup=[SECRET_URL])):
                with self.assertRaises(console.RequestError):
                    console.validate_action(action, choices | invalid)
            _, identity = console.cli_operation("routing", console.cli_args("routing").parse_args(["--identity-exit", "follow"]))
            self.assertEqual(identity, dict(mode="rules", chain="keep", binding=EGRESS_B, identity="follow"))
            _, cleared = console.cli_operation("routing", console.cli_args("routing").parse_args(["--exit-backup", "none"]))
            self.assertEqual(cleared, dict(mode="rules", chain="keep", binding=EGRESS_B, exit_backup=[]))
            for argv, mode, selection in ((["rules"], "rules", {}),
                                          (["proxy-only", EGRESS_A], "proxy-only", {"egress": EGRESS_A})):
                parsed = console.cli_args("routing").parse_args([*argv, "--chain", "off"])
                with patch("builtins.print"):
                    _, single = console.cli_operation("routing", parsed)
                console.validate_action("proxy.routing", single)
                self.assertEqual(single, dict(mode=mode, chain="off", binding=EGRESS_B, **selection))

    def test_fixed_egress_forwards_the_catalog_binding_and_session(self):
        _, token = self.pair()
        catalog = self.request("/api/egress", headers=token)[2]["result"]
        action = {"action": "proxy.routing", "mode": "proxy-only", "egress": catalog["nodes"][0]["id"]}
        self.assertEqual(self.request("/api/action", action, headers=token)[0], 409)
        with patch.object(console, "broker", side_effect=fake_broker) as broker:
            self.assertEqual(self.request("/api/action", action | {"binding": catalog["binding"]}, headers=token)[0], 200)
        broker.assert_called_once_with("proxy.routing",
                                       {"mode": "proxy-only", "egress": EGRESS_A, "binding": EGRESS_B}, "fixture")

    def test_fixed_exit_delays_use_catalog_ids_and_hide_private_data(self):
        _, token = self.pair()
        action = {"action": "egress.delay", "binding": EGRESS_B}
        result = {"binding": EGRESS_B, "delays": {EGRESS_A: 23, EGRESS_B: -1, SECRET_URL: 10}}
        with patch.object(console, "broker", return_value=result) as broker:
            self.assertEqual(self.request("/api/action", action)[0], 401)
            self.assertEqual(self.request("/api/action", action | {"url": SECRET_URL}, headers=token)[0], 400)
            status, _, payload = self.request("/api/action", action, headers=token)
            self.assertEqual(status, 200)
            self.assertEqual(payload["result"], {"binding": EGRESS_B, "delays": {EGRESS_A: 23, EGRESS_B: None}})
            broker.assert_called_once_with("egress.delay", {"binding": EGRESS_B}, "fixture")
            broker.reset_mock()
            single = action | {"id": EGRESS_A}
            self.assertEqual(self.request("/api/action", single, headers=token)[0], 200)
            broker.assert_called_once_with("egress.delay", {"binding": EGRESS_B, "id": EGRESS_A}, "fixture")

    def test_status_and_backend_fields_are_redacted(self):
        _, token = self.pair()
        status, _, body = self.request("/api/status", headers=token)
        self.assertEqual(status, 200)
        self.assertEqual(body["result"]["routing_applied"], "rules")
        self.assertEqual(body["result"]["isolation_backend"], "microvm")
        self.assertEqual(body["result"]["authorization_lease"], {"active": True, "remaining": 48})
        self.assertEqual(body["result"]["profile_refresh"], {"result": "accepted"})
        self.assertNotIn("reason", body["result"])
        for path in ("/api/status", "/api/sources", "/api/nodes", "/api/egress"):
            status, _, reply = self.request(path, headers=token)
            self.assertEqual(status, 200)
            self.assertNotIn(SECRET_URL, json.dumps(reply))

    def test_refresh_schedule_uses_current_chain_and_only_fixed_codes(self):
        raw = dict(STATUS, auto_update=dict(state="controlled", schedule="waiting-stable", detail=SECRET_URL),
                   source_fetch=dict(result="deferred", at=1700000000.25, reason=SECRET_URL))
        def public():
            with patch.object(console.subprocess, "run", return_value=subprocess.CompletedProcess(
                    [], 0, stdout=json.dumps(raw).encode())):
                return console.public_status(self.web.settings)
        self.assertEqual(public()["source_schedule"], "waiting-stable")
        raw["chain"] = dict(entry=EGRESS_A, exit=EGRESS_B)
        self.assertEqual(public()["source_schedule"], "paused-chain")
        self.assertEqual(public()["source_fetch"], dict(result="deferred", at=1700000000))
        self.assertNotIn(SECRET_URL, str(public()))
        del raw["chain"]
        for schedule in ("paused-chain", SECRET_URL, [], "fast-track"):
            raw["auto_update"]["schedule"] = schedule
            raw["source_fetch"]["at"] = True
            self.assertNotIn("source_schedule", public())
            self.assertNotIn("at", public()["source_fetch"])
        raw["auto_update"]["schedule"] = "scheduled"
        self.assertEqual(public()["source_schedule"], "scheduled")

    def test_refresh_authorization_details_use_fixed_roles_and_reasons(self):
        state = {
            "profile_refresh": {"result": "fallback", "reason": "operator authorization required",
                                "selection_issues": {"lf-remote": "members-changed", "MATCH": "default-changed"}},
            "source_fetch": {"result": "downloaded", "application": "exit-deferred",
                             "selection_issues": {"MATCH": "choice-missing"}},
        }
        def public():
            with patch.object(console.subprocess, "run", return_value=subprocess.CompletedProcess(
                    [], 0, stdout=json.dumps(state).encode())):
                return console.public_status({"status": "/fixture/proxy-status"})
        self.assertEqual(public()["profile_refresh"], dict(state["profile_refresh"], reason="authorization-required"))
        self.assertEqual(public()["source_fetch"], state["source_fetch"])
        state["profile_refresh"].update(reason=SECRET_URL, selection_issues={"MATCH": SECRET_URL})
        state["source_fetch"]["selection_issues"] = {"private-selector": "choice-missing"}
        self.assertEqual(public()["profile_refresh"], {"result": "fallback"})
        self.assertEqual(public()["source_fetch"], {"result": "downloaded", "application": "exit-deferred"})

    def test_backend_state_words_are_normalized_for_the_ui(self):
        self.assertEqual(console.public_state("rolled_back"), "rolled-back")
        self.assertEqual(console.public_state("proxy-only"), "proxy-only")
        self.assertIsNone(console.public_state("not a code"))
        sources = {"selected": "primary", "active_source": "backup", "verification": "rolled_back",
                   "sources": []}
        self.assertEqual(console.sanitized_result("source.list", sources), {
            "selected": "primary", "active_source": "backup", "verification": "rolled-back",
            "sources": [],
        })
        with patch.object(console.subprocess, "run", return_value=subprocess.CompletedProcess(
                [], 0, stdout=json.dumps({"profile_refresh": {"result": "rolled_back"}}).encode())):
            self.assertEqual(console.public_status({"status": "/fixture/proxy-status"}),
                             {"profile_refresh": {"result": "rolled-back"}})

    def test_status_exposes_sanitized_proxy_failure_stages(self):
        state = {
            "mode": "blocked", "ready": False, "routing_phase": "verifying",
            "last_proxy_health": {
                "ok": False, "reason": "node", "failure_stage": "leaf-unavailable",
                "failure_stages": ["mixed-request", "leaf-unavailable"],
                "failure_streak": 2, "duration_ms": 7400,
            },
        }
        with patch.object(console.subprocess, "run", return_value=subprocess.CompletedProcess(
                [], 0, stdout=json.dumps(state).encode())):
            result = console.public_status({"status": "/fixture/proxy-status"})
        self.assertEqual(result["last_proxy_health"], {
            "ok": False, "reason": "node", "failure_stage": "leaf-unavailable",
            "failure_stages": ["mixed-request", "leaf-unavailable"],
            "failure_streak": 2, "duration_ms": 7400,
        })

    def test_desktop_failure_is_distinct_from_a_passing_probe(self):
        _, headers = self.pair()
        snapshot = STATUS | {"last_proxy_health": {"ok": True}, "application_health": {
            "at": 1700000000.25, "selections": SECRET_URL,
            "checks": {"rules-https": "failed", "strict-https": "passed", "url": SECRET_URL},
        }}
        with patch.object(console.subprocess, "run", return_value=subprocess.CompletedProcess(
                [], 0, stdout=json.dumps(snapshot).encode())):
            result = self.request("/api/status", headers=headers)[2]["result"]
        self.assertTrue(result["last_proxy_health"]["ok"])
        self.assertEqual(result["application_health"], {
            "at": 1700000000, "checks": {"rules-https": "failed", "strict-https": "passed"}})
        self.assertNotIn(SECRET_URL, json.dumps(result))

    def test_node_source_tracks_registration_without_disclosing_it(self):
        def marker(identity, revision, generation=1):
            state = STATUS | {"source_trust": {"source_id": identity, "revision": revision, "url": SECRET_URL},
                              "routing_epoch": generation}
            with patch.object(console.subprocess, "run", return_value=subprocess.CompletedProcess(
                    [], 0, stdout=json.dumps(state).encode())):
                result = console.public_status({"status": "/fixture/proxy-status"})
            self.assertNotIn("source_trust", result)
            self.assertNotIn(SECRET_URL, json.dumps(result))
            return result.get("node_source")

        first = marker("primary", "a" * 12)
        self.assertTrue(console.valid_digest(first))
        self.assertEqual(first, marker("primary", "a" * 12, generation=2))
        self.assertNotEqual(first, marker("primary", "b" * 12))
        self.assertNotEqual(first, marker("backup", "a" * 12))
        self.assertIsNone(marker(SECRET_URL, "a" * 12))
        self.assertIsNone(marker("primary", SECRET_URL))

    def test_write_checks_origin_and_action_allowlist(self):
        _, token = self.pair()
        self.assertEqual(self.request("/api/action", {"action": "proxy.on"},
                                      headers=token | {"Origin": "null"})[0], 403)
        self.assertEqual(self.request("/api/action", {"action": "systemctl"}, headers=token)[0], 404)
        self.assertEqual(self.request("/api/action", {"action": "proxy.on", "unit": "any"}, headers=token)[0], 400)
        status, _, body = self.request("/api/action", {"action": "proxy.on"}, headers=token)
        self.assertEqual(status, 200)
        self.assertEqual(body["result"], {"result": "applied"})

    def test_rule_egress_reports_the_catchall_selection_and_delay(self):
        rules = {"rules": [{"type": "Match", "payload": "", "proxy": "lf-remote"}]}

        def controller(settings, method, path, body=None):
            return rules if path == "/rules" else NODES

        with patch.object(console, "controller", side_effect=controller):
            self.assertEqual(console.rule_egress({}), {
                "group": "lf-remote", "node": "东京 · 01", "type": "Vless", "delay": 42})

    def test_rule_egress_follows_nested_groups_to_the_leaf(self):
        rules = {"rules": [{"type": "Match", "payload": "", "proxy": "catch-all"}]}
        nested = {
            "catch-all": {"type": "Selector", "now": "proxy-select", "all": ["proxy-select"]},
            "proxy-select": {"type": "Selector", "now": "node-a", "all": ["node-a"]},
            "node-a": {"type": "Vless", "history": [{"delay": 88}]},
        }
        with patch.object(console, "controller", return_value=rules), \
                patch.object(console, "node_catalog", return_value=nested):
            self.assertEqual(console.rule_egress({}), {
                "group": "catch-all", "node": "node-a", "type": "Vless", "delay": 88,
            })

    def test_only_the_selected_group_is_written_and_new_summary_tracks_its_leaf(self):
        _, headers = self.pair()
        group = "分流 / Apps"
        catalog = NODES | {
            "lf-dns": {"type": "Selector", "now": "DNS", "all": ["DNS"], "hidden": True},
            "DNS": {"type": "Trojan"},
            group: {"type": "Selector", "now": "香港 · 02", "all": ["香港 · 02", "Other"]},
            "Other": {"type": "Vless"},
        }
        writes = []

        def controller(settings, method, path, body=None):
            if method == "GET" and path == "/rules":
                return {"rules": [{"type": "Final", "proxy": group, "payload": SECRET_URL}]}
            writes.append((method, path, body))
            catalog[group]["now"] = body["name"]

        with patch.object(console, "node_catalog", return_value=catalog), \
                patch.object(console, "controller", side_effect=controller):
            def summary():
                return self.request("/api/rule-egress", headers=headers)[2]["result"]
            self.assertEqual(summary()["node"], "香港 · 02")
            action = {"action": "nodes.use", "group": group, "name": "Other"}
            self.assertEqual(self.request("/api/action", action, headers=headers)[0], 200)
            self.assertEqual(writes, [("PUT", "/proxies/" + quote(group, safe=""), {"name": "Other"})])
            self.assertEqual(summary(), {"group": group, "node": "Other", "type": "Vless"})
            groups = self.request("/api/nodes", headers=headers)[2]["result"]["groups"]
            self.assertEqual({g["name"]: g["selected"] for g in groups},
                             {group: "Other", "lf-remote": "东京 · 01", "lf-dns": "DNS"})

    def test_catchall_does_not_infer_a_selector_from_an_earlier_rule_or_leaf(self):
        earlier = {"type": "Match", "proxy": "lf-remote"}
        for tail in (None, {"type": "Domain", "proxy": "lf-remote"}, {"type": "Match"}):
            with patch.object(console, "controller", return_value={"rules": [earlier, tail]}):
                self.assertEqual(console.rule_egress({}), {})
        catalog = NODES | {"Auto": {"type": "URLTest", "now": "香港 · 02", "all": ["香港 · 02"]}}
        with patch.object(console, "node_catalog", return_value=catalog):
            names = [group["name"] for group in console.public_nodes({})["groups"]]
            for target in ("Auto", "香港 · 02"):
                rules = {"rules": [{"type": "Match", "proxy": target}]}
                with patch.object(console, "controller", return_value=rules):
                    result = console.rule_egress({})
                self.assertEqual(result["node"], "香港 · 02")
                self.assertNotIn(result["group"], names)

    def test_preferences_roundtrip_validation_and_index_injection(self):
        status, _, body = self.request("/api/preferences")
        self.assertEqual(status, 200)
        self.assertEqual(body["result"], {
            "palette": "valley", "appearance": "dark", "language": "en", "background": "space",
        })
        self.assertIn(b'<html lang="en" data-palette="valley" data-appearance="dark" '
                      b'data-language="en" data-background="space">',
                      console.render_index(self.web.index_template, body["result"]))
        changed = {"palette": "wuling", "appearance": "light", "language": "zh", "background": "terrain"}
        self.assertEqual(self.request("/api/preferences", changed)[0], 401)
        _, token = self.pair()
        status, _, body = self.request("/api/preferences", changed, headers=token)
        self.assertEqual(status, 200)
        self.assertEqual(body["result"], changed)
        self.assertEqual(self.request("/api/preferences")[2]["result"], changed)
        self.assertEqual(self.request("/api/preferences", {"palette": "wuling"}, headers=token)[0], 400)
        self.assertEqual(self.request("/api/preferences", changed | {"extra": 1}, headers=token)[0], 400)
        self.assertEqual(self.request("/api/preferences", changed | {"language": "fr"}, headers=token)[0], 400)
        self.assertEqual(self.request("/api/preferences", changed | {"background": "galaxy"}, headers=token)[0], 400)
        self.assertEqual(stat.S_IMODE(self.web.preferences_path.stat().st_mode), 0o600)
        self.assertEqual(json.loads(self.web.preferences_path.read_bytes()), changed)
        self.assertEqual(console.load_preferences(self.web.preferences_path), changed)
        page = console.render_index(self.web.index_template, changed)
        self.assertIn(b'lang="zh-CN"', page)
        self.assertIn(b'data-language="zh"', page)
        self.assertIn(b'data-palette="wuling"', page)
        self.assertIn(b'data-appearance="light"', page)
        self.assertIn(b'data-background="terrain"', page)

        legacy = {"palette": "valley", "appearance": "dark", "language": "en"}
        status, _, body = self.request("/api/preferences", legacy, headers=token)
        self.assertEqual(status, 200)
        self.assertEqual(body["result"], legacy | {"background": "terrain"})

    def test_legacy_preferences_get_defaults_for_missing_fields(self):
        for saved, defaults in (
            ({"appearance": "light"}, {"language": "en", "background": "space"}),
            ({"appearance": "dark", "language": "zh"}, {"background": "space"}),
            ({"appearance": "light", "language": "zh", "background": "unknown"}, {"background": "space"}),
        ):
            with self.subTest(saved=saved):
                saved = {"palette": "wuling", **saved}
                self.web.preferences_path.write_text(json.dumps(saved))
                self.assertEqual(console.load_preferences(self.web.preferences_path), saved | defaults)

    def test_asset_directory_follows_current_settings_until_console_changes(self):
        with tempfile.TemporaryDirectory() as directory:
            assets = Path(directory)
            (assets / "index.html").write_text("new")
            current = assets / "settings.json"
            current.write_text(json.dumps({"assets": str(assets), "console": console.__file__}))
            with patch.object(console, "CURRENT_SETTINGS", current):
                self.assertEqual(console.asset_directory({"assets": "/old"}, Path("/old")), assets)
                self.assertTrue(console.settings_are_current({"assets": "/old"}))
            current.write_text(json.dumps({"assets": str(assets), "console": "/old/console.py"}))
            with patch.object(console, "CURRENT_SETTINGS", current):
                self.assertFalse(console.settings_are_current({"assets": "/old"}))

    def test_proxy_on_without_a_desktop_session_is_still_successful(self):
        with tempfile.NamedTemporaryFile('w', suffix='.json') as settings:
            json.dump({'desktop_uid': os.getuid(), 'loginctl': 'loginctl'}, settings)
            settings.flush()
            with patch.object(console.sys, 'argv', ['mihomo-on', settings.name, 'on']), \
                    patch.object(console, 'session_property', return_value='wayland'), \
                    patch.object(console, 'perform', return_value={'result': 'applied'}), \
                    patch.object(console, 'display_console',
                                 side_effect=console.RequestError('local-session-required')):
                output, errors = io.StringIO(), io.StringIO()
                with redirect_stdout(output), redirect_stderr(errors):
                    self.assertIsNone(console.main())
        self.assertIn('proxy is active', errors.getvalue())

    def test_display_console_prints_pairing_and_opens_browser(self):
        credentials = {'url': 'http://127.0.0.1:12345', 'code': 'a' * 32}
        with patch.object(console, 'launch', return_value=credentials), \
                patch.object(console, 'start_user_service') as start, \
                patch.dict(console.os.environ, {'WAYLAND_DISPLAY': 'wayland-0'}, clear=False):
            output = io.StringIO()
            with redirect_stdout(output):
                console.display_console('settings', {'browser': '/bin/xdg-open'})
        self.assertIn('Mihomo WebUI:', output.getvalue())
        self.assertIn(credentials['url'], output.getvalue())
        self.assertIn(credentials['code'], output.getvalue())
        self.assertIn('Pairing code:', output.getvalue())
        start.assert_called_once_with({'browser': '/bin/xdg-open'}, 'mihomo-webui-browser',
                                      ['/bin/xdg-open', credentials['url']], exit_type='cgroup')


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--preview", action="store_true")
    parser.add_argument("--seconds", type=int, default=60)
    args, test_args = parser.parse_known_args()
    if not args.preview:
        unittest.main(argv=[sys.argv[0], *test_args])
        return
    with fixture() as web:
        print(json.dumps({"url": web.origin, "code": web.sessions.new_pair()}), flush=True)
        threading.Event().wait(args.seconds)


if __name__ == "__main__":
    main()
