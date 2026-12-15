"""Offline gate, request policy and bootstrap tests. Run with the Hermes Python environment."""
import hashlib
import io
import json
import os
from pathlib import Path
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

from multidict import CIMultiDict

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "system/programs/hermes/matrix"))
import bot_profile
import gate
import ingress
import serve
import seed


class ModeTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.state = self.root / "state.json"
        self.lease = self.root / "authorization.json"
        self.identity = dict(policy_version=2, routing_epoch=1)
        self.state.write_text(json.dumps(dict(mode="proxy", **self.identity)))
        self.auth = dict(boot_id=Path("/proc/sys/kernel/random/boot_id").read_text().strip(),
                         until=time.clock_gettime(time.CLOCK_BOOTTIME) + 40, **self.identity)
        self.lease.write_text(json.dumps(self.auth))

    def action(self):
        calls = []
        gate.reconcile(lambda *args: calls.append(args), lambda: gate.allowed(self.root, os.getuid()), lambda: 1)
        self.assertEqual(len(calls), 1)
        self.assertIn("hermes-agent.service", calls[0])
        self.assertNotIn("hermes-backend.service", calls[0])
        self.assertNotIn("hermes-matrix.service", calls[0])
        self.assertIn("conduit.service", calls[0])
        return calls[0][0]

    def test_modes(self):
        self.assertEqual(self.action(), "start")
        for mode in ("direct", "blocked", "unknown", "Proxy", None, [], 1):
            self.state.write_text(json.dumps(dict(mode=mode, **self.identity)))
            self.assertEqual(self.action(), "stop")

    def test_bad_files(self):
        for data in ("", "{}", "null", "[]", "{", '{"mode":"proxy","mode":"proxy"}', " " * 16385):
            self.state.write_text(data)
            self.assertEqual(self.action(), "stop")
        self.state.rename(self.root / "missing")
        self.assertEqual(self.action(), "stop")
        self.state.symlink_to(self.root / "missing")
        self.assertEqual(self.action(), "stop")

    def test_permissions_and_lease(self):
        self.assertFalse(gate.allowed(self.root, os.getuid() + 1))
        self.state.chmod(0o666)
        self.assertEqual(self.action(), "stop")
        self.state.chmod(0o600)
        for key, value in (("until", 0), ("until", float("inf")), ("routing_epoch", 2),
                           ("boot_id", "old"), ("policy_version", 0)):
            self.lease.write_text(json.dumps({**self.auth, key: value}))
            self.assertEqual(self.action(), "stop")
        self.lease.rename(self.root / "expired")
        self.assertEqual(self.action(), "stop")

    def test_revocation_during_start(self):
        calls = []
        values = iter((True, False))
        gate.reconcile(lambda verb, *_: calls.append(verb), lambda: next(values), lambda: 1)
        self.assertEqual(calls, ["start", "stop"])

    def test_phone_only(self):
        marker = self.root / "phone.json"
        phone = lambda: gate.phone_epoch(marker, os.getuid())
        self.assertFalse(phone())
        for value in ("", "{", "false", "true", "1.0", "-1", "0", "{}"):
            marker.write_text(value)
            self.assertFalse(phone())
        marker.write_text("42")
        self.assertEqual(phone(), 42)
        marker.chmod(0o666)
        self.assertFalse(phone())
        calls = []
        gate.reconcile(lambda *args: calls.append(args), lambda: True, phone)
        self.assertEqual(calls, [("stop", gate.REMOTE), ("start", *gate.STACK)])

    def test_refuse_restore_over_used_profile(self):
        with self.assertRaises(RuntimeError):
            seed.install(self.root, "live.db", self.lease)


class ProfileTests(unittest.TestCase):
    def test_name_limit(self):
        for name in ("\u5c0f\u8d6b\u3000\u4e91", "\u30df\u30e9\u30a4", "\ub3c4\uc6b0\ubbf8", "\u6f22" * 32):
            self.assertEqual(bot_profile.display_name(name), name)
        self.assertEqual(bot_profile.display_name("\u304b\u3099" * 32), "\u304c" * 32)
        for name in ("\u6f22" * 33, " ", "\u3000", "a\nb"):
            with self.assertRaises(ValueError):
                bot_profile.display_name(name)

    def test_retry_only_in_terminal(self):
        def read():
            return bot_profile.read_option("\u5b57" * 33, bot_profile.display_name, "display name", "--name")

        with patch("sys.stdin.isatty", return_value=False), patch("builtins.input") as prompt:
            with self.assertRaisesRegex(SystemExit, "--name"):
                read()
            prompt.assert_not_called()
        with patch("sys.stdin.isatty", return_value=True), patch("sys.stderr", new=io.StringIO()):
            with patch("builtins.input", side_effect=["  ", "\u5c0f\u8d6b"]):
                self.assertEqual(read(), "\u5c0f\u8d6b")
            for answer in ("", EOFError(), KeyboardInterrupt()):
                with patch("builtins.input", side_effect=[answer]), self.assertRaisesRegex(SystemExit, "Cancelled"):
                    read()


