"""Private suffix authorization and forwarding using synthetic DNS messages."""
import importlib.util
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import Mock

import dns.flags
import dns.message
import dns.rcode
import dns.rrset

path = sys.argv.pop(1) if len(sys.argv) > 1 else (
    Path(__file__).resolve().parents[3] / "system/config/network/dns/private_split.py")
spec = importlib.util.spec_from_file_location("private_split", path)
resolver = importlib.util.module_from_spec(spec)
spec.loader.exec_module(resolver)


class PrivateSplitTests(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.root = Path(work.name)
        self.settings = {"wireless": "wlo1", "scopes": {
            "corp.example": {"profileUuid": "approved", "resolver": "10.1.2.53"},
            "team.corp.example": {"profileUuid": "approved", "resolver": "fd00::53"},
        }}
        self.context = dict(interface="wlo1", uuid="approved", boot="current-boot", epoch="0",
                            ifindex=7, carrier_down_count=9)
        self.state = dict(status="applied", policy_version=5, private_split={
            "context": self.context, "until": 130, "authorization_epoch": "0",
            "scopes": {"corp.example": "10.1.2.53", "team.corp.example": "fd00::53"},
        })
        self.write("dns-policy/state.json", self.state)
        self.write("dns-policy/split-epoch", "0")
        self.write("proxy-mode/boot-id", "current-boot")
        self.write("proxy-mode/state.json", dict(mode="direct", policy_version=5))
        for name, value in (("carrier", "1"), ("ifindex", "7"), ("carrier_down_count", "9")):
            self.write("net/wlo1/" + name, value)

    def write(self, name, value):
        file = self.root / name
        file.parent.mkdir(exist_ok=True, parents=True)
        file.write_text(value if isinstance(value, str) else json.dumps(value))

    def grant(self, settings, suffix, now=100):
        return resolver.grant(settings, suffix, self.root, self.root / "net", lambda: now)

    def answer(self, name, forward, authorize=None):
        query = dns.message.make_query(name, "A")
        reply = resolver.answer(self.settings, query, authorize or self.grant, forward, lambda: 100)
        self.assertEqual(reply.id, query.id)
        self.assertFalse(reply.flags & dns.flags.AD)
        return reply

    def test_direct_and_rules_require_current_network_and_authorization(self):
        self.assertTrue(self.grant(self.settings, "corp.example"))
        self.assertIsNone(self.grant(self.settings, "corp.example", now=130))
        proxy = dict(mode="proxy", policy_version=5, routing_requested="rules", routing_applied="rules",
                     routing_phase="ready", authorization_lease_seconds=60)
        self.write("proxy-mode/state.json", proxy)
        self.assertIsNone(self.grant(self.settings, "corp.example"))
        self.write("proxy-mode/authorization.json", dict(boot_id="current-boot", policy_version=5,
                                                        until=130, authorization_epoch="0"))
        self.assertTrue(self.grant(self.settings, "corp.example"))
        for changed in (dict(routing_requested="proxy-only"), dict(routing_phase="verifying"),
                        dict(mode="blocked"), dict(policy_version=6)):
            self.write("proxy-mode/state.json", proxy | changed)
            self.assertIsNone(self.grant(self.settings, "corp.example"))
        self.write("proxy-mode/state.json", proxy)
        for name, original, changed in (
                ("net/wlo1/carrier", "1", "0"), ("net/wlo1/ifindex", "7", "8"),
                ("net/wlo1/carrier_down_count", "9", "10"), ("dns-policy/split-epoch", "0", "new")):
            self.write(name, changed)
            self.assertIsNone(self.grant(self.settings, "corp.example"))
            self.write(name, original)
        self.write("dns-policy/sleeping", "")
        self.assertIsNone(self.grant(self.settings, "corp.example"))

    def test_offline_or_unrelated_names_never_reach_upstream(self):
        upstream = Mock()
        self.assertEqual(self.answer(r"node.corp\.example", upstream).rcode(), dns.rcode.REFUSED)
        self.write("dns-policy/split-epoch", "new")
        for name in ("corp.example", "x.corp.example", "x.corp.example.public.example", "public.example"):
            self.assertEqual(self.answer(name, upstream).rcode(), dns.rcode.REFUSED)
        upstream.assert_not_called()

    def test_active_reply_is_uncached_and_a_network_change_discards_late_reply(self):
        def upstream(query, binding, deadline):
            self.assertEqual(binding[3], "10.1.2.53")
            self.assertEqual(deadline, 103)
            reply = dns.message.make_response(query)
            reply.flags |= dns.flags.AD
            reply.answer.extend([
                dns.rrset.from_text("alias.corp.example.", 60, "IN", "CNAME", "node.corp.example."),
                dns.rrset.from_text("node.corp.example.", 60, "IN", "A", "192.0.2.2"),
            ])
            return reply
        answer = self.answer("alias.corp.example", upstream)
        self.assertEqual([entry.ttl for entry in answer.answer], [0, 0])
        self.assertEqual(answer.answer[1][0].address, "192.0.2.2")

        def changed(*args):
            self.write("dns-policy/split-epoch", "new")
            return upstream(*args)
        self.assertEqual(self.answer("alias.corp.example", changed).rcode(), dns.rcode.REFUSED)

    def test_cross_scope_cname_requires_its_own_resolver(self):
        upstreams = []
        def upstream(query, binding, deadline):
            upstreams.append(binding[3])
            reply = dns.message.make_response(query)
            self.assertEqual(deadline, 103)
            target = "node.team.corp.example."
            if binding[3] == "10.1.2.53":
                reply.answer.extend([
                    dns.rrset.from_text("alias.corp.example.", 60, "IN", "CNAME", target),
                    dns.rrset.from_text(target, 60, "IN", "A", "192.0.2.1"),
                ])
            else:
                reply.answer.append(dns.rrset.from_text(target, 60, "IN", "A", "192.0.2.2"))
            return reply
        answer = self.answer("alias.corp.example", upstream)
        self.assertEqual(upstreams, ["10.1.2.53", "fd00::53"])
        self.assertEqual(answer.answer[1][0].address, "192.0.2.2")
        self.assertEqual([entry.ttl for entry in answer.answer], [0, 0])

        upstreams.clear()
        del self.state["private_split"]["scopes"]["team.corp.example"]
        self.write("dns-policy/state.json", self.state)
        denied = self.answer("alias.corp.example", upstream)
        self.assertEqual(denied.rcode(), dns.rcode.REFUSED)
        self.assertFalse(denied.answer)
        self.assertEqual(upstreams, ["10.1.2.53"])


if __name__ == "__main__":
    unittest.main()