class PolicyTests(unittest.TestCase):
    policy = dict(host="example.test", login="owner@example.test", owner="@owner:example.test",
                  bot="@bot:example.test", room="!private:example.test", addresses=["100.64.1.2", "fd7a::1"],
                  token_hash=hashlib.sha256(os.urandom(32)).hexdigest())

    def test_source(self):
        headers = CIMultiDict({"Tailscale-User-Login": self.policy["login"], "X-Forwarded-Proto": "https",
                               "X-Forwarded-Host": self.policy["host"], "X-Forwarded-For": "100.64.1.2"})
        self.assertTrue(ingress.tail_peer(headers, self.policy))
        headers["X-Forwarded-For"] = "fd7a::1"
        self.assertTrue(ingress.tail_peer(headers, self.policy))
        for name, value in (("X-Forwarded-For", "100.64.1.3"), ("X-Forwarded-For", "127.0.0.1"),
                            ("X-Forwarded-For", "100.64.1.2,100.64.1.3"), ("X-Forwarded-Proto", "http"),
                            ("Tailscale-Funnel-Request", "?1"), ("Tailscale-User-Login", "other@example.test"),
                            ("X-Forwarded-Host", "elsewhere.test")):
            bad = headers.copy()
            bad[name] = value
            self.assertFalse(ingress.tail_peer(bad, self.policy))
        headers.add("X-Forwarded-For", "100.64.1.2")
        self.assertFalse(ingress.tail_peer(headers, self.policy))
        self.assertFalse(ingress.tail_peer(CIMultiDict(), self.policy))

    def test_serve_does_not_replace_config(self):
        host = self.policy["host"]
        status = dict(BackendState="Running", Self=dict(DNSName=host + "."), CertDomains=[host],
                      CurrentTailnet=dict(MagicDNSEnabled=True))
        self.assertTrue(serve.eligible(status, host, {}, {}))
        for existing, funnel in (({"TCP": {}}, {}), ({}, {"AllowFunnel": {"host": True}})):
            self.assertFalse(serve.eligible(status, host, existing, funnel))
        status["CertDomains"] = None
        self.assertFalse(serve.eligible(status, host, {}, {}))

    def test_room_and_encryption(self):
        base = "/_matrix/client/v3/"
        room = "rooms/!private:example.test/"
        message = dict(algorithm="m.megolm.v1.aes-sha2", ciphertext="test")
        for local in (True, False):
            def can(method, path, body=message):
                return ingress.route_allowed(method, base + path, body, self.policy, local)
            self.assertTrue(can("PUT", room + "send/m.room.encrypted/id"))
            self.assertTrue(can("GET", room + "state/m.room.encryption"))
            self.assertEqual(can("GET", "pushers"), not local)
            self.assertFalse(can("POST", "pushers/set"))
            self.assertEqual(can("PUT", room + "redact/$event/txn", {}), not local)
            self.assertFalse(can("PUT", "rooms/other/redact/$event/txn", {}))
            self.assertFalse(can("PUT", room + "redact/$event/txn/other", {}))
            self.assertFalse(can("PUT", room + "send/m.room.encrypted/id", {}))
            self.assertFalse(can("GET", "publicRooms"))
            for method, path in (("POST", "createRoom"), ("POST", "register"), ("POST", "publicRooms"),
                                 ("PUT", "directory/list/room/x"), ("POST", room + "invite"),
                                 ("PUT", room + "send/m.room.message/id"), ("PUT", room + "state/m.room.join_rules"),
                                 ("PUT", "rooms/other/send/m.room.encrypted/id"), ("GET", room + "state/../send")):
                self.assertFalse(can(method, path))
            for who in ("owner", "bot", "maintenance"):
                login = {"type": "m.login.password", "identifier": {"type": "m.id.user", "user": who}}
                self.assertEqual(can("POST", "login", login), not local and who == "owner")

    def test_profile_changes_are_local_and_bot_only(self):
        base = "/_matrix/client/v3/profile/"
        target = base + self.policy["bot"] + "/"
        name = {"displayname": "\u5c0f\u52a9\u624b"}
        picture = {"avatar_url": "mxc://example.test/abc-123"}

        def allowed(path, body):
            return ingress.profile_write("PUT", path, body, self.policy)

        self.assertTrue(allowed(target + "displayname", name))
        self.assertTrue(allowed(target + "avatar_url", picture))
        self.assertFalse(allowed(base + self.policy["owner"] + "/displayname", name))
        self.assertFalse(allowed(target + "displayname", {**name, **picture}))
        for bad in ("", " ", "x\ny", "\u5b57" * 33, None):
            self.assertFalse(allowed(target + "displayname", {"displayname": bad}))
        for url in ("https://example.test/file", "mxc://other.test/abc", "mxc://example.test/../abc", None):
            self.assertFalse(allowed(target + "avatar_url", {"avatar_url": url}))
        for local in (True, False):
            self.assertFalse(ingress.route_allowed("PUT", target + "displayname", name, self.policy, local))
            self.assertFalse(ingress.route_allowed("PUT", target + "avatar_url", picture, self.policy, local))

    def test_local_media_only(self):
        def can(method, path):
            return ingress.route_allowed(method, "/_matrix/" + path, {}, self.policy, False)
        self.assertTrue(can("POST", "media/v3/upload"))
        self.assertTrue(can("GET", "client/v1/media/config"))
        self.assertTrue(can("GET", "client/v1/media/download/example.test/abc123"))
        for route in ("client/v1/media/preview_url", "media/v3/preview_url",
                      "client/v1/media/download/other.test/abc", "media/v3/download/example.test/abc",
                      "client/v1/media/download/example.test/abc/../other", "media/v3/upload"):
            self.assertFalse(can("GET", route), route)


if __name__ == "__main__":
    unittest.main()
