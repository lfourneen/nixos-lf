"""Security regressions: real policy functions, isolated tools, no live network."""

from concurrent.futures import ThreadPoolExecutor
import contextlib
import copy
import importlib.util
import io
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import socket
import shlex
import stat
import struct
import threading
import time
import tempfile
import unittest
from unittest.mock import patch


ROOT = (Path(os.environ["NETWORK_SOURCES"]) if "NETWORK_SOURCES" in os.environ
        else Path(__file__).resolve().parents[3])
MODULE_PATHS = {'alerts': 'system/config/network/firewall/alerts.py',
 'app_health': 'system/config/network/proxy/application_health.py',
 'dns_budget': 'system/config/network/dns/dns_budget.py',
 'dns_policy': 'system/config/network/dns/dns_policy.py',
 'dns_sleep': 'system/config/network/dns/dns_sleep.py',
 'dnssec_probe': 'system/config/network/dns/dnssec_probe.py',
 'egress_policy': 'system/config/network/firewall/egress_policy.py',
 'events': 'system/config/network/proxy/events.py',
 'core_network': 'system/config/network/proxy/core_network.py',
 'core_loopback': 'system/config/network/proxy/core_loopback.py',
 'guest_policy': 'system/config/network/guests/guest_policy.py',
 'health': 'system/config/network/proxy/health.py',
 'host_checks': 'system/config/network/proxy/host_checks.py',
 'inspect': 'system/config/network/diagnostics/inspect.py',
 'ip_tunnel': 'system/config/network/proxy/ip_tunnel.py',
 'posture': 'system/config/network/diagnostics/posture.py',
 'link': 'system/config/network/identity/link.py',
 'link_identity': 'system/config/network/identity/link_identity.py',
 'listeners': 'system/config/network/proxy/listeners.py',
 'nm_dns': 'system/config/network/dns/nm_dns.py',
 'preflight': 'system/programs/mihomo/service/preflight.py',
 'resolved_policy': 'system/config/network/dns/resolved_policy.py',
 'rpdb': 'system/config/network/proxy/rpdb.py',
 'rules': 'system/config/network/firewall/rules.py',
 'state': 'system/config/network/proxy/state.py',
 'udp_health': 'system/config/network/proxy/udp_health.py',
 'status': 'home/config/mihomo/status.py',
 'tailscale_contract': 'system/config/network/tailscale/tailscale_contract.py',
 'tun': 'system/config/network/proxy/tun.py',
 'upgrades': 'system/config/network/maintenance/upgrades.py'}


def module(name):
    spec = importlib.util.spec_from_file_location(name, ROOT / MODULE_PATHS[name])
    result = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(result)
    return result


health, link, rules, nm_dns = (module(name) for name in ("health", "link", "rules", "nm_dns"))
app_health = module('app_health')
dns_policy, resolved_policy, state, alerts = (module(name) for name in ("dns_policy", "resolved_policy", "state", "alerts"))
events, dns_sleep = (module(name) for name in ("events", "dns_sleep"))
listeners = module('listeners')
tun = module('tun')
dnssec_probe = module('dnssec_probe')
dns_budget = module('dns_budget')
egress_policy = module('egress_policy')
guest_policy = module('guest_policy')
SOURCE = (ROOT / "system/config/network/proxy/coordinator.nix").read_text()


def shell_function(name, controlled_sources=False):
    match = re.search(r"^    " + name + r"\(\) \{\n.*?^    \}", SOURCE, re.M | re.S)
    if not match:
        raise AssertionError(f"missing shell function {name}")
    body = match.group(0).replace("''${", "${")
    return re.sub(r"\$\{lib\.optionalString config\.my\.proxy\.(controlledSources|runtimeRouting) ''\n(.*?)^\s*''\}",
                  lambda value: value.group(2) if controlled_sources and value.group(1) == 'controlledSources' else '',
                  body, flags=re.M | re.S)


class ApplicationHealthTests(unittest.TestCase):
    def test_preserves_connect_verdict_when_tls_fails(self):
        peer = unittest.mock.MagicMock()
        peer.__enter__.return_value = peer
        peer.recv.side_effect = [b'HTTP/1.1 200 Connection established\r\n', b'\r\n']
        context = unittest.mock.Mock()
        context.wrap_socket.side_effect = app_health.ssl.SSLError('certificate rejected')
        with patch.object(app_health.socket, 'socket', return_value=peer), \
                patch.object(app_health.ssl, 'create_default_context', return_value=context):
            result = app_health.strict_https('/fixture/strict.sock', 'https://probe.example/')
        self.assertEqual(result, {'strict-connect': 'passed', 'strict-https': 'failed'})
        peer.sendall.assert_called_once_with(b'CONNECT probe.example:443 HTTP/1.1\r\nHost: probe.example:443\r\n\r\n')
        context.wrap_socket.assert_called_once_with(peer, server_hostname='probe.example')

    def test_application_samples_require_ready_b_and_current_selections(self):
        settings = dict(max_age=120, verification_max_age=420, setpriv='setpriv', uid=1000, gid=100,
                        python='python3', ip='ip')
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / 'proxy-application-health').mkdir()
            report = root / 'proxy-application-health/status.json'
            with patch.object(state, 'readiness', return_value={'ready': False}), \
                    patch.object(app_health, 'has_uplink') as uplink, \
                    patch.object(app_health, 'selections') as select:
                app_health.run(settings, 'settings', state, root)
                uplink.assert_not_called()
                select.assert_not_called()
            for selected in ('different', 'same'):
                with patch.object(state, 'readiness', return_value={'ready': True}), \
                        patch.object(state, 'application_probe_binding', return_value={'policy_version': 1}), \
                        patch.object(app_health, 'has_uplink', return_value=True), \
                        patch.object(app_health, 'selections', side_effect=['same', selected]), \
                        patch.object(app_health.subprocess, 'run', return_value=subprocess.CompletedProcess(
                            [], 0, b'{"system-dns":"passed","rules-https":"failed"}')) as worker, \
                        contextlib.redirect_stdout(io.StringIO()):
                    app_health.run(settings, 'settings', state, root)
                args = worker.call_args.args[0]
                self.assertIn('--clear-groups', args)
                self.assertEqual(args[args.index('--reuid') + 1], '1000')
                self.assertEqual(report.exists(), selected == 'same')

    def test_chain_alert_samples_current_route_once_without_selector_recovery(self):
        settings = dict(max_age=120, verification_max_age=420, ip='ip', recovery_tool='health.py')
        binding = dict(boot_id='boot', snapshot='f' * 64, routing_epoch=7, routing_policy_digest='abc')
        ready = dict(ready=True, chain=dict(entry='one', exit='two'), routing_requested='rules',
                     routing_applied='rules', routing_phase='ready', last_proxy_health=dict(ok=True, entry_stamp='vm'))
        now = time.time()
        alert = dict(boot_id='boot', digest=binding['snapshot'], routing_epoch=7, routing_policy_digest='abc',
                     chain=ready['chain'], entry_stamp='vm', at=now - 1, ok=False, failure_stage='tun-request-timeout')
        passed = {'system-dns': 'passed', 'rules-https': 'passed'}
        with tempfile.TemporaryDirectory() as directory, \
                patch.object(state, 'readiness', return_value=ready), \
                patch.object(state, 'application_probe_binding', return_value=binding), \
                patch.object(app_health, 'has_uplink', return_value=True), \
                patch.object(app_health, 'selections', return_value='same'), \
                patch.object(app_health, 'repair') as repair, \
                patch.object(app_health, 'desktop_sample', return_value=passed) as sample, \
                contextlib.redirect_stdout(io.StringIO()) as log:
            root = Path(directory)
            failure = root / 'proxy-mode/health-failure.json'
            report = root / 'proxy-application-health/status.json'
            failure.parent.mkdir()
            report.parent.mkdir()
            previous = dict(binding=binding, selections='same', checks=passed, at=now - 120,
                            monotonic_seconds=time.clock_gettime(time.CLOCK_BOOTTIME) - 120)
            report.write_text(json.dumps(previous))
            def tick(**changes):
                failure.write_text(json.dumps(alert | changes))
                app_health.run(settings, 'settings', state, root)

            for change in (dict(boot_id='old'), dict(routing_epoch=6), dict(routing_policy_digest='old'),
                           dict(chain={}), dict(entry_stamp='old'), dict(digest='old'), dict(ok=True),
                           dict(failure_stage='unknown'), dict(at=now - 31), dict(at=now + 100)):
                tick(**change)
            sample.assert_not_called()
            tick()
            self.assertIn('epoch=7 after=tun-request-timeout', log.getvalue())
            tick(at=time.time())  # Rate limit a second alert.
            previous['at'] = state.read(report)['at']
            report.write_text(json.dumps(previous))
            tick()  # An older alert cannot be replayed after the cooldown.
            sample.assert_called_once()
            repair.assert_not_called()

    def test_automatic_application_recovery_rechecks_healthy_paths_and_respects_manual_reselection(self):
        settings = dict(max_age=120, verification_max_age=420, ip='ip', group_socket='controller',
                        strict_url='https://strict.example/', recovery_tool='health.py')
        ready = dict(ready=True, routing_requested='rules', routing_applied='rules',
                     routing_phase='ready', last_proxy_health={'ok': True})
        binding = dict(snapshot='f' * 64, routing_epoch=7, routing_policy_digest='abc')
        passed = {'system-dns': 'passed', 'rules-https': 'passed'}
        failed = passed | {'rules-https': 'failed'}
        tools = unittest.mock.Mock(EXIT_ISSUES=health.EXIT_ISSUES)
        probe = tools.Probe.return_value
        probe.application_selection.side_effect = [
            ('a', ['b'], {'token': token}) for token in ('healthy', 'initial', 'operator', 'operator')]
        probe.diagnostics = {}
        probe.remote_alternative.return_value = 'b'
        probe.try_leaf.side_effect = lambda selector, candidate, check: check()
        with tempfile.TemporaryDirectory() as directory, \
                patch.object(state, 'readiness', return_value=ready), \
                patch.object(state, 'application_probe_binding', return_value=binding), \
                patch.object(app_health, 'has_uplink', return_value=True), \
                patch.object(app_health, 'selections', return_value='same'), \
                patch.object(app_health, 'load_recovery', return_value=tools), \
                patch.object(app_health, 'desktop_sample', side_effect=[passed, failed, failed, failed, passed]) as check, \
                contextlib.redirect_stdout(io.StringIO()):
            root = Path(directory)
            report = root / 'proxy-application-health/status.json'
            report.parent.mkdir()
            def run_after(seconds):
                if report.exists():
                    data = state.read(report)
                    data['monotonic_seconds'] -= seconds
                    report.write_text(json.dumps(data))
                app_health.run(settings, 'settings', state, root)

            run_after(0)
            probe.observe_exit.assert_called_once_with({'token': 'healthy'}, 'a')
            run_after(30)
            self.assertEqual(check.call_count, 1)
            run_after(31)
            run_after(16)
            probe.remote_alternative.assert_not_called()
            run_after(16)
            probe.remote_alternative.assert_called_once_with('a', ['b'], settings['strict_url'], {'token': 'operator'})
            probe.try_leaf.assert_called_once()
            self.assertEqual(check.call_count, 5)
            result = state.application_health(root)
            self.assertIn('recovered_at', result)
            self.assertEqual(result['checks'], passed)
            self.assertNotIn('failed_selection', state.read(report))

    def test_recent_strict_switch_confirms_twice_without_waiting_for_the_timer(self):
        settings = dict(max_age=120, verification_max_age=420, ip='ip', group_socket='controller',
                        strict_url='https://strict.example/', recovery_tool='health.py')
        ready = dict(ready=True, routing_requested='rules', routing_applied='rules', routing_phase='ready',
                     last_proxy_health={'ok': True, 'remote_recovered_at': time.time()})
        binding = dict(snapshot='f' * 64, routing_epoch=7, routing_policy_digest='abc')
        passed = {'system-dns': 'passed', 'rules-https': 'passed'}
        failed = passed | {'rules-https': 'failed'}
        for token in ('initial', 'operator'):
            tools = unittest.mock.Mock()
            probe = tools.Probe.return_value
            probe.application_selection.side_effect = [('a', ['b'], {'token': t}) for t in ('initial', token)]
            probe.diagnostics = {}
            probe.remote_alternative.return_value = 'b'
            probe.try_leaf.side_effect = lambda selector, candidate, check: check()
            with tempfile.TemporaryDirectory() as directory, \
                    patch.object(state, 'readiness', return_value=ready), \
                    patch.object(state, 'application_probe_binding', return_value=binding), \
                    patch.object(app_health, 'has_uplink', return_value=True), \
                    patch.object(app_health, 'selections', return_value='same'), \
                    patch.object(app_health, 'load_recovery', return_value=tools), \
                    patch.object(app_health.time, 'sleep') as pause, \
                    patch.object(app_health, 'desktop_sample', side_effect=[failed, failed, passed]) as check, \
                    contextlib.redirect_stdout(io.StringIO()):
                root = Path(directory)
                (root / 'proxy-application-health').mkdir()
                app_health.run(settings, 'settings', state, root)
                pause.assert_called_once_with(2)
                self.assertEqual(check.call_count, 3 if token == 'initial' else 2)
                self.assertEqual(probe.try_leaf.called, token == 'initial')

    def test_application_never_enters_a_live_trial_for_a_responsive_different_exit(self):
        settings = dict(group_socket='controller', strict_url='https://strict.example/', recovery_tool='health.py')
        binding = dict(snapshot='f' * 64, routing_epoch=7, routing_policy_digest='abc')
        failed = {'system-dns': 'passed', 'rules-https': 'failed'}
        previous = dict(checks=failed, failed_selection=app_health.hashlib.sha256(b'initial').hexdigest())
        activity = {}
        def api(self, path, *args, body=None):
            if body is None:
                return {'ok': path.startswith('/proxies/b/')}
            if body != dict(action='compare', name='b', token='initial'):
                raise AssertionError('a trial was requested before exit verification')
            return {'exit': 'different'}
        with patch.object(app_health, 'load_recovery', return_value=health), \
                patch.object(health.Probe, 'application_selection', return_value=(
                    'a', ['b'], {'path': '/fixture', 'token': 'initial'})), \
                patch.object(health.Probe, 'survey', return_value=[]), \
                patch.object(health.Probe, 'api', api):
            outcome = app_health.repair(settings, binding, previous, self.fail, lambda: True,
                                        Path('/run'), activity=activity)
        self.assertIsNone(outcome[1])
        self.assertEqual(activity['exit_check'], 'different')
        self.assertEqual(activity['alternatives_ok'], 1)

    def test_application_trial_rolls_back_on_failed_desktop_proof_or_lost_authority(self):
        settings = dict(group_socket='controller', strict_url='https://strict.example/', recovery_tool='health.py')
        binding = dict(snapshot='f' * 64, routing_epoch=7, routing_policy_digest='abc')
        failed = {'system-dns': 'passed', 'rules-https': 'failed'}
        previous = dict(checks=failed, failed_selection=app_health.hashlib.sha256(b'initial').hexdigest())
        for authorized, result in [([True, False], 'passed'), ([True], 'failed')]:
            requests = []
            def api(self, path, *args, body=None, **kwargs):
                requests.append(body['action'])
                return {'token': 'trial'}

            with patch.object(app_health, 'load_recovery', return_value=health), \
                    patch.object(health.Probe, 'application_selection', return_value=(
                        'a', ['b'], {'path': '/fixture', 'token': 'initial'})), \
                    patch.object(health.Probe, 'remote_alternative', return_value='b'), \
                    patch.object(health.Probe, 'api', api):
                sample = lambda: failed | {'rules-https': result}
                outcome = app_health.repair(settings, binding, previous, sample, iter(authorized).__next__, Path('/run'))
                self.assertIsNone(outcome[1])
                self.assertEqual(requests, ['trial', 'rollback'])

    def test_scheduled_probe_skips_when_only_defaults_are_down(self):
        settings = dict(max_age=120, verification_max_age=420, ip='ip')
        routes = [subprocess.CompletedProcess([], 0, b'[{"dev":"ens1","flags":["linkdown"]}]'),
                  subprocess.CompletedProcess([], 0, b'[]')]
        with patch.object(state, 'readiness', return_value={'ready': True}), \
                patch.object(state, 'application_probe_binding', return_value={'policy_version': 1}), \
                patch.object(app_health.subprocess, 'run', side_effect=routes), \
                patch.object(app_health, 'selections') as select:
            app_health.run(settings, 'settings', state)
        select.assert_not_called()

    def test_route_lookup_timeout_allows_an_ipv6_uplink(self):
        routes = [subprocess.TimeoutExpired(['ip'], 1),
                  subprocess.CompletedProcess([], 0, b'[{"dev":"wlo1","flags":[]}]')]
        with patch.object(app_health.subprocess, 'run', side_effect=routes) as run:
            self.assertTrue(app_health.has_uplink('ip'))
        self.assertEqual([call.args[0][2] for call in run.call_args_list], ['-4', '-6'])
        for call in run.call_args_list:
            self.assertEqual(call.args[0][5:], ['table', 'main', 'type', 'unicast', 'default'])
            self.assertEqual(call.kwargs['timeout'], 1)


class ClientDNSProbeTests(unittest.TestCase):
    def probe(self, replies, pool='198.18.0.0/16', budget=20, fast=True):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            dig = root / 'dig'
            dig.write_text('#!' + sys.executable + '\n' + '''
import json, os, sys, time
from pathlib import Path
path = Path(os.environ['DNS_TEST_CALLS'])
calls = json.loads(path.read_text()) if path.exists() else []
replies = json.loads(os.environ['DNS_TEST_REPLIES'])
reply = replies[min(len(calls), len(replies)-1)]
calls.append(sys.argv[-2])
path.write_text(json.dumps(calls))
time.sleep(reply.get('sleep', 0))
print(reply.get('answer', ''))
sys.exit(reply.get('status', 0))
''')
            dig.chmod(0o755)
            checker = root / 'check'
            checker.write_text('#!/bin/sh\nexec ' + shlex.quote(sys.executable) + ' ' +
                               shlex.quote(str(ROOT / MODULE_PATHS['rules'])) + ' "$@"\n')
            checker.chmod(0o755)
            environment = dict(os.environ, DIG=str(dig), DNS_PORT='1054', RULE_CHECK=str(checker),
                               DNS_TEST_CALLS=str(root / 'calls'), DNS_TEST_REPLIES=json.dumps(replies))
            script = 'set -Eeuo pipefail\nsource "$1"\n'
            if fast:
                script += 'sleep() { SECONDS=$((SECONDS + $1)); }\n'
            script += '''
if client_dns "$2" "$3" global.example backup.example; then
  exit 0
fi
printf '%s\\n' "$client_dns_error" >&2
exit 1
'''
            started = time.monotonic()
            result = subprocess.run(['bash', '-c', script, 'test',
                                     str(ROOT / 'system/config/network/firewall/client_dns.sh'),
                                     pool, str(budget)], env=environment,
                                    text=True, capture_output=True, timeout=5)
            calls = json.loads((root / 'calls').read_text())
            return result, calls, time.monotonic() - started

    def test_timeout_empty_and_outside_pool_retry_without_errexit(self):
        result, calls, _ = self.probe([{'status': 9}, {}, {'answer': '203.0.113.1'},
                                       {'answer': '198.18.0.7'}])
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(calls, ['global.example', 'backup.example'] * 2)

    def test_redir_host_requires_an_address_not_a_diagnostic_or_cname(self):
        result, calls, _ = self.probe([{'answer': ';; communications error'},
                                       {'answer': 'alias.example.'},
                                       {'answer': '203.0.113.9'}], pool='0.0.0.0/0')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(len(calls), 3)

    def test_failed_rounds_and_slow_tools_are_bounded(self):
        result, calls, _ = self.probe([{'status': 9}], budget=1)
        self.assertEqual(result.returncode, 1)
        self.assertLessEqual(len(calls), 2)
        result, calls, elapsed = self.probe([{'sleep': 3}], budget=1, fast=False)
        self.assertEqual(result.returncode, 1)
        self.assertEqual(len(calls), 1)
        self.assertLess(elapsed, 2)


class DirectEgressPolicyTests(unittest.TestCase):
    def test_canonical_scoped_grants(self):
        policy = {'scopes': ['10.0.0.0/8', 'fc00::/7', 'ff00::/8'],
                  'exceptions': [{'cidr': '10.44.0.1/32', 'tcpPorts': [443], 'udpPorts': []},
                                 {'cidr': 'ff02::fb/128', 'tcpPorts': [], 'udpPorts': [5353]}],
                  'timeServerCidrs': ['203.0.113.10/32', '2001:db8::10/128']}
        egress_policy.validate(policy)
        for cidr in ('10.44.0.1/24', '203.0.113.10/32', '::/0', 'fc00::1/64'):
            candidate = copy.deepcopy(policy)
            candidate['exceptions'][0]['cidr'] = cidr
            with self.subTest(cidr=cidr), self.assertRaises(ValueError):
                egress_policy.validate(candidate)

    def test_time_restriction_does_not_accept_global_or_multicast_targets(self):
        policy = {'scopes': [], 'exceptions': [], 'timeServerCidrs': []}
        for cidr in ('0.0.0.0/0', '::/0', '239.0.0.0/8', 'ff02::/16', '203.0.113.1/24'):
            with self.subTest(cidr=cidr), self.assertRaises(ValueError):
                egress_policy.validate(policy | {'timeServerCidrs': [cidr]})


class GuestPolicyTests(unittest.TestCase):
    def policy(self):
        return {
            'known': ['virbr0', 'waydroid0'], 'interfaces': ['virbr0', 'waydroid0', 'ap0'],
            'networks': [
                {'interface': 'virbr0', 'trust': 'trusted', 'sourceCidrs': ['192.168.122.0/24'],
                 'gateways': ['192.168.122.1'], 'hostTcpPorts': [], 'hostUdpPorts': []},
                {'interface': 'waydroid0', 'trust': 'restricted', 'sourceCidrs': ['192.168.240.0/24', 'fd42:240::/64'],
                 'gateways': ['192.168.240.1', 'fd42:240::1'], 'hostTcpPorts': [8080], 'hostUdpPorts': []},
                {'interface': 'ap0', 'trust': 'restricted', 'sourceCidrs': ['10.42.0.0/24'],
                 'gateways': ['10.42.0.1'], 'hostTcpPorts': [], 'hostUdpPorts': []}],
            'exceptions': [{'interface': 'ap0', 'cidr': '10.1.2.3/32', 'tcpPorts': [443], 'udpPorts': []}],
            'socketUsers': [{'name': 'guestnet', 'uid': 1100}],
            'socketExceptions': [{'user': 'guestnet', 'interface': 'ens1', 'cidr': '10.1.2.3/32',
                                  'tcpPorts': [443], 'udpPorts': []}],
            'users': {'root': 0, 'nobody': 65534, 'lfour': 1000, 'guestnet': 1100, 'mihomo-core': 982},
            'protectedUsers': ['root', 'nobody', 'lfour', 'mihomo-core'],
            'tunInterface': 'Mihomo', 'forbiddenInterfaces': ['lo', 'ens1', 'wlo1', 'Mihomo', 'tailscale0'],
            'privateScopes': ['10.0.0.0/8', '192.168.0.0/16', 'fc00::/7'],
            'sourceScopes': ['10.0.0.0/8', '192.168.0.0/16', 'fc00::/7'],
            'unsafe4': ['0.0.0.0/8', '127.0.0.0/8', '169.254.169.254/32', '198.18.0.0/15'],
            'unsafe6': ['::/96', '::1/128', 'ff00::/8'], 'reservedPorts': [1056, 1059, 1060, 7897, 33332],
            'internalTargets': ['10.222.0.0/30', 'fd42:222::/64']}

    def test_scoped_roles_cover_all_networks(self):
        guest_policy.validate(self.policy())
        for cidr in ('10.1.2.3/24', '203.0.113.10/32', '0.0.0.0/0', 'fc00::1/64', '::ffff:192.168.0.0/112'):
            candidate = self.policy()
            candidate['exceptions'][0]['cidr'] = cidr
            with self.subTest(cidr=cidr), self.assertRaises(ValueError):
                guest_policy.validate(candidate)

    def test_sources_and_gateways_cannot_borrow_another_role(self):
        mutations = [
            lambda p: p['networks'][1].update(sourceCidrs=['192.168.122.0/24']),
            lambda p: p['networks'][1].update(sourceCidrs=['192.168.240.1/24']),
            lambda p: p['networks'][1].update(sourceCidrs=['203.0.113.0/24']),
            lambda p: p['networks'][1].update(gateways=['192.168.122.1']),
            lambda p: p['networks'][1].update(gateways=[]),
            lambda p: p['networks'].pop(),
            lambda p: p['interfaces'].remove('virbr0'),
            lambda p: p.update(declaredInterfaces=['virb0']),
            lambda p: p['exceptions'][0].update(interface='ens1'),
            lambda p: p['exceptions'][0].update(tcpPorts=[]),
            lambda p: p['exceptions'][0].update(tcpPorts=[0]),
        ]
        for change in mutations:
            candidate = self.policy(); change(candidate)
            with self.subTest(change=change), self.assertRaises(ValueError):
                guest_policy.validate(candidate)

    def test_socket_guests_require_a_distinct_nonprivileged_identity(self):
        for name, uid in [('root', 0), ('lfour', 1000), ('nobody', 65534), ('mihomo-core', 982), ('missing', None)]:
            candidate = self.policy(); candidate['socketUsers'] = [{'name': name, 'uid': uid}]
            with self.subTest(name=name), self.assertRaises(ValueError): guest_policy.validate(candidate)
        candidate = self.policy(); candidate['users']['alias'] = 1100
        with self.assertRaises(ValueError): guest_policy.validate(candidate)
        for values in ({'user': 'lfour'}, {'interface': 'lo'}, {'interface': 'Mihomo'},
                       {'tcpPorts': [53]}, {'cidr': '203.0.113.10/32'}):
            candidate = self.policy(); candidate['socketExceptions'][0].update(values)
            with self.subTest(values=values), self.assertRaises(ValueError): guest_policy.validate(candidate)


    def test_delegated_identities_remain_owned_by_one_guest_account(self):
        candidate = self.policy()
        candidate['subUidRanges'] = {'guestnet': [{'startUid': 400000, 'count': 65536}],
                                     'lfour': [{'startUid': 200000, 'count': 65536}]}
        candidate['socketUsers'][0]['uidRanges'] = candidate['subUidRanges']['guestnet']
        guest_policy.validate(candidate)

        for other in ({'startUid': 400100, 'count': 65536}, {'startUid': 400000, 'count': 65536}):
            bad = copy.deepcopy(candidate); bad['subUidRanges']['lfour'] = [other]
            with self.subTest(other=other), self.assertRaises(ValueError): guest_policy.validate(bad)
        bad = copy.deepcopy(candidate); bad['users']['service'] = 400010
        with self.assertRaises(ValueError): guest_policy.validate(bad)
        bad = copy.deepcopy(candidate); bad['socketUsers'][0]['uidRanges'] = [{'startUid': 500000, 'count': 65536}]
        with self.assertRaises(ValueError): guest_policy.validate(bad)

    def test_reserved_ports_require_a_remote_guest_destination(self):
        for key in ('exceptions', 'socketExceptions'):
            for cidr in ('10.222.0.2/32', 'fd42:222::2/128', '192.168.122.1/32'):
                candidate = self.policy()
                candidate[key][0].update(cidr=cidr, tcpPorts=[1059])
                with self.subTest(key=key, cidr=cidr), self.assertRaises(ValueError):
                    guest_policy.validate(candidate)
            candidate = self.policy()
            candidate[key][0]['tcpPorts'] = [1059]
            guest_policy.validate(candidate)

    def test_delegated_group_ranges_cannot_share_another_role(self):
        candidate = self.policy()
        candidate['subGidRanges'] = {'guestnet': [{'startGid': 500000, 'count': 65536}],
                                     'lfour': [{'startGid': 200000, 'count': 65536}]}
        candidate['socketUsers'][0]['gidRanges'] = candidate['subGidRanges']['guestnet']
        candidate['groups'] = {'guestnet': 1100, 'users': 100}
        guest_policy.validate(candidate)
        changes = [
            lambda p: p['subGidRanges'].update(lfour=[{'startGid': 500010, 'count': 65536}]),
            lambda p: p['subGidRanges']['guestnet'].append({'startGid': 500010, 'count': 10}),
            lambda p: p['groups'].update(alias=500001),
            lambda p: p['socketUsers'][0].update(gidRanges=[]),
        ]
        for change in changes:
            bad = copy.deepcopy(candidate)
            change(bad)
            with self.subTest(change=change), self.assertRaises(ValueError):
                guest_policy.validate(bad)


class HealthTests(unittest.TestCase):
    graph = {'Group': {'type': 'Selector', 'now': 'Good'}, 'Good': {'type': 'Shadowsocks'},
             'DIRECT': {'type': 'Direct'}}

    def test_routing_health_cannot_reuse_a_different_policy_or_epoch(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / 'boot-id').write_text('fixture-boot')
            record = dict(boot_id='fixture-boot', routing_requested='proxy-only', routing_phase='verifying',
                          isolation_backend='microvm', routing_epoch=2, routing_policy_digest='a' * 64)
            path = root / 'routing.json'
            probe = health.Probe(dict(budget_seconds=20, runtime=temporary, routing_state=str(path),
                                      routing_mode='proxy-only', expected={'managed-policy': 'a' * 64}))
            path.write_text(json.dumps(record))
            original = probe.routing_binding()
            for changed in (dict(isolation_backend='netns'), dict(isolation_backend=None),
                            dict(routing_requested='rules'), dict(routing_policy_digest='b' * 64),
                            dict(boot_id='old'), dict(routing_phase='preparing'), dict(routing_epoch=0)):
                path.write_text(json.dumps(record | changed))
                with self.subTest(changed=changed), self.assertRaises(health.ProbeFailure):
                    probe.routing_binding()
            path.write_text(json.dumps(record | dict(routing_epoch=3)))
            self.assertNotEqual(probe.routing_binding(), original)

    def test_real_dns_proves_the_successful_tun_target_without_accepting_fake_answers(self):
        probe = health.Probe(dict(budget_seconds=20, real_dns_port=1056, dig='dig', fake_ip_net='198.18.0.0/16'))
        probe.fake_ips = {'failed.example': '198.18.0.2', 'good.example': '198.18.0.3'}
        probe.tun_name = 'good.example'
        calls = []
        def command(args, _timeout):
            calls.append(args[-2])
            return '198.18.0.2' if len(calls) == 1 else '203.0.113.42'
        probe.command = command
        probe.real_dns()
        self.assertTrue(probe.diagnostics['real_dns_ok'])
        self.assertEqual(calls, ['good.example', 'good.example'])
        probe.command = lambda *_args: '198.18.0.2'
        with self.assertRaises(health.ProbeFailure):
            probe.real_dns()
        self.assertFalse(probe.diagnostics['real_dns_ok'])

    def connection(self, **metadata):
        return dict(metadata=dict({'network': 'tcp', 'sourceIP': '127.0.0.1', 'sourcePort': '15010',
                    'host': 'probe.example', 'destinationPort': '80'}, **metadata),
                    chains=['Good', 'Group'], rule='Domain', rulePayload='probe.example')

    def test_delayed_logs_and_live_connections_prove_the_same_exact_flow(self):
        with tempfile.TemporaryDirectory() as temporary:
            log = Path(temporary) / 'logs'
            log.write_text('')
            now = [0.]
            probe = health.Probe({'budget_seconds': 18}, clock=lambda: now[0])
            probe.api = lambda *_args: {'proxies': self.graph}
            def delayed(seconds):
                now[0] += seconds
                if now[0] >= 1.2:
                    log.write_text(json.dumps({'payload':
                        '[TCP] 127.0.0.1:15010 --> probe.example:80 using Group[Good]'}))
            with patch.object(health.time, 'sleep', side_effect=delayed):
                probe.prove_route(log, 'probe.example', 15010, '127.0.0.1', [], 'mixed')
            self.assertGreaterEqual(now[0], 1.2)
            self.assertEqual(probe.route_sources, {'mixed': 'log'})
            log.write_text('')
            probe.prove_route(log, 'probe.example', 15010, '127.0.0.1', [self.connection()], 'mixed')
            self.assertEqual(probe.route_sources, {'mixed': 'connections'})

    def test_missing_mismatched_and_forbidden_connection_proofs_fail_closed(self):
        with tempfile.TemporaryDirectory() as temporary:
            log = Path(temporary) / 'logs'
            log.write_text('')
            invalid = [[], [self.connection(sourcePort='15011')], [self.connection(sourceIP='127.0.0.2')],
                       [self.connection(host='probe.example.evil')], [self.connection(network='udp')],
                       [self.connection(destinationPort='443')], [dict(self.connection(), chains=[])],
                       [dict(self.connection(), rulePayload=None)]]
            for records in invalid:
                now = [0.]
                probe = health.Probe({'budget_seconds': 18}, clock=lambda: now[0])
                probe.api = lambda *_args: {'proxies': self.graph}
                with self.subTest(records=records), patch.object(health.time, 'sleep',
                        side_effect=lambda seconds: now.__setitem__(0, now[0] + seconds)):
                    with self.assertRaises(health.ProbeFailure) as failure:
                        probe.prove_route(log, 'probe.example', 15010, '127.0.0.1', records, 'mixed')
                self.assertEqual(failure.exception.layer, 'obs')
                self.assertAlmostEqual(now[0], 2.5)
            direct = dict(self.connection(), chains=['DIRECT'])
            with self.assertRaises(health.ProbeFailure) as failure:
                probe.prove_route(log, 'probe.example', 15010, '127.0.0.1', [direct], 'mixed')
            self.assertEqual(failure.exception.layer, 'route')
            # A successful source cannot erase the other source's DIRECT evidence.
            log.write_text(json.dumps({'payload':
                '[TCP] 127.0.0.1:15010 --> probe.example:80 using Group[Good]'}))
            with self.assertRaises(health.ProbeFailure) as failure:
                probe.prove_route(log, 'probe.example', 15010, '127.0.0.1', [direct], 'mixed')
            self.assertEqual(failure.exception.layer, 'route')
            health.effective_policy('DIRECT', self.graph, 'direct')

    def test_connection_observation_happens_before_curl_returns_and_excludes_old_flows(self):
        probe = health.Probe({'budget_seconds': 18})
        observed = threading.Event()
        def api(path, *_args):
            self.assertEqual(path, '/connections')
            item = dict(self.connection(), id='fresh', start=health.datetime.now().astimezone().isoformat())
            observed.set()
            return {'connections': [item, dict(item, id='old', start='2000-01-01T00:00:00Z'),
                                    dict(item, id='other', metadata=dict(item['metadata'], host='other.example'))]}
        probe.api = api
        def command(*_args):
            self.assertTrue(observed.wait(1), 'the connection must be read while curl is running')
            return '204 15010'
        probe.command = command
        output, records = probe.request(['curl'], 2, 'probe.example', 80)
        self.assertEqual(output, '204 15010')
        self.assertEqual(len(records), 1)
        self.assertEqual(records[0]['chains'], ['Good', 'Group'])
        self.assertNotIn('start', records[0])

    def test_parallel_probes_share_one_connections_read_and_scan_each_log_byte_once(self):
        settings = dict(budget_seconds=18, curl='curl', mixed_port=7897, request_timeout_seconds=3)
        first = health.Probe(settings)
        second = health.Probe(settings, observations=(first.connections, first.route_log))
        active = first.connections
        flows = [('one.example', 80, 15010, 'Good'), ('two.example', 443, 15011, 'Other')]
        graph = {'Good': {'type': 'Shadowsocks'}, 'Other': {'type': 'Vless'}}
        entered = threading.Event()
        api_reads, log_reads = [], []

        def api(endpoint, *_args):
            if endpoint == '/proxies':
                return {'proxies': graph}
            self.assertEqual(endpoint, '/connections')
            api_reads.append(endpoint)
            with active.changed:
                self.assertTrue(active.changed.wait_for(lambda: len(active.active) == 2, 1))
                entered.set()
                self.assertTrue(active.changed.wait_for(
                    lambda: all(watch["closing"] for watch in active.active.values()), 1))
                stamp = health.datetime.now().astimezone().isoformat()
            noise = [dict(self.connection(sourcePort=str(20000 + i)), id=str(i), start=stamp)
                     for i in range(256)]
            exact = [dict(self.connection(host=host, destinationPort=str(dport), sourcePort=str(sport)),
                          chains=[leaf], id=host, start=stamp) for host, dport, sport, leaf in flows]
            return {'connections': noise + exact}

        with tempfile.TemporaryDirectory() as directory:
            log = Path(directory) / 'logs'
            log.write_bytes(b''.join(
                json.dumps({'payload': '[TCP] 127.0.0.1:15010 --> one.example:80 using DIRECT'}).encode() + b'\n'
                for _ in range(512)))
            open_file = Path.open

            class CountedReader:
                def __init__(self, stream):
                    self.stream = stream

                def __enter__(self):
                    return self

                def __exit__(self, *_args):
                    self.stream.close()

                def __getattr__(self, field):
                    return getattr(self.stream, field)

                def read(self, count):
                    data = self.stream.read(count)
                    log_reads.append(len(data))
                    return data

            def opened(path, mode='r', **kwargs):
                stream = open_file(path, mode, **kwargs)
                return CountedReader(stream) if mode == 'rb' and path == log else stream

            new_records = {}
            for host, dport, sport, leaf in flows:
                new_records[sport] = json.dumps({'payload': f'[TCP] 127.0.0.1:{sport} --> {host}:{dport} using {leaf}'}).encode() + b'\n'

            def run(probe, flow):
                host, dport, sport, leaf = flow
                probe.api = api
                def command(*_args):
                    self.assertTrue(entered.wait(1))
                    with log.open('ab') as stream:
                        stream.write(new_records[sport])
                    return f'204 {sport}'
                probe.command = command
                probe.target(f'http://{host}:{dport}/', log)
                return probe.exit_identities['mixed'], leaf

            with patch.object(Path, 'open', opened), ThreadPoolExecutor(max_workers=2) as workers:
                futures = [workers.submit(run, probe, flow) for probe, flow in zip((first, second), flows)]
                for job in futures:
                    identity, leaf = job.result(timeout=3)
                    self.assertEqual(identity, health.hashlib.sha256(leaf.encode()).hexdigest())
            self.assertEqual(first.route_sources, {'mixed': 'log'})
            self.assertEqual(second.route_sources, {'mixed': 'log'})
        self.assertEqual(api_reads, ['/connections'])
        self.assertEqual(log_reads, [health.ROUTE_LOG_CHECKPOINT] * 2 + [sum(map(len, new_records.values()))])

    def test_incremental_log_handles_partial_lines_rotation_and_copy_truncate(self):
        with tempfile.TemporaryDirectory() as directory:
            log = Path(directory) / 'logs'
            log.touch()
            state = health.RouteLog()
            key = ('probe.example', '443', '::1', '15010')
            first = state.mark(log, key[0], 443)
            line = lambda leaf: json.dumps({
                'payload': f'[TCP] [::1]:15010 --> probe.example:443 using {leaf}'}).encode() + b'\n'
            original = line('Good')
            log.write_bytes(original[:20])
            self.assertEqual(state.evidence(log, key, first), ([], True))
            with log.open('ab') as stream:
                stream.write(original[20:])
            self.assertEqual(state.evidence(log, key, first), (['Good'], True))
            changed = line('Next')
            self.assertEqual(len(original), len(changed))
            previous_mtime = log.stat().st_mtime_ns
            log.write_bytes(changed)
            os.utime(log, ns=(previous_mtime + 1_000_000, previous_mtime + 1_000_000))
            self.assertEqual(state.evidence(log, key, first), ([], True))
            second = state.mark(log, key[0], 443)
            with log.open('ab') as stream:
                stream.write(original)
            self.assertEqual(state.evidence(log, key, second), (['Good'], True))
            log.rename(log.with_suffix('.old'))
            log.write_bytes(original)
            self.assertEqual(state.evidence(log, key, second), ([], True))
            third = state.mark(log, key[0], 443)
            with log.open('ab') as stream:
                stream.write(changed.replace(b':443', b':444'))
            self.assertEqual(state.evidence(log, key, third), ([], True))
            with log.open('ab') as stream:
                stream.write(changed)
            self.assertEqual(state.evidence(log, key, third), (['Next'], True))
            independent = log.with_name('independent')
            independent.write_bytes(original)
            self.assertEqual(state.evidence(independent, key, third), ([], True))

    def test_exact_route_conflicts_refuse_different_eligible_leaves(self):
        with tempfile.TemporaryDirectory() as directory:
            log = Path(directory) / 'logs'
            log.write_text(json.dumps({'payload':
                '[TCP] 127.0.0.1:15010 --> probe.example:80 using Group[Good]'}))
            graph = dict(self.graph, Group={'type': 'LoadBalance', 'all': ['Good', 'Other']},
                         Other={'type': 'Shadowsocks'})
            probe = health.Probe({'budget_seconds': 10})
            probe.api = lambda *_args: {'proxies': graph}
            records = [dict(self.connection(), chains=['Other', 'Group'])]
            with self.assertRaisesRegex(health.ProbeFailure, 'observations disagree') as failure:
                probe.prove_route(log, 'probe.example', 15010, '127.0.0.1', records, 'mixed')
            self.assertEqual(failure.exception.layer, 'route')
            self.assertEqual(probe.exit_identities, {})

    def test_first_ready_dns_candidate_retries_and_a_failed_route_uses_the_next_candidate(self):
        probe = health.Probe(dict(budget_seconds=18, require_tun=True, dig='dig', dns_port=1053,
                    fake_ip_net='198.18.0.0/16', tun_probe_name='global.example',
                    tun_probe_names=['global.example', 'domestic.example']))
        attempts = []
        first_route = threading.Event()
        def command(argv, maximum):
            name = argv[-2]
            attempts.append((name, maximum))
            if name == 'domestic.example':
                self.assertTrue(first_route.wait(1))
            if name == 'global.example' and attempts.count((name, maximum)) == 1:
                return ''
            return '198.18.0.2' if name == 'global.example' else '198.18.0.3'
        probe.command = command
        order = []
        def tun_target(name, _log):
            order.append(name)
            self.assertIn(name, probe.fake_ips)
            if name == 'global.example':
                self.assertFalse(probe.diagnostics['dns_ok'], 'warmup alone must not claim TUN DNS')
                first_route.set()
                raise health.ProbeFailure('obs', 'fake-IP TCP probe failed')
            probe.diagnostics['dns_ok'] = True
        probe.tun_target = tun_target
        probe.tun_test()
        self.assertEqual(order, ['global.example', 'domestic.example'])
        self.assertTrue(probe.diagnostics['tun_ok'])
        self.assertEqual(attempts.count(('global.example', 3)), 2)
        self.assertEqual(attempts.count(('domestic.example', 3)), 1)

    def test_dns_retry_is_capped_by_the_shared_deadline(self):
        now = [0.]
        probe = health.Probe(dict(budget_seconds=4, dig='dig', dns_port=1053,
                    fake_ip_net='198.18.0.0/16'), clock=lambda: now[0])
        def timeout(argv, **kwargs):
            now[0] += kwargs['timeout']
            raise subprocess.TimeoutExpired(argv, kwargs['timeout'])
        with patch.object(health.subprocess, 'run', side_effect=timeout) as run:
            with self.assertRaises(health.ProbeFailure) as failure:
                probe.fake_ip('probe.example')
        self.assertEqual(failure.exception.layer, 'dns')
        self.assertEqual([call.kwargs['timeout'] for call in run.call_args_list], [3, 1])
        self.assertEqual(now[0], 4)

    def test_full_probe_requires_mixed_route_dns_tun_and_final_configuration(self):
        for outage in (None, 'one-dns', 'mixed', 'dns', 'tun-dns', 'tun', 'route', 'config'):
            with self.subTest(outage=outage), tempfile.TemporaryDirectory() as temporary:
                probe = health.Probe(dict(budget_seconds=18, runtime=temporary, listener_check='check',
                    expected={}, require_tun=True, curl='curl', socket='controller', urls=['http://probe.example/'],
                    request_timeout_seconds=5, mixed_port=7897, dig='dig', dns_port=1053,
                    fake_ip_net='198.18.0.0/16', tun_probe_name='tun.example'))
                if outage == 'one-dns':
                    probe.settings['tun_probe_names'] = ['cold.example', 'tun.example']
                reads = []
                lookups = []
                def api(path, *_args):
                    reads.append(path)
                    if path == '/proxies':
                        return {'proxies': self.graph}
                    return {'mode': 'global' if outage == 'config' and reads.count('/configs') > 1 else 'rule'}
                probe.api = api
                def command(argv, _maximum):
                    lookups.append(argv[-2])
                    if outage == 'dns' or (outage == 'tun-dns' and '@198.18.0.2' in argv) \
                            or (outage == 'one-dns' and argv[-2] == 'cold.example'):
                        return ''
                    return '198.18.0.2'
                probe.command = command
                def request(argv, _maximum, host, port, *, source=None):
                    if (host == 'probe.example' and outage == 'mixed') or (host == 'tun.example' and outage == 'tun'):
                        return '000 15010', []
                    log = next(Path(temporary).glob('health-*/logs'))
                    policy = 'DIRECT' if outage == 'route' else 'Group[Good]'
                    address = source or '127.0.0.1'
                    with log.open('a') as stream:
                        stream.write(json.dumps({'payload': f'[TCP] {address}:15010 --> {host}:{port} using {policy}'}) + '\n')
                    return '204 15010' + (' 127.0.0.1' if host == 'tun.example' else ''), []
                probe.request = request
                output = io.StringIO()
                settings = Path(temporary) / 'settings'
                settings.write_text(json.dumps(probe.settings))
                with patch.object(health, 'Probe', return_value=probe), \
                     patch.object(health.subprocess, 'run', return_value=subprocess.CompletedProcess([], 0)), \
                     patch.object(health.subprocess, 'Popen'), patch.object(health.time, 'sleep'), \
                     patch.object(health.os, 'geteuid', return_value=1000), patch.object(health.signal, 'signal'), \
                     patch.object(health.sys, 'argv', ['health', str(settings)]), contextlib.redirect_stdout(output):
                    self.assertEqual(health.main(), int(outage not in (None, 'one-dns')))
                result = json.loads(output.getvalue())
                self.assertEqual(result['ok'], outage in (None, 'one-dns'))
                if outage in (None, 'one-dns'):
                    self.assertTrue(all(result[key] is True for key in probe.diagnostics))
                if outage == 'one-dns':
                    self.assertEqual(lookups.count('cold.example'), 2)
                if outage in ('dns', 'tun-dns'):
                    self.assertEqual(result['reason'], 'dns')
                    self.assertTrue(result['data_plane_ok'])
                    self.assertTrue(result['route_ok'])
                    self.assertFalse(result['dns_ok'])
                if outage == 'mixed':
                    self.assertFalse(result['data_plane_ok'])
                    self.assertIsNone(result['dns_ok'])
                    self.assertEqual(result['reason'], 'node')
                    self.assertEqual(result['failure_stage'], 'leaf-unavailable')
                if outage == 'route':
                    self.assertEqual(result['reason'], 'route')
                    self.assertFalse(result['route_ok'])
                if outage == 'config':
                    self.assertFalse(result['config_ok'])

    def test_failure_step_survives_recovery_without_persisting_private_details(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            settings = root / 'settings.json'
            digest = root / 'digest'
            digest.write_text('a' * 64)
            (root / 'boot-id').write_text('fixture-boot')
            settings.write_text(json.dumps(dict(runtime=str(root), digest_file=str(digest), budget_seconds=12)))
            for detail, expected in (('mixed HTTP request failed', 'mixed-request'),
                    ('no exact-source-port route log for this target', 'mixed-route-log'),
                    ('fake-IP TCP probe failed for private-address: private-token', 'tun-request'),
                    ('https://private.invalid/token', 'unknown')):
                with patch.object(health.sys, 'argv', ['health', str(settings)]), \
                        patch.object(health.signal, 'signal'), patch.object(health.os, 'geteuid', return_value=0), \
                        patch.object(health.Probe, 'run', side_effect=health.ProbeFailure('obs', detail)), \
                        contextlib.redirect_stdout(io.StringIO()):
                    self.assertEqual(health.main(), 1)
                path = root / 'health-failure.json'
                before = path.read_bytes()
                record = json.loads(before)
                self.assertEqual(record['failure_stage'], expected)
                self.assertNotIn('private', before.decode())
                with patch.object(health.sys, 'argv', ['health', str(settings)]), \
                        patch.object(health.signal, 'signal'), patch.object(health.os, 'geteuid', return_value=0), \
                        patch.object(health.Probe, 'run', return_value='fixture'), \
                        contextlib.redirect_stdout(io.StringIO()):
                    self.assertEqual(health.main(), 0)
                self.assertEqual(path.read_bytes(), before)
            observations = json.loads((root / 'health-observations.json').read_text())
            self.assertEqual(len(observations), 8)
            self.assertEqual([item['ok'] for item in observations], [False, True] * 4)
            self.assertNotIn('private', json.dumps(observations))
            with patch.object(health.sys, 'argv', ['health', str(settings)]), \
                    patch.object(health.signal, 'signal'), patch.object(health.os, 'geteuid', return_value=0), \
                    patch.object(health.Probe, 'run', return_value='fixture'), \
                    contextlib.redirect_stdout(io.StringIO()):
                for _ in range(20):
                    health.main()
                self.assertEqual(len(json.loads((root / 'health-observations.json').read_text())), 20)
                (root / 'boot-id').write_text('another-boot')
                health.main()
            self.assertEqual(len(json.loads((root / 'health-observations.json').read_text())), 1)

    def test_health_json_never_claims_udp_data_plane_proof(self):
        with tempfile.TemporaryDirectory() as temporary:
            settings = Path(temporary) / 'settings.json'
            for fast, tun_enabled in ((False, True), (False, False), (True, True)):
                settings.write_text(json.dumps({'require_tun': tun_enabled, 'budget_seconds': 12}))
                for failure in (None, health.ProbeFailure('obs', 'fixture outage')):
                    with self.subTest(fast=fast, tun=tun_enabled, failure=bool(failure)):
                        output = io.StringIO()
                        with patch.object(health.sys, 'argv', ['health', str(settings)] + (['--fast'] if fast else [])), \
                             patch.object(health.signal, 'signal'), \
                             patch.object(health.Probe, 'run', return_value='fixture', side_effect=failure), \
                             contextlib.redirect_stdout(output):
                            code = health.main()
                        result = json.loads(output.getvalue())
                        self.assertEqual(code, 1 if failure else 0)
                        self.assertEqual(result['ok'], not bool(failure))
                        self.assertEqual(result['scope']['listener_transports'], ['tcp', 'udp'])
                        self.assertEqual(result['scope']['udp_data_plane'], 'not-probed')
                        self.assertEqual(result['scope']['requests'], [] if fast else
                                         ['mixed-tcp'] + (['fake-ip-tcp'] if tun_enabled else []))

    def test_tun_routing_fields_are_part_of_the_health_contract(self):
        fields = {"iproute2-rule-index": 9000, "auto-redirect-input-mark": 8227,
                  "auto-redirect-output-mark": 8228,
                  "auto-redirect-iproute2-fallback-rule-index": 32768, "file-descriptor": 0}
        config = {"mode": "rule", "tun": dict(fields)}
        settings = {"expected": {"tun": fields}}
        health.check_config(config, settings)
        for key in fields:
            for value in (None, 123):
                candidate = copy.deepcopy(config)
                if value is None: del candidate["tun"][key]
                else: candidate["tun"][key] = value
                with self.subTest(key=key, value=value), self.assertRaises(health.ProbeFailure):
                    health.check_config(candidate, settings)

    def test_recorded_direct_is_never_replaced_by_a_later_selection(self):
        graph = {"Choice": {"type": "Selector", "now": "Good", "all": ["Good", "DIRECT"]},
                 "Good": {"type": "Shadowsocks"}, "DIRECT": {"type": "Direct"}}
        with self.assertRaises(health.ProbeFailure) as error:
            health.effective_policy("Choice[DIRECT]", graph)
        self.assertEqual(error.exception.layer, "route")
        graph["Old"] = {"type": "Shadowsocks"}
        with self.assertRaises(health.ProbeFailure) as error:
            health.effective_policy("Choice[Old]", graph)
        self.assertEqual(error.exception.layer, "obs")

    def test_connection_leaf_supports_dynamic_and_nested_groups(self):
        for kind in ("Selector", "URLTest", "Fallback", "LoadBalance"):
            inner = {"type": kind, "all": ["node[fast]/x", "DIRECT"]}
            if kind != "LoadBalance": inner["now"] = "node[fast]/x"
            graph = {"GLOBAL[outer]": {"type": "Selector", "now": "inner"}, "inner": inner,
                     "node[fast]/x": {"type": "Shadowsocks"}, "DIRECT": {"type": "Direct"}}
            with self.subTest(kind=kind):
                self.assertEqual(health.effective_policy("GLOBAL[outer][node[fast]/x]", graph),
                                 ("GLOBAL[outer]", "node[fast]/x"))
                with self.assertRaises(health.ProbeFailure) as error:
                    health.effective_policy("GLOBAL[outer][DIRECT]", graph)
                self.assertEqual(error.exception.layer, "route")

    def test_ambiguous_names_and_unrecorded_group_leaf_are_refused(self):
        graph = {"a": {"type": "Selector", "now": "b[c]"},
                 "b[c]": {"type": "Shadowsocks"},
                 "a[b[c]]": {"type": "Shadowsocks"}}
        with self.assertRaises(health.ProbeFailure): health.effective_policy("a[b[c]]", graph)
        with self.assertRaises(health.ProbeFailure): health.effective_policy("a", graph)

    def test_target_proves_the_recorded_leaf_without_mutating_node_health(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "logs"
            path.touch()
            graph = {"Group": {"type": "Selector", "now": "Good"},
                     "Good": {"type": "Shadowsocks"}, "Other": {"type": "Shadowsocks"}}
            probe = health.Probe({"budget_seconds": 12, "curl": "curl", "mixed_port": 7897,
                                  "request_timeout_seconds": 5})
            leaf = "Good"
            def command(*_args):
                with path.open("a") as stream:
                    stream.write(json.dumps({"payload": f"[TCP] 127.0.0.1:15010 --> probe.example:80 using Group[{leaf}]"}) + "\n")
                return "204 15010"
            probe.command = command
            calls = []
            def api(endpoint, *_args):
                if endpoint == '/connections':
                    return {'connections': []}
                calls.append(endpoint)
                self.assertEqual(endpoint, "/proxies", "health must not call the mutating delay API")
                return {"proxies": graph}
            probe.api = api
            probe.target("http://probe.example/", path)
            self.assertEqual(calls, ["/proxies"])
            graph["Group"]["now"] = "Other"
            calls.clear()
            with self.assertRaises(health.ProbeFailure) as error:
                probe.target("http://probe.example/", path)
            self.assertEqual(error.exception.layer, "obs")
            self.assertEqual(calls, ["/proxies"])
            leaf = "DIRECT"
            graph["DIRECT"] = {"type": "Direct"}
            calls.clear()
            with self.assertRaises(health.ProbeFailure) as error:
                probe.target("http://probe.example/", path)
            self.assertEqual(error.exception.layer, "route")
            self.assertEqual(calls, ["/proxies"])

    def test_http_health_timeout_accepts_slow_success_and_respects_total_budget(self):
        with tempfile.TemporaryDirectory() as directory:
            log = Path(directory) / "logs"
            log.touch()
            clock = [100.0]
            probe = health.Probe({"budget_seconds": 12, "curl": "curl", "mixed_port": 7897,
                                  "request_timeout_seconds": 5}, clock=lambda: clock[0])
            graph = {"Group": {"type": "Selector", "now": "Good"}, "Good": {"type": "Vless"}}
            probe.api = lambda *_args: {"proxies": graph}

            def success(*_args, **_kwargs):
                with log.open("a") as stream:
                    stream.write(json.dumps({"payload": "[TCP] 127.0.0.1:15010 --> probe.example:443 using Group[Good]"}) + "\n")
                return subprocess.CompletedProcess([], 0, "204 15010", "")

            def slow_success(argv, **kwargs):
                self.assertEqual(float(argv[argv.index("--max-time") + 1]), 5)
                self.assertAlmostEqual(kwargs["timeout"], 5.2)
                clock[0] += 3.6
                return success()

            with patch.object(health.subprocess, "run", side_effect=slow_success):
                probe.target("https://probe.example/", log)
            self.assertAlmostEqual(clock[0], 103.6)

            clock[0] = 110
            with patch.object(health.subprocess, "run", side_effect=success) as run:
                probe.target("https://probe.example/", log)
            argv = run.call_args.args[0]
            self.assertEqual(float(argv[argv.index("--max-time") + 1]), 2)
            self.assertEqual(run.call_args.kwargs["timeout"], 2)
            clock[0] = 112
            with patch.object(health.subprocess, "run") as run:
                with self.assertRaises(health.ProbeFailure):
                    probe.target("https://probe.example/", log)
                run.assert_not_called()

    def test_confirmed_listener_failure_precedes_controller_or_dns_requests(self):
        probe = health.Probe({'budget_seconds': 12, 'listener_check': 'check-listeners'})
        probe.api = lambda *args: self.fail('queried controller after confirmed listener failure')
        with patch.object(health.subprocess, 'run', return_value=subprocess.CompletedProcess([], 1)) as run:
            with self.assertRaises(health.ProbeFailure) as failure:
                probe.run(fast=True)
        self.assertEqual(run.call_args.args[0], ['check-listeners', 'core'])
        self.assertEqual(failure.exception.layer, 'config')

    def test_fixed_exit_checks_application_real_dns_directly(self):
        probe = health.Probe({'budget_seconds': 12, 'listener_check': 'check-listeners',
                              'real_dns_port': 10053, 'expected': {}})
        with patch.object(probe, 'api', return_value={'mode': 'global'}), \
                patch.object(health.subprocess, 'run', return_value=subprocess.CompletedProcess([], 0)) as run:
            probe.run(fast=True)
        self.assertEqual(run.call_args.args[0], ['check-listeners', 'core', 'real-dns'])

    def test_missing_listener_observation_preserves_confirmed_config_failure(self):
        for mode, layer in (('rule', 'observer-unavailable'), ('direct', 'direct-mode')):
            probe = health.Probe({'budget_seconds': 12, 'listener_check': 'check-listeners', 'expected': {}})
            with self.subTest(mode=mode), patch.object(probe, 'api', return_value={'mode': mode}) as api, \
                    patch.object(health.subprocess, 'run', return_value=subprocess.CompletedProcess([], 2)):
                with self.assertRaises(health.ProbeFailure) as failure:
                    probe.run(fast=True)
                api.assert_called_once_with('/configs')
                self.assertEqual(failure.exception.layer, layer)

    def test_initial_notice_requires_success_and_does_not_replace_final_checks(self):
        settings = {'budget_seconds': 12, 'listener_check': 'check', 'expected': {},
                    'curl': 'curl', 'socket': 'fixture'}
        with tempfile.TemporaryDirectory() as directory, patch.object(health.os, 'write') as notify, \
                patch.object(health.subprocess, 'run') as run, patch.object(health.subprocess, 'Popen'), \
                patch.object(health.time, 'sleep'):
            settings['runtime'] = directory
            for status, mode, layer in ((1, 'rule', 'config'), (2, 'rule', 'observer-unavailable'),
                                        (0, 'direct', 'direct-mode')):
                probe = health.Probe(settings)
                run.return_value = subprocess.CompletedProcess([], status)
                with patch.object(probe, 'api', return_value={'mode': mode}), \
                        self.assertRaises(health.ProbeFailure) as error:
                    probe.run(initial_fd=3)
                self.assertEqual(error.exception.layer, layer)
                notify.assert_not_called()

            probe = health.Probe(settings)
            with patch.object(probe, 'api', return_value={'mode': 'rule'}):
                probe.run(fast=True, initial_fd=3)
            notify.assert_not_called()
            probe.data_paths = lambda _: notify.assert_called_once_with(3, b'checked\n')
            with patch.object(probe, 'api', side_effect=[{'mode': 'rule'}, {'mode': 'direct'}]), \
                    self.assertRaises(health.ProbeFailure) as error:
                probe.run(initial_fd=3)
            self.assertEqual(error.exception.layer, 'direct-mode')
            notify.reset_mock()
            notify.side_effect = BrokenPipeError
            with patch.object(probe, 'api', return_value={'mode': 'rule'}):
                probe.run(initial_fd=3)

    def test_managed_policy_and_route_scope_drift(self):
        settings = {"expected": {"managed-policy": "verified", "tun": {"include-uid": [], "route-address": []}}}
        config = {"mode": "rule", "managed-policy": "verified", "tun": {}}
        health.check_config(config, settings)
        for value in [dict(config, **{"managed-policy": ""}),
                      dict(config, tun={"include-uid": [1000]}),
                      dict(config, tun={"route-address": ["198.18.0.0/30"]})]:
            with self.assertRaises(health.ProbeFailure): health.check_config(value, settings)

    def test_tun_dns_mode_drift_is_a_config_failure(self):
        config = {"mode": "rule", "tun": {"enable": True, "dns-mode": "hijack"}}
        settings = {"expected": {"tun": {"enable": True, "dns-mode": "hijack"}}}
        health.check_config(config, settings)
        for mode in (None, "", "native", "disabled"):
            with self.subTest(mode=mode):
                candidate = copy.deepcopy(config)
                if mode is None:
                    del candidate["tun"]["dns-mode"]
                else:
                    candidate["tun"]["dns-mode"] = mode
                with self.assertRaises(health.ProbeFailure) as error:
                    health.check_config(candidate, settings)
                self.assertEqual(error.exception.layer, "config")

    def test_tun_dns_alone_is_not_a_success(self):
        probe = health.Probe({"budget_seconds": 12, "require_tun": True, "dig": "dig", "curl": "curl",
                              "tun_probe_name": "probe.test", "dns_port": 1053, "fake_ip_net": "198.18.0.0/16"})
        commands = []
        def command(argv, _maximum):
            commands.append(argv)
            return "198.18.1.2\n" if argv[0] == "dig" else "000 15110"
        probe.command = command
        with self.assertRaises(health.ProbeFailure) as caught:
            probe.tun_test()
        self.assertTrue(any("--resolve" in argv for argv in commands))
        self.assertEqual(health.failure_stage(caught.exception.detail), 'tun-request-response')
        self.assertNotIn('198.18.', caught.exception.detail)

    def test_slow_second_transparent_target_still_requires_the_route_and_full_deadline(self):
        for chain, delay, budget, proof, expected in (
                (True, 3.2, 18, True, True), (False, 3.2, 18, True, False),
                (True, 3.2, 8, True, False), (True, 3.2, 18, False, False),
                (True, 30, 18, True, False)):
            with self.subTest(chain=chain, delay=delay, budget=budget, proof=proof):
                now, limits = [0.], []
                names = ['one.test', 'two.test']
                probe = health.Probe(dict(budget_seconds=budget, request_timeout_seconds=5, require_tun=True,
                    dig='dig', curl='curl', tun_probe_name=names[0], tun_probe_names=names), clock=lambda: now[0])
                probe.routing = dict(chain={'entry': 'active'} if chain else None)
                probe.fake_ips = dict(zip(names, ['198.18.0.2', '198.18.0.3']))
                probe.command = lambda argv, maximum: argv[4][1:]
                def request(argv, maximum, name, port):
                    limit = float(argv[argv.index('--max-time') + 1])
                    limits.append(limit)
                    now[0] += min(limit, delay)
                    if delay > limit:
                        probe.last_error = 'timeout'
                        return '', []
                    return '204 12345 127.0.0.1', []
                probe.request = request
                with patch.object(probe, 'prove_route') as verify:
                    if not proof:
                        verify.side_effect = health.ProbeFailure('route', 'missing route')
                    if expected:
                        probe.tun_test()
                    else:
                        with self.assertRaises(health.ProbeFailure):
                            probe.tun_test()
                    self.assertEqual(verify.call_count, int(delay <= limits[-1]))
                self.assertEqual(probe.diagnostics['tun_ok'], expected)
                self.assertEqual(limits, [2.5, 5 if chain and budget == 18 else 2.5])
                self.assertLess(now[0], budget)
                self.assertEqual(probe.tun_attempts[0]['result'], 'timeout')
                self.assertEqual(probe.tun_attempts[0]['ms'], 2500)
                self.assertNotIn('.test', str(probe.tun_attempts))

    def test_transparent_https_uses_the_registered_path_and_a_separate_fake_ip_flow(self):
        url = 'https://probe.test/generate_204'
        probe = health.Probe(dict(budget_seconds=12, dig='dig', curl='curl',
                                  urls=['https://probe.test:17443/other', url]))
        probe.fake_ips['probe.test'] = '198.18.1.2'
        probe.command = lambda argv, maximum: '198.18.1.2'
        with patch.object(probe, 'request', return_value=('204 43120 127.0.0.1', [])) as request, \
                patch.object(probe, 'prove_route') as verify:
            probe.tun_target('probe.test', None)
            args = request.call_args.args[0]
            self.assertIn('probe.test:443:198.18.1.2', args)
            self.assertEqual(args[-1], url)
            self.assertNotIn('--head', args)
            self.assertNotIn('-x', args)
            self.assertEqual(verify.call_args.kwargs['destination_port'], 443)
            self.assertEqual(verify.call_args.args[5:7], ('TUN', 'proxy'))
            request.return_value = ('302 43121 127.0.0.1', [])
            with self.assertRaises(health.ProbeFailure):
                probe.tun_target('probe.test', None)
            self.assertEqual(probe.tun_attempts[-1]['status'], 302)
            verify.assert_called_once()

    def test_transparent_probe_reports_only_failure_categories(self):
        probe = health.Probe(dict(budget_seconds=12, dig='dig', curl='curl'))
        probe.fake_ips['probe.test'] = '198.18.1.2'
        for code, cause in ((28, 'timeout'), (7, 'transport')):
            answers = [subprocess.CompletedProcess([], 0, '198.18.1.2'),
                       subprocess.CompletedProcess([], code, 'private', 'private')]
            with patch.object(subprocess, 'run', side_effect=answers), \
                    self.assertRaises(health.ProbeFailure) as caught:
                probe.tun_target('probe.test', None)
            self.assertEqual(health.failure_stage(caught.exception.detail), 'tun-request-' + cause)
            self.assertNotIn('private', caught.exception.detail)

    def test_controller_reads_have_a_total_deadline(self):
        with tempfile.TemporaryDirectory() as temporary:
            path = str(Path(temporary) / "controller.sock")
            server = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            server.bind(path); server.listen()
            def slow():
                connection, _ = server.accept()
                try:
                    connection.recv(4096)
                    connection.sendall(b'HTTP/1.1 200 OK\r\nContent-Length: 10000\r\n\r\n{')
                    time.sleep(0.3)
                finally:
                    connection.close(); server.close()
            worker = threading.Thread(target=slow); worker.start()
            probe = health.Probe({"budget_seconds": 0.08, "socket": path})
            started = time.monotonic()
            with self.assertRaises(health.ProbeFailure): probe.api("/configs")
            self.assertLess(time.monotonic() - started, 0.25)
            worker.join()

    def test_initial_controller_retry_is_bounded_and_distinct_from_invalid_data(self):
        now = [0.0]
        with tempfile.TemporaryDirectory() as directory:
            probe = health.Probe({"budget_seconds": 10, "socket": str(Path(directory) / "missing")},
                                 clock=lambda: now[0])
            def sleep(interval):
                now[0] += interval
            with patch.object(health.time, 'sleep', side_effect=sleep):
                with self.assertRaises(health.ProbeFailure) as failure:
                    probe.initial_config(fast=False)
            self.assertEqual(failure.exception.layer, 'controller-unavailable')
            self.assertEqual(now[0], 2.0)
        with patch.object(probe, 'api', side_effect=[
                health.ProbeFailure('controller-unavailable', 'controller socket unavailable'), {'mode': 'rule'}]) as api:
            with patch.object(health.time, 'sleep'):
                self.assertEqual(probe.initial_config(fast=False), {'mode': 'rule'})
            self.assertEqual(api.call_count, 2)
        with patch.object(probe, 'api', side_effect=health.ProbeFailure('obs', 'invalid reply')) as api:
            with self.assertRaises(health.ProbeFailure):
                probe.initial_config(fast=False)
            api.assert_called_once_with('/configs')

    def test_exact_log_source_and_host(self):
        line = lambda port, host: json.dumps({"payload": f"[TCP] 127.0.0.1:{port} --> {host}:80 match Rule using group[node]"})
        content = "\n".join([line(15011, "www.gstatic.com"), line(15010, "www.gstatic.com.evil")])
        self.assertIsNone(health.route_line(content, "www.gstatic.com", 15010))
        self.assertEqual(health.route_line(content + "\n" + line(15010, "www.gstatic.com"),
                                           "www.gstatic.com", 15010), "group[node]")

    def test_nested_and_unusual_policy_names(self):
        graph = {"DIRECT-relay[fast]": {"type": "Selector", "now": "nested/name"},
                 "nested/name": {"type": "Selector", "now": "node"}, "node": {"type": "Shadowsocks"}}
        self.assertEqual(health.effective_policy("DIRECT-relay[fast][node]", graph),
                         ("DIRECT-relay[fast]", "node"))
        graph["nested/name"]["now"] = "DIRECT"
        graph["DIRECT"] = {"type": "Direct"}
        with self.assertRaises(health.ProbeFailure) as error:
            health.effective_policy("DIRECT-relay[fast][DIRECT]", graph)
        self.assertEqual(error.exception.layer, "route")

    def test_cyclic_and_unselected_groups_fail_closed(self):
        for graph in ({"a": {"now": "a"}}, {"a": {"all": ["node"]}}):
            with self.assertRaises(health.ProbeFailure):
                health.effective_policy("a[node]", graph)

    def test_configuration_drift_and_fingerprint(self):
        config = {"mode": "rule", "routing-mark": 6666, "mixed-port": 7897,
                  "tun": {"enable": True, "stack": "Mixed"}}
        settings = {"expected": {"routing-mark": 6666, "mixed-port": 7897,
                                 "tun": {"enable": True, "stack": "mixed"}}}
        first = health.check_config(config, settings)
        config["mode"] = "global"
        self.assertNotEqual(first, health.check_config(config, settings))
        config["routing-mark"] = 0
        with self.assertRaises(health.ProbeFailure) as error:
            health.check_config(config, settings)
        self.assertEqual(error.exception.layer, "config")

    def test_deadline_shared_by_all_commands(self):
        clock = [100.0]
        probe = health.Probe({"budget_seconds": 12}, clock=lambda: clock[0])
        self.assertEqual(probe.remaining(30), 12)
        clock[0] = 111
        self.assertEqual(probe.remaining(30), 1)
        clock[0] = 112
        with self.assertRaises(health.ProbeFailure):
            probe.remaining(1)

    def test_complete_fallback_and_direct_refusal(self):
        class Reader:
            def terminate(self): pass
            def wait(self, timeout=None): return 0

        with tempfile.TemporaryDirectory() as directory:
            settings = {"budget_seconds": 12, "runtime": directory, "curl": "unused", "listener_check": "true",
                        "socket": "unused", "urls": ["http://first", "http://second"], "expected": {}}
            probe = health.Probe(settings)
            probe.api = lambda path: {"mode": "rule"}
            probe.tun_test = lambda *_args: None
            seen = []

            def target(url, _path):
                seen.append(url)
                if url.endswith("first"):
                    raise health.ProbeFailure("obs", "target outage")

            probe.target = target
            with patch.object(health.subprocess, "Popen", return_value=Reader()), patch.object(health.time, "sleep"), \
                    patch.object(health.subprocess, 'run', return_value=subprocess.CompletedProcess([], 0)):
                probe.run()
            self.assertEqual(seen, settings["urls"])
            seen.clear()

            def direct(url, _path):
                seen.append(url)
                raise health.ProbeFailure("route", "DIRECT")

            probe.target = direct
            with patch.object(health.subprocess, "Popen", return_value=Reader()), patch.object(health.time, "sleep"), \
                    patch.object(health.subprocess, 'run', return_value=subprocess.CompletedProcess([], 0)):
                with self.assertRaises(health.ProbeFailure):
                    probe.run()
            self.assertEqual(seen, ["http://first"])


class DnsBudgetTests(unittest.TestCase):
    def test_expired_window_is_charged_once_including_restart(self):
        state = dns_budget.initial(100)
        state.update(until=120)
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'session'
            path.write_text(json.dumps(state))
            state = dns_budget.load(path, 130)
        dns_budget.change(state, 'view', 130)
        self.assertEqual(state['balance'], 1780)
        dns_budget.change(state, 'view', 150)
        self.assertEqual(state['balance'], 1780)

    def test_small_balance_cannot_renew_after_unobserved_expiry(self):
        for balance in (1, 7, 10):
            state = dns_budget.initial(100)
            state['balance'] = balance
            self.assertEqual(dns_budget.change(state, 'grant', 100), 100 + balance)
            self.assertEqual(dns_budget.change(state, 'grant', 100 + balance), 100 + balance)
            self.assertEqual(state['balance'], 0)
            self.assertEqual(dns_budget.change(state, 'grant', 140), 140)
            self.assertEqual(state['balance'], 0)

    def test_ambiguous_apply_keeps_lease_and_revocation_settles_before_truncating(self):
        state = dns_budget.initial(100)
        dns_budget.change(state, 'grant', 100)
        dns_budget.change(state, 'interrupt', 110)
        self.assertEqual(state['until'], 220)
        dns_budget.change(state, 'observe', 130)
        dns_budget.change(state, 'view', 300)
        self.assertEqual(state['balance'], 1770)

    def test_credit_requires_adjacent_healthy_rounds_same_process_policy_and_awake_time(self):
        for epoch, now, awake, expected in [('one', 120, 120, 120),
                                           ('restart', 120, 120, 100),
                                           ('one', 220, 220, 100),
                                           ('one', 120, 101, 100)]:
            with self.subTest(epoch=epoch, now=now, awake=awake):
                state = dns_budget.initial(100)
                state['balance'] = 100
                dns_budget.change(state, 'observe', 100, secure=True, epoch='one', awake=100)
                dns_budget.change(state, 'observe', now, secure=True, epoch=epoch, awake=awake)
                self.assertEqual(state['balance'], expected)
        dns_budget.change(state, 'interrupt', now)
        dns_budget.change(state, 'observe', now + 10, secure=True, epoch=epoch, awake=awake + 10)
        self.assertEqual(state['balance'], expected)

    def test_boot_ceiling_override_and_invalid_journal(self):
        state = dns_budget.initial(100)
        self.assertEqual(dns_budget.change(state, 'grant', 100, boot_until=103), 103)
        self.assertEqual(dns_budget.change(state, 'grant', 110, boot_until=103), 110)
        self.assertEqual(state['balance'], 1797)
        self.assertEqual(dns_budget.change(state, 'grant', 110, override=True, boot_until=103), 230)
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'session'
            path.write_text('600 0\n')
            self.assertEqual(dns_budget.load(path, 110)['balance'], 480)
            path.write_text('{broken')
            with self.assertRaises(ValueError): dns_budget.load(path, 110)
            path.write_text(json.dumps(dict(state, balance=1801)))
            with self.assertRaises(ValueError): dns_budget.load(path, 110)
        with self.assertRaises(ValueError): dns_budget.change(state, 'view', 99)


class DnssecProbeTests(unittest.TestCase):
    def response(self, flags=0x8020, codes=(), answers=1, signed=False):
        question = b'\0' + struct.pack('!HH', 48, 1)
        answer = b'\0' + struct.pack('!HHIH', 48, 1, 60, 1) + b'x'
        if signed:
            answer += b'\0' + struct.pack('!HHIH', 46, 1, 60, 1) + b'y'
        options = b''.join(struct.pack('!HHH', 15, 2, code) for code in codes)
        opt = b'\0' + struct.pack('!HHIH', 41, 1232, 0, len(options)) + options
        return struct.pack('!6H', 42, flags, 1, answers, 0, 1) + question + answer * answers + opt

    def test_only_authenticated_answers_are_healthy(self):
        self.assertEqual(dnssec_probe.classify(self.response(), 42)['status'], 'secure')
        for flags in (0x8000, 0x8002, 0x8022):
            self.assertEqual(dnssec_probe.classify(self.response(flags), 42)['status'], 'indeterminate')

    def test_bogus_wins_over_transport_error(self):
        for code in range(5, 13):
            result = dnssec_probe.classify(self.response(0x8002, [22, code]), 42)
            self.assertEqual(result['status'], 'validation-error')
        for codes in ([22], [23], [22, 23]):
            self.assertEqual(dnssec_probe.classify(self.response(0x8002, codes), 42)['status'], 'unavailable')
        self.assertEqual(dnssec_probe.classify(self.response(0x8002, [0]), 42)['status'], 'indeterminate')

    def test_validated_denial_of_existence_is_health(self):
        # AD proves validation, including cached NSEC; it says nothing about
        # whether the encrypted upstream is reachable in this round.
        result = dnssec_probe.classify(self.response(0x8023, answers=0), 42)
        self.assertEqual(result['status'], 'secure')
        self.assertEqual(result['detail'], 'authenticated-nonexistence')
        self.assertFalse(result['signed'])
        self.assertEqual(dnssec_probe.classify(self.response(0x8003, answers=0), 42)['status'],
                         'indeterminate')

    def test_probe_names_are_fresh_and_signed_material_is_reported(self):
        names = {dnssec_probe.fresh_name() for _ in range(50)}
        self.assertEqual(len(names), 50)
        self.assertTrue(all(name.startswith('probe-') and name.endswith('.') for name in names))
        self.assertTrue(dnssec_probe.classify(self.response(0x8020, signed=True), 42)['signed'])
        self.assertFalse(dnssec_probe.classify(self.response(0x8020), 42)['signed'])

    def test_malformed_or_unrelated_responses_do_not_authorize_fallback(self):
        for packet in (b'', self.response()[:-1], self.response()[1:]):
            with self.assertRaises((ValueError, struct.error)):
                dnssec_probe.classify(packet, 42)
        with self.assertRaises(ValueError): dnssec_probe.classify(self.response(), 43)

    def test_probe_explicitly_requests_authenticated_data(self):
        stream = unittest.mock.MagicMock()
        stream.__enter__.return_value = stream
        stream.recv.return_value = self.response()
        with patch.object(dnssec_probe.socket, 'socket', return_value=stream), \
                patch.object(dnssec_probe.secrets, 'randbelow', return_value=42):
            result = dnssec_probe.probe(1055)
        packet = stream.send.call_args.args[0]
        self.assertEqual(struct.unpack('!H', packet[2:4])[0] & 0x120, 0x120)
        self.assertEqual(result['status'], 'secure')

    def test_transport_failure_is_not_reported_as_a_signature_verdict(self):
        local = {'status': 'indeterminate', 'detail': 'servfail-no-ede', 'rcode': 2, 'ede': []}
        # The local validator only says it has no verdict; the encrypted path is
        # what decides whether the network or the validator failed.
        self.assertEqual(dnssec_probe.verdict(
            local, {'status': 'reachable', 'detail': 'authenticated'})['status'], 'indeterminate')
        unreachable = dnssec_probe.verdict(
            local, {'status': 'unavailable', 'detail': 'tls-timeout'})
        self.assertEqual(unreachable['status'], 'unavailable')
        self.assertEqual(unreachable['detail'], 'upstream-tls-timeout')
        # A signature verdict from either layer is never demoted to transport.
        self.assertEqual(dnssec_probe.verdict(
            dict(local, status='validation-error', detail='dnssec-ede'),
            {'status': 'unavailable', 'detail': 'tls-timeout'})['status'], 'validation-error')
        self.assertEqual(dnssec_probe.verdict(
            local, {'status': 'validation-error', 'detail': 'dnssec-ede'})['status'],
            'validation-error')
        self.assertEqual(dnssec_probe.verdict(local)['status'], 'indeterminate')

    def test_cached_secure_denial_still_requires_independent_transport(self):
        local = dnssec_probe.classify(self.response(0x8023, answers=0), 42)
        for override in ('', 'z.signed.fixture.example.'):
            with self.subTest(override=override), patch.dict(os.environ, {
                    'NETSEC_DNSSEC_PROBE_NAME': override,
                    'NETSEC_DOT_PROBE_UPSTREAMS': '127.0.0.2@853#dot.fixture.test'}), \
                    patch.object(dnssec_probe, 'probe', return_value=local), \
                    patch.object(dnssec_probe, 'probe_transport', return_value={
                        'status': 'unavailable', 'detail': 'tls-timeout'}) as transport, \
                    contextlib.redirect_stdout(io.StringIO()) as output:
                self.assertEqual(dnssec_probe.main(['probe', '1055']), 2)
                transport.assert_called_once()
                result = json.loads(output.getvalue())
                self.assertEqual(result['local']['status'], 'secure')
                self.assertEqual(result['transport']['status'], 'unavailable')
        self.assertEqual(dnssec_probe.verdict(local, {'status': 'reachable'})['status'], 'secure')

    def test_local_validation_and_transport_can_overlap(self):
        local_started, transport_started = threading.Event(), threading.Event()

        def local(*_args, **_kwargs):
            local_started.set()
            self.assertTrue(transport_started.wait(1))
            return {'status': 'secure'}

        def transport(*_args, **_kwargs):
            transport_started.set()
            self.assertTrue(local_started.wait(1))
            return {'status': 'reachable'}

        with patch.dict(os.environ, {'NETSEC_DOT_PROBE_UPSTREAMS': 'test'}), \
                patch.object(dnssec_probe, 'probe', side_effect=local), \
                patch.object(dnssec_probe, 'probe_transport', side_effect=transport), \
                contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(dnssec_probe.main(['probe', '1055']), 0)

    def test_stream_receive_has_one_deadline_not_one_timeout_per_byte(self):
        stream = unittest.mock.Mock()
        stream.recv.return_value = b'x'
        with patch.object(dnssec_probe.time, 'monotonic', side_effect=[0, 0.9, 1.1]):
            with self.assertRaises(socket.timeout): dnssec_probe.receive(stream, 4, 1)
        self.assertEqual(stream.recv.call_count, 2)

    def test_transport_stage_aggregates_upstreams(self):
        answer = {'status': 'secure', 'detail': 'authenticated', 'rcode': 0, 'ede': [], 'answers': 4}
        def results(*values):
            sequence = iter(values)
            return lambda *args, **kwargs: next(sequence)
        with patch.object(dnssec_probe, 'query_upstream', results(
                {'upstream': 'a', 'status': 'unavailable', 'detail': 'tls-timeout'},
                dict(answer, upstream='b', status='reachable'))):
            self.assertEqual(dnssec_probe.probe_transport(['a', 'b'])['status'], 'reachable')
        # The first live upstream ends the stage; the ones behind it are not
        # probed, so a healthy path costs one exchange.
        seen = []
        def stop_early(text, *args, **kwargs):
            seen.append(text)
            return dict(answer, upstream=text, status='reachable')
        with patch.object(dnssec_probe, 'query_upstream', stop_early):
            self.assertEqual(dnssec_probe.probe_transport(['a', 'b', 'c'])['status'], 'reachable')
        self.assertEqual(seen, ['a'])
        with patch.object(dnssec_probe, 'query_upstream', results(
                {'upstream': 'a', 'status': 'unavailable', 'detail': 'tls-timeout'},
                {'upstream': 'b', 'status': 'unavailable', 'detail': 'tls-error'})):
            aggregate = dnssec_probe.probe_transport(['a', 'b'])
            self.assertEqual((aggregate['status'], aggregate['detail']), ('unavailable', 'tls-timeout'))
        with patch.object(dnssec_probe, 'query_upstream', results(
                {'upstream': 'a', 'status': 'validation-error', 'detail': 'dnssec-ede'})):
            self.assertEqual(dnssec_probe.probe_transport(['a'])['status'], 'validation-error')

    def test_upstream_syntax_matches_unbound(self):
        self.assertEqual(dnssec_probe.parse_upstream('1.1.1.1@853#cloudflare-dns.com'),
                         ('1.1.1.1', 853, 'cloudflare-dns.com'))
        self.assertEqual(dnssec_probe.parse_upstream('1.0.0.1'), ('1.0.0.1', 853, ''))

    def test_slow_validator_cannot_open_plaintext_lease(self):
        with patch.object(dnssec_probe.socket, 'socket', side_effect=socket.timeout):
            result = dnssec_probe.probe(1055)
            self.assertEqual(result['status'], 'indeterminate')
            self.assertEqual(result['detail'], 'local-timeout')
        with patch.object(dnssec_probe.socket, 'socket', side_effect=ConnectionRefusedError):
            self.assertEqual(dnssec_probe.probe(1055)['status'], 'unavailable')


class TailnetDnsTests(unittest.TestCase):
    def setUp(self):
        sandbox = tempfile.TemporaryDirectory()
        self.addCleanup(sandbox.cleanup)
        self.root = Path(sandbox.name)
        self.path = self.root / 'domain'
        self.history = self.root / 'private-suffixes'
        self.servers = self.root / 'servers.conf'
        (self.root / 'base-servers.conf').write_text('server=127.0.0.1#1055\n')
        self.settings = {'ip': 'ip', 'resolvectl': 'resolvectl', 'systemctl': 'systemctl', 'nft': 'nft',
                         'policy_lock': str(self.root / 'lock'), 'sleeping': str(self.root / 'sleeping'),
                         'server_file': str(self.servers), 'tailnet': {
                             'enabled': True, 'interface': 'tailscale0', 'cli': 'tailscale',
                             'resolver': '100.100.100.100', 'domain_file': str(self.path),
                             'history_file': str(self.history)}}
        self.link = 7
        self.now = 100
        self.fail_status = False
        self.fail_resolved = False
        self.values = {'dns': ['9.9.9.9'], 'domain': ['~.'], 'default-route': 'yes'}
        self.status = {'BackendState': 'Running', 'Self': {'UserID': 8}, 'CurrentTailnet': {
            'StableID': 't123', 'MagicDNSEnabled': True, 'MagicDNSSuffix': 'tailfixture.ts.net'}}
        self.commands = []

    def run_tool(self, argv, **kwargs):
        self.commands.append(list(argv))
        output = ''
        if argv[0] == 'tailscale':
            self.assertEqual(kwargs.get('timeout'), 5)
            if self.fail_status:
                raise subprocess.TimeoutExpired('tailscale', 5)
            output = json.dumps(self.status)
        elif argv[0] == 'ip':
            if self.link is None:
                raise subprocess.CalledProcessError(1, argv)
            output = json.dumps([{'ifname': 'tailscale0', 'ifindex': self.link}])
        elif argv[0] == 'nft':
            self.commands.append(kwargs['input'])
        elif argv[0] == 'systemctl':
            if argv[1] == 'show':
                output = '982'
        elif argv[0] == 'resolvectl':
            if self.fail_resolved:
                raise subprocess.CalledProcessError(1, argv)
            if argv[1] == 'revert':
                self.assertFalse(self.path.exists())
                self.values.update(dns=[], domain=[], **{'default-route': 'yes'})
            elif len(argv) > 3:
                if argv[1] == 'domain':
                    self.assertIn(f'server=/{argv[3]}/', self.servers.read_text())
                self.values[argv[1]] = argv[3] if argv[1] == 'default-route' else list(argv[3:])
            elif argv[1] != 'flush-caches':
                value = self.values[argv[1]]
                output = 'Link 7 (tailscale0): ' + (value if isinstance(value, str) else ' '.join(value))
        return subprocess.CompletedProcess(argv, 0, output, '')

    def reconcile(self, check=False):
        resolved_policy.reconcile_tailnet(self.settings, check=check, run=self.run_tool, clock=lambda: self.now)

    def lease(self):
        return json.loads(self.path.read_text())

    def test_scoping_drift_logout_and_account_change(self):
        self.reconcile()
        self.assertEqual(self.values, {'dns': ['100.100.100.100'], 'domain': ['tailfixture.ts.net'], 'default-route': 'no'})
        self.reconcile(check=True)
        self.values['domain'] = ['~.']
        with self.assertRaises(ValueError):
            self.reconcile(check=True)
        self.reconcile()
        original = self.lease()['scope']
        self.status['Self']['UserID'] = 9
        self.commands.clear()
        self.reconcile()
        self.assertNotEqual(self.lease()['scope'], original)
        self.assertIn('flush set inet lf_filter magic_dns_link\n', self.commands)
        self.status['CurrentTailnet']['MagicDNSSuffix'] = 'next.ts.net'
        self.reconcile()
        self.assertEqual(self.lease()['suffix'], 'next.ts.net')
        self.status['BackendState'] = 'Stopped'
        self.reconcile()
        self.assertFalse(self.path.exists())
        self.assertEqual(self.values['dns'], [])
        self.assertEqual(set(self.history.read_text().splitlines()), {'next.ts.net', 'tailfixture.ts.net'})
        self.assertIn('server=/tailfixture.ts.net/', self.servers.read_text())
        self.assertTrue(any(isinstance(argv, list) and argv[:2] == ['systemctl', 'restart'] for argv in self.commands))

    def test_temporary_status_failure_never_renews_authority_and_expires_with_boottime(self):
        self.reconcile()
        before = self.lease()
        self.fail_status = True
        self.now += 60
        self.reconcile(check=True)
        self.reconcile()
        self.assertEqual(self.lease(), before)
        self.now = before['until']
        self.reconcile()
        self.assertFalse(self.path.exists())
        self.assertEqual(self.values['domain'], [])
        self.assertIn('server=/tailfixture.ts.net/', self.servers.read_text())
        self.fail_status = False
        self.reconcile()
        self.assertGreater(self.lease()['until'], before['until'])

    def test_link_replacement_and_sleep_reject_unreadable_prior_scope(self):
        for changed_link in (True, False):
            with self.subTest(changed_link=changed_link):
                self.fail_status = False
                self.reconcile()
                self.fail_status = True
                if changed_link:
                    self.link = 11
                else:
                    (self.root / 'authorization-epoch').write_text('1\n')
                self.reconcile()
                self.assertFalse(self.path.exists())
                self.assertEqual(self.values['domain'], [])

    def test_confirmed_switch_revokes_lease_while_resolved_is_unavailable(self):
        self.reconcile()
        self.status['CurrentTailnet']['MagicDNSSuffix'] = 'next.ts.net'
        self.fail_resolved = True
        with self.assertRaises(subprocess.CalledProcessError):
            self.reconcile()
        self.assertFalse(self.path.exists())
        self.assertIn('server=/tailfixture.ts.net/', self.servers.read_text())

    def test_absent_interface_keeps_private_suffix_local_only(self):
        self.reconcile()
        self.link = None
        self.reconcile()
        self.assertFalse(self.path.exists())
        self.assertIn('server=/tailfixture.ts.net/', self.servers.read_text())

    def test_mode_handoff_keeps_local_only_suffix_entries(self):
        self.reconcile()
        resolved_policy.publish_mode(self.settings, 'server=127.0.0.1#1053\n', self.run_tool)
        self.assertEqual(self.servers.read_text(), 'server=127.0.0.1#1053\nserver=/tailfixture.ts.net/\n')


class TunTests(unittest.TestCase):
    settings = {"ip": "ip", "device": "Mihomo", "table": 2022, "ipv6": True, "uids": [0, 1000]}

    def observer(self, drift_uid=None):
        calls = []
        def run(argv, **kwargs):
            values = []
            for command in kwargs['input'].splitlines():
                query = argv[:3] + shlex.split(command)
                calls.append(query)
                if "link" in query: value = [{"ifname": "Mihomo", "flags": ["UP"]}]
                elif "rule" in query: value = [{"table": 2022}]
                elif "get" in query:
                    uid = int(query[query.index("uid") + 1])
                    value = [{"dev": "ens1" if uid == drift_uid else "Mihomo"}]
                else: value = [{"dev": "Mihomo"}]
                values.append(json.dumps(value))
            return subprocess.CompletedProcess(argv, 0, "\n".join(values), "")
        return run, calls

    def test_actual_route_selection_for_root_and_desktop(self):
        observe, calls = self.observer()
        tun.check(self.settings, observe)
        queries = [argv for argv in calls if "get" in argv]
        self.assertEqual(len(queries), 6)
        self.assertTrue(all(argv[-2:] == ["mark", "0"] for argv in queries))
        for uid in (0, 1000):
            observe, calls = self.observer(drift_uid=uid)
            with self.subTest(uid=uid), self.assertRaises(ValueError): tun.check(self.settings, observe)

    def test_ipv4_only_and_invalid_kernel_observations(self):
        observe, calls = self.observer()
        tun.check(dict(self.settings, ipv6=False), observe)
        self.assertFalse(any("-6" in argv for argv in calls))
        for value in ("[]", "{}", "null", "not-json", '[{"ifname":"Mihomo","flags":[]}]'):
            def bad(argv, **kwargs): return subprocess.CompletedProcess(argv, 0, value, "")
            with self.subTest(value=value), self.assertRaises(ValueError): tun.check(self.settings, bad)
        with patch.object(tun.time, "monotonic", side_effect=[0, 3]):
            with self.assertRaises(ValueError): tun.check(self.settings, observe)

    def test_namespace_and_host_share_deadline_without_serial_wait(self):
        both = threading.Barrier(2, timeout=1)
        deadlines = []
        def namespace(settings, deadline):
            deadlines.append(deadline)
            both.wait()
        observe, calls = self.observer()
        def host(argv, **kwargs):
            if not calls:
                both.wait()
            self.assertGreater(kwargs['timeout'], 0)
            self.assertLessEqual(kwargs['timeout'], 2)
            return observe(argv, **kwargs)
        with patch.object(tun, 'namespace_check', side_effect=namespace):
            tun.check(dict(self.settings, observer='fixture'), host)
        self.assertEqual(len(deadlines), 1)
        self.assertEqual(len(calls), 11)
        # A healthy host cannot substitute for a missing private TUN, and a
        # healthy private TUN cannot substitute for incorrect host selection.
        with patch.object(tun, 'namespace_check', side_effect=ValueError('private TUN down')):
            with self.assertRaisesRegex(ValueError, 'private TUN down'):
                tun.check(dict(self.settings, observer='fixture'), self.observer()[0])
        with patch.object(tun, 'namespace_check'):
            with self.assertRaises(ValueError):
                tun.check(dict(self.settings, observer='fixture'), self.observer(drift_uid=1000)[0])

    def test_only_confirmed_kernel_failures_are_tun_mismatches(self):
        for detail in ('Device "Mihomo" does not exist.', 'Error: ipv4: FIB table does not exist.',
                       'RTNETLINK answers: Network is unreachable', 'Cannot dump links: Interrupted system call'):
            error = subprocess.CalledProcessError(1, ['ip'], stderr=detail)
            expected = subprocess.CalledProcessError if detail.startswith('Cannot dump') else tun.TunMismatch
            with self.subTest(detail=detail), self.assertRaises(expected):
                tun.check(self.settings, unittest.mock.Mock(side_effect=error))

    def test_namespace_mismatch_survives_unavailable_host_view(self):
        with patch.object(tun, 'namespace_check', side_effect=tun.TunMismatch('private TUN down')):
            with self.assertRaisesRegex(tun.TunMismatch, 'private TUN down'):
                tun.check(dict(self.settings, observer='fixture'),
                          unittest.mock.Mock(side_effect=TimeoutError('host observation timed out')))


class HostObserverTests(unittest.TestCase):
    def setUp(self):
        self.host = module('host_checks')

    def test_only_root_can_request_one_fixed_observation(self):
        request = b'T' + bytes(range(16))
        for uid, packet in ((1000, request), (0, request[:-1]), (0, request + b'x'), (0, b'X' + request[1:])):
            stream = unittest.mock.Mock()
            stream.getsockopt.return_value = struct.pack('iII', 42, uid, 0)
            stream.recv.return_value = packet
            inspect = unittest.mock.Mock()
            self.host.serve_one(stream, inspect)
            inspect.assert_not_called()
            stream.send.assert_not_called()

    def test_reuses_modules_but_never_a_result_or_a_challenge(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'settings'
            path.write_text('{}')
            settings = dict(tunSettings=path, listenerSettings=path, tun='tun', listeners='listeners')
            with patch.object(self.host, 'load_module', side_effect=[tun, listeners]) as load:
                inspect = self.host.checks(settings)
            self.assertEqual(load.call_count, 2)
            stream = unittest.mock.Mock()
            stream.getsockopt.return_value = struct.pack('iII', 42, 0, 0)
            with patch.object(tun, 'check', side_effect=[None, tun.TunMismatch(), TimeoutError()]) as routes, \
                    patch.object(listeners, 'check', side_effect=[listeners.ListenerMismatch(), None]) as sockets:
                for index, (action, status) in enumerate(zip(b'TTTLD', [0, 1, 2, 1, 0])):
                    packet = bytes([action]) + index.to_bytes(16, 'big')
                    stream.recv.return_value = packet
                    self.host.serve_one(stream, inspect)
                    stream.send.assert_called_with(packet + bytes([status]))
                self.assertEqual(routes.call_count, 3)
                self.assertEqual([c.args[1] for c in sockets.call_args_list], [['core'], ['core', 'real-dns']])


class CoreObserverTests(unittest.TestCase):
    def setUp(self):
        self.observer = module('core_network')

    def test_each_caller_class_has_an_independent_accept_pool(self):
        observer = self.observer
        servers = [unittest.mock.MagicMock() for _ in range(3)]
        for server in servers:
            server.__enter__.return_value = server
        failures = unittest.mock.Mock()
        failures.get.return_value = OSError('fixture complete')
        with tempfile.TemporaryDirectory() as directory:
            paths = [str(Path(directory) / name) for name in ('desktop', 'supervisor', 'strict')]
            settings = dict(zip(('observer', 'supervisorObserver', 'strictObserver'), paths),
                            relayUid=123, desktopUid=1000)
            with patch.object(observer, 'module', side_effect=[listeners, tun]), \
                    patch.object(observer.grp, 'getgrnam', return_value=unittest.mock.Mock(gr_gid=456)), \
                    patch.object(observer, 'Queue', return_value=failures), patch.object(observer, 'Thread') as thread, \
                    patch.object(observer.socket, 'socket', side_effect=servers), \
                    patch.object(observer.os, 'chown') as chown, patch.object(observer.os, 'chmod') as chmod:
                with self.assertRaisesRegex(OSError, 'fixture complete'):
                    observer.observe(settings)
            self.assertEqual(chown.call_args_list,
                             [unittest.mock.call(path, -1, 456) for path in paths[1:]])
            self.assertEqual(chmod.call_args_list,
                             [unittest.mock.call(path, mode) for path, mode in zip(paths, (0o666, 0o660, 0o660))])
        workers = [call.kwargs['args'] for call in thread.call_args_list]
        for server, path, uids, operations in zip(
                servers, paths, ({0, 1000}, {0, 123}, {0, 123}),
                ({b'listeners\n'}, {b'listeners\n', b'tun\n', b'uplink-peers\n'}, {b'strict-tcp4\n'})):
            server.bind.assert_called_once_with(path)
            server.listen.assert_called_once()
            assigned = [worker for worker in workers if worker[0] is server]
            self.assertGreater(len(assigned), 0)
            for _, worker_uids, handlers, _, _ in assigned:
                self.assertEqual(worker_uids, uids)
                self.assertEqual(set(handlers), operations)

    def test_callers_are_authenticated_before_request_and_only_allowed_operations_run(self):
        handler = unittest.mock.Mock(return_value={'sockets': []})
        for uid, operation, allowed in ((1000, b'listeners\n', True), (1000, b'tun\n', False),
                                        (1001, b'listeners\n', False), (1000, b'uplink-peers\n', False)):
            with self.subTest(uid=uid, operation=operation):
                stream = unittest.mock.Mock()
                stream.getsockopt.return_value = struct.pack('iII', 42, uid, 100)
                stream.recv.side_effect = [operation[:3], operation[3:]]
                handler.reset_mock()
                self.observer.observe_connection(stream, {1000},
                                                 {b'listeners\n': handler, b'uplink-peers\n': handler},
                                                 tun.TunMismatch)
                reply = json.loads(stream.sendall.call_args.args[0])
                self.assertIs(reply['ok'], allowed)
                if allowed:
                    handler.assert_called_once()
                else:
                    handler.assert_not_called()
                    self.assertEqual(reply['status'], 'mismatch')
                if uid != 1000:
                    stream.recv.assert_not_called()

    def test_request_distinguishes_transport_failure_from_authentication_failure(self):
        observer = self.observer
        stream = unittest.mock.MagicMock()
        stream.__enter__.return_value = stream
        socket_info = unittest.mock.Mock(st_uid=0, st_mode=stat.S_IFSOCK | 0o660)
        parent_info = unittest.mock.Mock(st_uid=0, st_mode=stat.S_IFDIR | 0o755)
        for uid, chunks, expected in (
                (1000, [], observer.ObservationMismatch),
                (0, [b'{"ok":false,"status":"mismatch","detail":"TUN down"}', b''], observer.ObservationMismatch),
                (0, [TimeoutError('observation timed out')], observer.ObservationUnavailable),
                (0, [b'{"ok":true', b''], observer.ObservationUnavailable)):
            with self.subTest(uid=uid, chunks=chunks):
                stream.getsockopt.return_value = struct.pack('iII', 42, uid, 100)
                stream.recv.side_effect = chunks
                with patch.object(observer.os, 'stat', side_effect=[socket_info, parent_info]), \
                        patch.object(observer.socket, 'socket', return_value=stream), self.assertRaises(expected):
                    observer.request('/run/mihomo-network/supervisor.sock', 'tun')


class CoreLinkTests(unittest.TestCase):
    def test_teardown_deletes_only_verified_veth_before_releasing_namespace(self):
        policy = module('core_network')
        settings = dict(interface='Mihomo', namespace='lf-core', namespacePath='/run/netns/lf-core',
                        hostMac='02:4c:46:00:00:01')
        with tempfile.TemporaryDirectory() as directory:
            owner = Path(directory) / 'topology'
            owner.touch()
            link = dict(linkinfo={'info_kind': 'veth'}, address='02:4c:46:00:00:02')
            def run(settings, tool, *args):
                return subprocess.CompletedProcess(args, 0, json.dumps([link]))
            with patch.object(policy, 'TOPOLOGY_OWNER', owner), patch.object(policy, 'validate'), \
                    patch.object(policy.Path, 'exists', return_value=True), patch.object(policy, 'routes') as routes, \
                    patch.object(policy, 'run', side_effect=run) as command:
                with self.assertRaisesRegex(ValueError, 'foreign'):
                    policy.teardown(settings)
                routes.assert_not_called()
                command.assert_called_once()
                link['address'] = settings['hostMac']
                policy.teardown(settings)
                routes.assert_called_once_with(settings, False)
                self.assertEqual([call.args[2:] for call in command.call_args_list[2:]],
                                 [('link', 'delete', 'Mihomo'), ('netns', 'delete', 'lf-core')])
            self.assertFalse(owner.exists())

    def test_existing_lan_and_vpn_overlap_refuses_the_internal_link(self):
        policy = module('core_network')
        settings = {'subnet4': '10.255.253.0/30', 'subnet6': 'fd46:6c66:636f::/64',
                    'interface': 'Mihomo', 'ipv6': True, 'table': 2022}
        addresses, routes = [], []
        def observe(s, program, *args):
            value = addresses if 'address' in args else routes
            return subprocess.CompletedProcess(args, 0, json.dumps(value), '')
        with patch.object(policy, 'run', side_effect=observe):
            policy.check_overlap(settings)
            for cidr in ('10.0.0.0/8', 'fd46:6c66:636f::/64'):
                routes[:] = [{'dst': cidr, 'dev': 'vpn0', 'table': 52}]
                with self.subTest(cidr=cidr), self.assertRaises(ValueError):
                    policy.check_overlap(settings)
            routes[:] = [{'dst': 'default', 'dev': 'ens1'},
                         {'dst': '10.255.253.0/30', 'dev': 'Mihomo'},
                         {'dst': '10.0.0.0/8', 'type': '9', 'table': 2021}]
            policy.check_overlap(settings)
            addresses[:] = [{'ifname': 'ens1', 'addr_info': [
                {'local': '10.255.253.1', 'prefixlen': 24}]}]
            with self.assertRaises(ValueError):
                policy.check_overlap(settings)


class CoreRoutesTests(unittest.TestCase):
    settings = dict(rule=9000, table=2022, interface='Mihomo', core4='10.255.253.2',
                    core6='fd46:6c66:636f::2', ipv6=True, coreMark=6666, tailscaleMark=524288,
                    bypassUids=[301, 302], routeExclude=['10.0.0.0/8', 'fd00::/8'])

    def setUp(self):
        self.network = module('core_network')
        self.rpdb = module('rpdb')

    def rows(self, settings):
        return [self.rpdb.expected(priority, (*args, 'protocol', self.network.ROUTE_PROTOCOL))
                for priority, args in self.network.rule_specs(settings)]

    def plan(self, family, current, previous, rules, routes):
        return self.network.route_plan(family, current, previous, list(rules), routes, self.rpdb)

    def test_missing_rules_and_fib_are_restored_in_both_families(self):
        settings = self.settings
        for family in (4, 6):
            with self.subTest(family=family):
                rows = self.rows(settings)
                rows[1] = self.rpdb.normalize(dict(rows[1], action='7'))
                routes = [route for route, _ in self.network.route_specs(settings, family)]
                routes[-1] = dict(routes[-1], type='9')
                self.assertEqual(self.plan(family, settings, [settings], rows, routes), [])
                partial = self.plan(family, settings, [settings], rows[:1], [])
                self.assertEqual([entry[:2] for entry in partial[:2]], [('route', 'replace')] * 2)
                self.assertEqual([entry[3] for entry in partial[2:]], [row['priority'] for row in rows[1:]])
                self.assertEqual(self.plan(family, settings, [settings], rows, []), partial[:2])

    def test_retirement_preserves_unowned_rows_and_detects_active_conflicts(self):
        current = self.settings
        old = dict(current, rule=9020, table=2020)
        rules = self.rows(old)
        routes = [route for route, _ in self.network.route_specs(old, 4)]
        foreign = self.rpdb.expected(old['rule'], ('iif', 'wlo1', 'lookup', 'main'))
        foreign_route = dict(routes[0], dev='wlo1')
        commands = self.plan(4, None, [old], [foreign, *rules], [foreign_route, *routes])
        self.assertEqual(len(commands), len(rules) + len(routes))
        self.assertTrue(all(self.network.ROUTE_PROTOCOL == operation[-1] for operation in commands))
        self.assertEqual(self.plan(4, None, [old], [foreign], [foreign_route]), [])
        self.assertRaisesRegex(ValueError, 'IPv4 foreign policy rule at priority 9000',
                               self.plan, 4, current, [old], [dict(foreign, priority=9000)], [])
        self.assertRaisesRegex(ValueError, 'IPv4 foreign route in table 2022',
                               self.plan, 4, current, [old], [foreign], [dict(foreign_route, table='2022')])
        next_commands = self.plan(4, current, [old], [foreign, *rules], routes)
        self.assertEqual([item[3] for item in next_commands if item[:2] == ('rule', 'del')],
                         [row['priority'] for row in rules])

    def test_untagged_rules_are_foreign(self):
        settings = self.settings
        priority, args = self.network.rule_specs(settings)[0]
        rule = self.rpdb.expected(priority, args)
        self.assertEqual(self.plan(4, None, [], [rule], []), [])
        self.assertRaisesRegex(ValueError, 'foreign policy rule',
                               self.plan, 4, settings, [], [rule], [])

    def test_interrupted_application_keeps_ownership_for_the_next_run(self):
        network = self.network
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            owner = root / 'owner'
            def command(settings, tool, *arguments, **kwargs):
                if '-batch' in arguments:
                    return subprocess.CompletedProcess(arguments, 0, '[]\n' * len(kwargs['input'].splitlines()), '')
                self.assertEqual(json.loads(owner.read_text()), [self.settings])
                raise subprocess.CalledProcessError(1, arguments)
            with patch.object(network, 'ROUTES_OWNER', owner), \
                    patch.object(network, 'TOPOLOGY_OWNER', root / 'topology'), \
                    patch.object(network, 'check_overlap'), patch.object(network.Path, 'exists', return_value=True), \
                    patch.object(network, 'module', return_value=self.rpdb), patch.object(network, 'run', command):
                with self.assertRaises(subprocess.CalledProcessError):
                    network.reconcile_routes(dict(self.settings, tun=True), True)
                network.reconcile_routes(dict(self.settings, tun=True), False)
            self.assertFalse(owner.exists())

    def test_host_reconciliation_reads_one_batch_per_family_and_checks_fresh_overlap(self):
        network = self.network
        settings = dict(self.settings, tun=True, subnet4='10.255.253.0/30', subnet6='fd46:6c66:636f::/64')
        addresses = {4: [], 6: []}
        reads = []

        def command(settings, tool, *args, **kwargs):
            self.assertEqual(args[-2:], ('-batch', '-'))
            family = int(args[2][-1])
            self.assertEqual(kwargs['input'].splitlines(), ['route show table all', 'rule show', 'address show'])
            reads.append(family)
            values = ([route for route, _ in network.route_specs(settings, family)], self.rows(settings), addresses[family])
            return subprocess.CompletedProcess(args, 0, '\n'.join(map(json.dumps, values)), '')

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            owner = root / 'owner'
            owner.write_text(json.dumps([self.settings]))
            with patch.object(network, 'ROUTES_OWNER', owner), \
                    patch.object(network, 'TOPOLOGY_OWNER', root / 'topology'), \
                    patch.object(network.Path, 'exists', return_value=True), \
                    patch.object(network, 'module', return_value=self.rpdb), patch.object(network, 'run', command):
                network.reconcile_routes(settings, True)
                self.assertEqual(reads, [4, 6])
                addresses[6].append({'ifname': 'ens1', 'addr_info': [
                    {'local': 'fd46:6c66:636f::1', 'prefixlen': 64}]})
                with self.assertRaisesRegex(ValueError, 'overlaps an existing interface address'):
                    network.reconcile_routes(settings, True)
                self.assertEqual(reads, [4, 6, 4, 6])
        with patch.object(network, 'run', return_value=subprocess.CompletedProcess([], 0, '[]', '')):
            with self.assertRaisesRegex(ValueError, 'incomplete IPv4 host routing observation'):
                network.host_route_snapshot(settings, 4, addresses=True)

    def test_fake_ip_route_only_tracks_the_managed_proxy_routing_lifecycle(self):
        network = self.network
        settings = dict(self.settings, tun=True, fake='198.18.0.0/16')
        fake = '198.18.0.0/16'
        owned = {'dst': fake, 'gateway': settings['core4'], 'dev': settings['interface'], 'flags': []}
        path = (fake, 'via', settings['core4'], 'dev', settings['interface'], 'proto')
        install = ('route', 'add', *path, network.ROUTE_PROTOCOL)
        remove = ('route', 'del', *path, '3')
        self.assertEqual(network.fake_route_plan(settings, True, [], []), [install])
        self.assertEqual(network.fake_route_plan(settings, True, [], [owned]), [])
        self.assertEqual(network.fake_route_plan(settings, False, [settings], [owned]), [remove])
        tagged = dict(owned, protocol=int(network.ROUTE_PROTOCOL), table=254, type=1)
        self.assertEqual(network.fake_route_plan(settings, True, [], [tagged]), [])
        self.assertEqual(network.fake_route_plan(settings, False, [settings], [tagged]),
                         [('route', 'del', *path, network.ROUTE_PROTOCOL)])
        for foreign in (dict(owned, dev='wlo1'), dict(owned, protocol=4), dict(owned, metric=90)):
            with self.subTest(foreign=foreign):
                with self.assertRaisesRegex(ValueError, 'foreign route for fake-IP pool'):
                    network.fake_route_plan(settings, True, [], [foreign])
                self.assertEqual(network.fake_route_plan(settings, False, [settings], [foreign]), [])

    def test_wireguard_cleanup_matches_numeric_icmp_selectors_exactly(self):
        for family, name, number in ((4, 'icmp', '1'), (6, 'ipv6-icmp', '58')):
            with self.subTest(family=family):
                wanted = self.rpdb.expected(4909, ('iif', 'lo', 'ipproto', name, 'unreachable'))
                row = dict(priority=4909, src='all', iif='lo', ipproto=f'ipproto-{number}', action='7')
                managed = self.rpdb.normalize(row)
                self.assertEqual(managed, wanted)
                other = self.rpdb.normalize(dict(row, ipproto='ipproto-17'))
                self.assertEqual(self.rpdb.rule_deletions(family, wanted, [managed, other]), 1)
                extra = self.rpdb.normalize(dict(row, fwmark='0x1'))
                self.assertEqual(self.rpdb.rule_deletions(family, wanted, [extra]), 0)
                with self.assertRaisesRegex(ValueError, 'ambiguous policy rule'):
                    self.rpdb.rule_deletions(family, wanted, [managed, extra])

    def test_wireguard_cleanup_skips_a_foreign_only_collision(self):
        tunnel = module('ip_tunnel')
        policy = dict(device='lf-wg-unit-fixture', priority=4900, table=763, uplinks=['ens1'],
                      outerMark='0x4c460010', echoMark='0x4c460011', endpointAddress='1.1.1.1',
                      relayAddress='9.9.9.9', clientIpv4='172.16.1.2', clientIpv6='fd00::2',
                      probeIpv4='8.8.8.8', probeIpv6='2606:4700:4700::1111')
        values = tunnel.addresses(policy)
        first, selector = tunnel.rules(policy, values, 4)[0]
        wanted = self.rpdb.expected(first, selector)
        foreign = self.rpdb.expected(first, ('iif', 'wlo1', 'lookup', 'main'))
        with tempfile.TemporaryDirectory() as directory:
            owner = Path(directory, 'owner')
            owner.write_text(json.dumps(policy))
            settings = {'ownership': str(owner), 'rpdbModule': ROOT / MODULE_PATHS['rpdb']}
            def command(settings, tool, *arguments):
                if 'show' in arguments:
                    return json.dumps([foreign, wanted] if '-4' in arguments else [foreign])
            with patch.object(tunnel, 'command', side_effect=command) as calls:
                tunnel.stop(settings)
            deletes = [call.args[2:] for call in calls.call_args_list if 'del' in call.args]
            self.assertEqual(deletes, [('-4', 'rule', 'del', 'pref', first, *selector, 'type', 'unicast')])
            self.assertFalse(owner.exists())


class UplinkWatchTests(unittest.TestCase):
    def setUp(self):
        self.network = module('core_network')

    def test_uses_selected_routes_for_the_active_peer_and_default(self):
        network = self.network
        settings = dict(ipv6=False, core4='10.255.253.2', interface='Mihomo', coreMark=6666,
                        uplinks=['ens1', 'wlo1'])
        expected_routes = {'8.8.8.8': {'dev': 'wlo1', 'gateway': '192.0.2.1'},
                           '9.9.9.9': {'dev': 'ens1', 'gateway': '100.67.0.1'}}
        sources = {'8.8.8.8': {'prefsrc': '192.0.2.2'}, '9.9.9.9': {'prefsrc': '100.67.0.2'}}
        with patch.object(network, 'route_lookups', side_effect=[expected_routes, sources]) as lookups:
            paths = network.effective_paths(settings, {'4': ['8.8.8.8']})
        self.assertEqual(paths['8.8.8.8'], {'device': 'wlo1', 'gateway': '192.0.2.1', 'source': '192.0.2.2'})
        self.assertEqual(paths['9.9.9.9'], {'device': 'ens1', 'gateway': '100.67.0.1', 'source': '100.67.0.2'})
        self.assertTrue(all(query[-2:] == ['iif', 'Mihomo'] for query in lookups.call_args_list[0].args[-1]))

    def test_partial_lookup_distinguishes_no_route_from_missing_observation(self):
        network = self.network
        commands = [['route', 'get', '8.8.8.8'], ['route', 'get', '9.9.9.9']]
        row = {'dst': '9.9.9.9', 'dev': 'ens1', 'gateway': '192.0.2.1'}
        no_route = subprocess.CompletedProcess([], 1, json.dumps([row]),
                                               'RTNETLINK answers: Network is unreachable\nCommand failed -:1\n')
        interrupted = subprocess.CompletedProcess([], -9, json.dumps([row]), '')
        with patch.object(network, 'run', side_effect=[no_route, interrupted]):
            self.assertEqual(network.route_lookups({}, 4, commands), {row['dst']: row})
            with self.assertRaises(subprocess.CalledProcessError):
                network.route_lookups({}, 4, commands)

    def test_rotation_retains_a_still_valid_temporary_source(self):
        network = self.network
        target = '2620:fe::fe'
        path = {'device': 'ens1', 'gateway': 'fe80::1', 'source': '2001:db8::2'}
        observed = {target: dict(path, source='2001:db8::3')}
        addresses = [{'ifname': 'ens1', 'addr_info': [
            {'local': path['source'], 'temporary': True, 'deprecated': True, 'valid_life_time': 60}]}]
        with patch.object(network, 'run', return_value=subprocess.CompletedProcess([], 0, json.dumps(addresses), '')):
            network.retain_temporary_sources({}, {target: path}, observed)
        self.assertEqual(observed, {target: path})
        observed = {target: dict(path, source='2001:db8::3')}
        with patch.object(network, 'run', return_value=subprocess.CompletedProcess([], 0, '[]', '')):
            network.retain_temporary_sources({}, {target: path}, observed)
        self.assertEqual(observed[target]['source'], '2001:db8::3')

    def test_recovery_retries_activation_and_waits_for_a_new_running_invocation(self):
        network = self.network
        target = '9.9.9.9'
        original = {target: {'device': 'ens1', 'gateway': '192.0.2.1', 'source': '192.0.2.2'}}
        moved = {target: dict(original[target], gateway='192.0.2.10')}
        with tempfile.TemporaryDirectory() as directory:
            state = Path(directory, 'recovery')
            with patch.object(network, 'UPLINK_STATE', state), patch.object(network, 'proxy_requested', return_value=True), \
                    patch.object(network, 'core_unit', return_value=('old', True, False)) as unit, \
                    patch.object(network, 'run') as command:
                recovery = network.UplinkRecovery()
                self.assertFalse(recovery.update({}, original, None, 1))
                command.assert_not_called()
                unit.return_value = ('old', False, True)
                self.assertTrue(recovery.update({}, moved, 200, 2))
                command.assert_not_called()
                unit.return_value = ('old', True, False)
                command.side_effect = subprocess.CalledProcessError(1, ['systemctl'])
                with self.assertRaises(subprocess.CalledProcessError):
                    recovery.update({}, moved, 200, 3)
                self.assertEqual(recovery.applied, {'paths': original, 'wake': None})
                self.assertTrue(recovery.update({}, moved, 200, 3.5))
                command.side_effect = None
                self.assertTrue(recovery.update({}, moved, 200, 4))
                self.assertEqual(command.call_count, 2)
                restarted_watcher = network.UplinkRecovery()
                unit.return_value = ('new', True, False)
                self.assertFalse(restarted_watcher.update({}, moved, 200, 5))
                self.assertEqual(restarted_watcher.applied, {'paths': moved, 'wake': 200})
                self.assertEqual(command.call_count, 2)


class CoreLoopbackTests(unittest.TestCase):
    def test_local_grants_reserved_ports_and_dns_policy(self):
        broker = module('core_loopback')
        settings = {'ipv6': True, 'strictDns': True,
                    'localTargets': ['127.0.0.0/8', '::1/128'],
                    'ports': {'dnsmasq': 1054},
                    'reservedPorts': [1053, 1054, 1055, 1056, 1057, 1058, 1059, 1060, 1061, 1062,
                                      7896, 7897, 7898, 14661, 33332, 33333]}
        for version, address in ((4, '127.0.0.1'), (6, '::1')):
            self.assertEqual(broker.target(settings, version, 18098), (address, 18098))
            for port in (0, 53, 65536, *settings['reservedPorts']):
                with self.subTest(version=version, port=port), self.assertRaises(ValueError):
                    broker.target(settings, version, port)
            with self.assertRaises(ValueError):
                broker.target(dict(settings, localTargets=[]), version, 18098)
            # Opportunistic DNS is a separate fixed gateway exception. It
            # never grants arbitrary ports when local DIRECT is disabled.
            self.assertEqual(broker.target(dict(settings, strictDns=False, localTargets=[]),
                                           version, 53), (address, 1054))
        with self.assertRaises(ValueError):
            broker.target(dict(settings, ipv6=False), 6, 18098)


class UdpHealthTests(unittest.TestCase):
    def test_echo_requires_the_exact_nonce(self):
        udp = module('udp_health')
        address, port = udp.endpoint({'address': '9.9.9.99', 'port': 1024})
        nonce = b'a' * 24
        for response, expected in ((nonce, 'verified'), (nonce + b'x', 'no-reply'), (b'other', 'no-reply')):
            with patch.object(udp.socket, 'socket') as opened, patch.object(udp.secrets, 'token_bytes', return_value=nonce):
                stream = opened.return_value.__enter__.return_value
                stream.recv.return_value = response
                self.assertEqual(udp.echo(address, port), expected)
                stream.connect.assert_called_once_with(('9.9.9.99', 1024))
                stream.send.assert_called_once_with(nonce)
        with self.assertRaises(ValueError):
            udp.endpoint({'address': '169.254.169.254', 'port': 1024})

    def test_probe_results_are_bound_to_enabled_endpoint_and_routing(self):
        state = module('state')
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            settings = root / 'enabled.json'
            settings.write_text('first endpoint')
            (root / 'proxy-mode').mkdir()
            epoch = root / 'proxy-mode/authorization-epoch'
            routing = dict(routing_consistent=True, routing_applied='proxy-only', routing_phase='ready',
                           egress_requested='a' * 64, egress_epoch=2, routing_epoch=4,
                           routing_policy_digest='b' * 64)
            source = dict(boot_id='boot', snapshot='c' * 64)
            with patch.object(state, 'UDP_PROBE_SETTINGS', settings):
                first = state.udp_probe_binding(root, 'boot', 1, routing, source)
                settings.write_text('another endpoint')
                second = state.udp_probe_binding(root, 'boot', 1, routing, source)
                self.assertNotEqual(first['settings'], second['settings'])
                epoch.write_text('changed')
                self.assertEqual(state.udp_probe_binding(root, 'boot', 1, routing, source)['epoch'], 'changed')
                self.assertIsNone(state.udp_probe_binding(root, 'boot', 1,
                    dict(routing, routing_applied='rules'), source))
                settings.unlink()
                self.assertIsNone(state.udp_probe_binding(root, 'boot', 1, routing, source))


class ListenerTests(unittest.TestCase):
    def expected(self):
        return [{'protocol': protocol, 'address': '127.0.0.1', 'port': 1053,
                 'uids': [0], 'cgroup': '/system.slice/mihomo.service'} for protocol in ('tcp', 'udp')]

    def snapshot(self, udp_group='/system.slice/mihomo.service', udp_uid=0):
        def run(argv, **kwargs):
            udp = argv[-1].endswith('u')
            group, uid = (udp_group, udp_uid) if udp else ('/system.slice/mihomo.service', 0)
            line = f'UNCONN 0 0 127.0.0.1:1053 0.0.0.0:* uid:{uid} ino:123 sk:abcd cgroup:{group} <->\n'
            return subprocess.CompletedProcess(argv, 0, line, '')
        return listeners.snapshot('ss', {'tcp', 'udp'}, run)

    def test_udp_owner_and_cgroup_are_independently_required(self):
        listeners.verify(self.expected(), self.snapshot())
        for sockets, cause in ((self.snapshot(udp_uid=1000), 'uid'),
                               (self.snapshot(udp_group='/user.slice/impostor'), 'cgroup'),
                               (self.snapshot()[:1], 'missing'), (self.snapshot()[1:], 'missing'),
                               (self.snapshot() + self.snapshot(), 'duplicate')):
            with self.assertRaises(listeners.ListenerMismatch) as caught:
                listeners.verify(self.expected(), sockets)
            self.assertEqual(caught.exception.diagnosis, 'host ' + cause)

    def test_wildcards_and_missing_extended_metadata_are_rejected(self):
        for field, value in [('address', '*'), ('extended', False), ('cgroup', None)]:
            sockets = self.snapshot()
            sockets[1][field] = value
            with self.assertRaises(ValueError): listeners.verify(self.expected(), sockets)

    def test_host_and_core_namespace_listeners_cannot_replace_each_other(self):
        expected, sockets = self.expected(), self.snapshot()
        for item in expected:
            item['namespace'] = True
        with self.assertRaises(listeners.ListenerMismatch) as caught:
            listeners.verify(expected, sockets)
        self.assertEqual(caught.exception.diagnosis, 'core missing')
        for item in sockets:
            item['namespace'] = True
        listeners.verify(expected, sockets)
        with self.assertRaises(ValueError):
            listeners.verify(self.expected(), sockets)

    def test_namespace_checks_select_reserved_capacity_for_root_and_gost(self):
        observer = unittest.mock.Mock()
        observer.request.return_value = {'sockets': []}
        settings = dict(observer_module='/fixture/core_network.py', observer='/desktop',
                        supervisor_observer='/supervisor', supervisor_uids=[0, 123])
        with patch.object(listeners.importlib.util, 'module_from_spec', return_value=observer), \
                patch.object(listeners.importlib.util, 'spec_from_file_location'):
            for uid, endpoint in ((0, '/supervisor'), (123, '/supervisor'), (1000, '/desktop')):
                with self.subTest(uid=uid), patch.object(listeners.os, 'geteuid', return_value=uid):
                    self.assertEqual(listeners.namespace_snapshot(settings), [])
                    observer.request.assert_called_with(endpoint, 'listeners')


class LinkTests(unittest.TestCase):
    def test_raw_lease_parser(self):
        self.assertEqual(link.resolvers("domain_name_servers = 192.0.2.53 127.0.0.1\nlease_time = 10"), ["192.0.2.53"])
        self.assertEqual(link.resolvers("domain_name_servers='192.0.2.53,192.0.2.54'"), ["192.0.2.53", "192.0.2.54"])

    def test_reads_runtime_lease_mirror_without_daemon_socket(self):
        with tempfile.TemporaryDirectory() as directory:
            Path(directory, "dns-ens1").write_text("domain_name_servers='192.0.2.53'\n")
            settings = {"ip": "ip", "nmcli": "nmcli", "interfaces": ["ens1"],
                        "dhcp_interfaces": ["ens1"], "lease_directory": directory}
            calls = []

            def run(argv):
                calls.append(argv)
                if "route" in argv: return '[{"dev":"ens1","gateway":"100.67.0.1"}]'
                if "addr" in argv: return '[]'
                return ""

            with patch.object(link, "command", side_effect=run), \
                    contextlib.redirect_stdout(io.StringIO()) as output:
                link.main(settings)
        self.assertEqual(json.loads(output.getvalue())["servers"], ["192.0.2.53"])
        self.assertFalse(any(Path(argv[0]).name == "dhcpcd" for argv in calls))

    def test_missing_lease_file_does_not_query_dhcpcd_socket(self):
        with tempfile.TemporaryDirectory() as directory:
            settings = {"ip": "ip", "nmcli": "nmcli", "interfaces": ["ens1"],
                        "dhcp_interfaces": ["ens1"], "lease_directory": directory}
            calls = []

            def run(argv):
                calls.append(argv)
                if "route" in argv: return '[{"dev":"ens1","gateway":"100.67.0.1"}]'
                if "addr" in argv: return '[]'
                if "DHCP4.OPTION" in argv: return "DHCP4.OPTION[1]: domain_name_servers = 192.0.2.54"
                return ""

            with patch.object(link, "command", side_effect=run), \
                    contextlib.redirect_stdout(io.StringIO()) as output:
                link.main(settings)
        self.assertEqual(json.loads(output.getvalue())["servers"], ["192.0.2.54"])
        self.assertFalse(any(Path(argv[0]).name == "dhcpcd" for argv in calls))

    def test_no_uplink_does_not_read_dhcp_resolvers(self):
        settings = {"ip": "ip", "interfaces": ["eth1", "wlo1"],
                    "dhcp_interfaces": ["eth1"], "lease_directory": "/run/dhcpcd"}
        for routes in ([], [{"dev": "eth1", "flags": ["linkdown"]}]):
            with self.subTest(routes=routes), \
                    patch.object(link, "command", return_value=json.dumps(routes)) as command, \
                    contextlib.redirect_stdout(io.StringIO()) as output:
                link.main(settings)
                command.assert_called_once_with(["ip", "-j", "-4", "route", "show", "table", "main", "default"])
                self.assertEqual(json.loads(output.getvalue()), {"identity": "offline", "interface": "", "servers": []})

    def test_dhcp_changes_keep_budget_but_reconnect_does_not(self):
        settings = {"ip": "ip", "nmcli": "nmcli", "dhcpcd": "dhcpcd", "dhcpcd_config": "unused",
                    "interfaces": ["ens1"], "dhcp_interfaces": ["ens1"]}
        server, downs = ["192.0.2.53"], ["0"]

        def command(argv):
            if "route" in argv:
                return '[{"dev":"ens1","gateway":"100.67.0.1"}]'
            if "addr" in argv:
                return '[{"addr_info":[{"local":"100.67.1.2","scope":"global"}]}]'
            return "domain_name_servers='" + server[0] + "'"

        def value(path):
            return downs[0] if str(path).endswith("carrier_down_count") else "stable"

        def read():
            output = io.StringIO()
            with contextlib.redirect_stdout(output):
                link.main(settings)
            return json.loads(output.getvalue())

        with patch.object(link, "command", side_effect=command), patch.object(link, "kernel_value", side_effect=value):
            first = read()
            server[0] = "192.0.2.54"
            changed = read()
            self.assertEqual(first["identity"], changed["identity"])
            self.assertNotEqual(first["fingerprint"], changed["fingerprint"])
            # A carrier flap is the attacker-controlled half of a hostile access
            # point: it must not start a new plaintext budget.
            downs[0] = "1"
            self.assertEqual(first["identity"], read()["identity"])

    def test_wifi_uses_original_dhcp_options(self):
        settings = {"ip": "ip", "nmcli": "nmcli", "interfaces": ["wlo1"], "dhcp_interfaces": []}
        calls = []

        def command(argv):
            calls.append(argv)
            if "route" in argv: return '[{"dev":"wlo1"}]'
            if "addr" in argv: return '[]'
            if "DHCP4.OPTION" in argv:
                return ("DHCP4.OPTION[1]: broadcast_address = 192.0.2.255\n"
                        "DHCP4.OPTION[2]: domain_name_servers = 192.0.2.53\n"
                        "DHCP4.OPTION[3]: routers = 192.0.2.1\n")
            return "/org/freedesktop/NetworkManager/ActiveConnection/1"

        with patch.object(link, "command", side_effect=command), contextlib.redirect_stdout(io.StringIO()) as output:
            link.main(settings)
        self.assertEqual(json.loads(output.getvalue())["servers"], ["192.0.2.53"])
        self.assertIn(["nmcli", "-m", "multiline", "-f", "DHCP4.OPTION", "device", "show", "wlo1"], calls)
        self.assertFalse(any("IP4.DNS" in argv for argv in calls))


class NetworkManagerTests(unittest.TestCase):
    def test_new_uplink_uses_managed_dns_without_inheriting_split_dns(self):
        settings = {'interface': 'wlo1', 'discoverUplinks': True, 'excludedInterfaces': ['virbr0', 'tailscale0'],
                    'exceptions': ['approved'], 'nmcli': 'nmcli', 'resolvectl': 'resolvectl',
                    'resolver': '127.0.0.1:1054', 'systemctl': 'systemctl'}
        calls = []

        def run(argv, **kwargs):
            calls.append(argv)
            if 'GENERAL.TYPE' in argv:
                result = 'ethernet' if argv[-1] == 'enusb0' else 'wireguard'
            else:
                result = 'no\nno\n192.0.2.53\n\ncorp\n'
            return subprocess.CompletedProcess(argv, 0, result, '')

        nm_dns.apply(settings, 'enusb0', 'dhcp6-change', 'ordinary', run)
        self.assertTrue(any('modify' in argv for argv in calls))
        self.assertIn(['resolvectl', 'dns', 'enusb0', settings['resolver']], calls)
        self.assertIn(['resolvectl', 'domain', 'enusb0', '~.'], calls)

        calls.clear()
        nm_dns.apply(settings, 'enusb0', 'up', 'approved', run)
        self.assertFalse(any('modify' in argv or 'reapply' in argv or 'systemctl' in argv for argv in calls))
        self.assertIn(['resolvectl', 'domain', 'enusb0', '~.'], calls)
        calls.clear()
        for interface in ('virbr0', 'tailscale0', 'wg0'):
            nm_dns.apply(settings, interface, 'up', 'ordinary', run)
        self.assertEqual(calls, [['nmcli', '-g', 'GENERAL.TYPE', 'device', 'show', 'wg0']])

    def test_revoke_precedes_activation_and_handles_missing_down_uuid(self):
        calls = []
        def run(argv, **kwargs):
            calls.append(argv)
            return subprocess.CompletedProcess(argv, 0, 'yes\nyes\n\n\n\n\n', '')
        settings = {'interface': 'wlo1', 'exceptions': ['approved'], 'nmcli': 'nmcli',
                    'resolvectl': 'resolvectl', 'resolver': '127.0.0.1:1054', 'systemctl': 'systemctl'}
        nm_dns.apply(settings, 'wlo1', 'pre-up', 'approved', run)
        self.assertEqual(calls[0], ['systemctl', 'start', 'dns-split-revoke.service'])
        for action in ('pre-down', 'down'):
            calls.clear()
            nm_dns.apply(settings, 'wlo1', action, '', run)
            self.assertEqual(calls, [['systemctl', 'start', 'dns-split-revoke.service']])

    def test_profile_and_active_link_are_both_constrained(self):
        calls = []

        def run(argv, **_kwargs):
            calls.append(argv)
            return subprocess.CompletedProcess(argv, 0, "no\nno\n192.0.2.53\n\ncorp\n", "")

        settings = {"interface": "wlo1", "exceptions": [], "nmcli": "nmcli",
                    "resolvectl": "resolvectl", "resolver": "127.0.0.1:1054"}
        nm_dns.apply(settings, "wlo1", "up", "test-uuid", run=run)
        modify = next(argv for argv in calls if "modify" in argv)
        self.assertIn("ipv4.ignore-auto-dns", modify)
        self.assertIn("ipv6.ignore-auto-dns", modify)
        self.assertTrue(any("reapply" in argv for argv in calls))
        self.assertIn(["resolvectl", "dns", "wlo1", "127.0.0.1:1054"], calls)
        calls.clear()
        settings["exceptions"] = ["test-uuid"]
        nm_dns.apply(settings, "wlo1", "up", "test-uuid", run=run)
        self.assertFalse(any("modify" in argv for argv in calls))
        self.assertIn(["resolvectl", "dns", "wlo1", "127.0.0.1:1054"], calls)


class DNSPolicyTests(unittest.TestCase):
    context = {'interface': 'wlo1', 'uuid': 'approved', 'connection': '/org/freedesktop/NetworkManager/ActiveConnection/1',
               'ifindex': 7, 'carrier_down_count': 0, 'boot': 'boot', 'epoch': '0'}

    def test_strict_transport_refuses_plaintext_but_preserves_split(self):
        request = {'policy_version': 10, 'monotonic_seconds': 100,
                   'plaintext_until': 10000, 'plaintext': ['192.0.2.53'],
                   'split': {'entries': [{'domain': 'corp.example', 'server': '10.1.2.53'}],
                             'context': self.context, 'observed_at': 100}}
        for mode in ('direct', 'proxy'):
            value = dns_policy.transaction(request, {'mode': mode, 'version': 10}, 101,
                                           self.context, allow_plaintext=False)
            self.assertNotIn('192.0.2.53', value)
            self.assertIn('flush set inet lf_filter dns_plaintext4', value)
            self.assertIn('dns_split4 { "wlo1" . 10.1.2.53 timeout 119s }', value)

    def test_split_dns_preserves_empty_fields_in_both_families(self):
        settings = {"nmcli": "nmcli", "wireless": "wlo1", "split_profiles": ["approved"],
                    'split_cidrs': ['10.0.0.0/8', 'fc00::/7']}
        for output, server in [("10.1.2.53\n\ncorp.example\n\n", "10.1.2.53"),
                               ("\nfd00::53\ncorp.example\n\n", "fd00::53"),
                               ("\nfd00::53\n\ncorp.example\n", "fd00::53"),
                               ("10.1.2.53\n\n\ncorp.example\n", "10.1.2.53"),
                               ("\n\n\n\n", None)]:
            def run(argv, **kwargs):
                return subprocess.CompletedProcess(argv, 0, "approved\n" if "GENERAL.CON-UUID" in argv else output, "")
            with self.subTest(output=output):
                expected = [{"domain": "corp.example", "server": server}] if server else []
                actual = dns_policy.split_dns(settings, run=run, context=lambda: self.context, clock=lambda: 100)
                self.assertEqual(actual['entries'], expected)
                self.assertEqual(actual['observed_at'], 100)

    def test_expiry_generation_and_mode_gate(self):
        request = {"policy_version": 10, "monotonic_seconds": 100,
                   "plaintext_until": 110, "plaintext": ["192.0.2.53"], "split": []}
        direct = {"mode": "direct", "version": 10}
        value = dns_policy.transaction(request, direct, 101)
        self.assertIn("192.0.2.53 timeout 9s", value)
        self.assertNotIn("add element", dns_policy.transaction(request, direct, 111))
        for policy in [{"mode": "proxy", "version": 10}, {"mode": "blocked", "version": 10},
                       {"mode": "direct", "version": 11}]:
            self.assertNotIn("add element", dns_policy.transaction(request, policy, 101))

    def test_split_dns_is_explicit_scoped_and_sanitized(self):
        calls = []
        def run(argv, **kwargs):
            calls.append(argv)
            output = "approved" if "GENERAL.CON-UUID" in argv else "10.1.2.53\n\n~corp.example,~.\n"
            return subprocess.CompletedProcess(argv, 0, output, "")
        settings = {"nmcli": "nmcli", "wireless": "wlo1", "split_profiles": ["approved"],
                    'split_cidrs': ['10.0.0.0/8']}
        entries = dns_policy.split_dns(settings, run=run, context=lambda: self.context, clock=lambda: 100)
        self.assertEqual(entries['entries'], [{"domain": "corp.example", "server": "10.1.2.53"}])
        request = {"policy_version": 10, "monotonic_seconds": 100, "split": entries}
        self.assertIn('dns_split4 { "wlo1" . 10.1.2.53 timeout 119s }',
                      dns_policy.transaction(request, {"mode": "proxy", "version": 10}, 101, self.context))
        with self.assertRaises(ValueError): dns_policy.addresses(["10.1.2.53; flush ruleset"])
        self.assertEqual(dns_policy.domains(["~.", "bad/domain", "~corp.example"]), ["corp.example"])
        settings["split_profiles"] = []
        self.assertEqual(dns_policy.split_dns(settings, run=run)['entries'], [])

    def test_declared_suffixes_own_their_resolver_and_do_not_inherit_ordinary_split(self):
        settings = {"nmcli": "nmcli", "wireless": "wlo1", "split_profiles": ["approved"],
                    "split_cidrs": ["10.0.0.0/8", "fc00::/7"],
                    "private_split": {"private.corp.example": {"profileUuid": "approved", "resolver": "fd00::53"},
                                      "wrong.corp.example": {"profileUuid": "other", "resolver": "10.1.2.53"},
                                      "absent.corp.example": {"profileUuid": "approved", "resolver": "10.1.2.54"},
                                      "invalid.corp.example": {"profileUuid": "approved", "resolver": ":::53"}}}
        output = "10.1.2.53\nfd00::53\ncorp.example,private.corp.example,child.private.corp.example,invalid.corp.example\n"
        def run(argv, **kwargs):
            return subprocess.CompletedProcess(argv, 0, output, "")
        split = dns_policy.split_dns(settings, run=run, context=lambda: self.context, clock=lambda: 100)
        self.assertEqual({entry['domain'] for entry in split['entries']}, {'corp.example'})
        private = [{'domain': 'private.corp.example', 'server': 'fd00::53'}]
        self.assertEqual(split['private_entries'], private)
        rules = dict(mode="proxy", routing_requested="rules", routing_applied="rules", routing_phase="ready")
        for policy, stamp, expected in (
                (dict(mode="direct"), 101, private), (rules, 101, private), (rules, 220, []),
                (dict(rules, routing_requested="proxy-only"), 101, []), (dict(mode="blocked"), 101, [])):
            self.assertEqual(dns_policy.private_entries(split, settings['private_split'], self.context,
                                                       policy, stamp, False), expected)
        policy = dict(rules, policy_version=10)
        request = dict(policy_version=10, monotonic_seconds=101, split=dict(split, entries=[]))
        self.assertIn('dns_split6 { "wlo1" . fd00::53 timeout 119s }',
                      dns_policy.transaction(request, policy, 101, self.context, private=private))

    def test_split_expiry_and_all_connection_identity_fields(self):
        split = {'entries': [{'domain': 'corp.example', 'server': '10.1.2.53'}],
                 'context': self.context, 'observed_at': 100}
        request = {'policy_version': 10, 'monotonic_seconds': 219, 'split': split}
        policy = {'mode': 'proxy', 'version': 10}
        self.assertIn('timeout 1s', dns_policy.transaction(request, policy, 219, self.context))
        for now in (99.9, 220, 221):
            self.assertNotIn('add element', dns_policy.transaction(request, policy, now, self.context))
        for key in self.context:
            other = dict(self.context, **{key: str(self.context[key]) + '-new'})
            with self.subTest(key=key):
                self.assertNotIn('add element', dns_policy.transaction(request, policy, 219, other))
        self.assertNotIn('add element', dns_policy.transaction(request, policy, 219))

    def test_split_profile_read_race_and_public_upstream_refused(self):
        settings = {'nmcli': 'nmcli', 'wireless': 'wlo1', 'split_profiles': ['approved'], 'split_cidrs': ['10.0.0.0/8']}
        def run(argv, **kwargs):
            return subprocess.CompletedProcess(argv, 0, '10.1.2.53\n\ncorp.example\n\n', '')
        sequence = iter([self.context, dict(self.context, epoch='new')])
        with self.assertRaises(ValueError):
            dns_policy.split_dns(settings, run=run, context=lambda: next(sequence))
        def public(argv, **kwargs):
            return subprocess.CompletedProcess(argv, 0, '1.1.1.1\n\ncorp.example\n\n', '')
        with self.assertRaises(ValueError):
            dns_policy.split_dns(settings, run=public, context=lambda: self.context)

    def test_network_context_observes_active_instance_and_kernel_identity(self):
        def run(argv, **kwargs):
            return subprocess.CompletedProcess(argv, 0, 'approved\n/org/freedesktop/NetworkManager/ActiveConnection/1\n', '')
        values = {'split-epoch': '0', 'carrier': '1', 'ifindex': '7', 'carrier_down_count': '0', 'boot_id': 'boot'}
        read = lambda path: values[Path(path).name]
        settings = {'nmcli': 'nmcli', 'wireless': 'wlo1', 'split_profiles': ['approved']}
        self.assertEqual(dns_policy.network_context(settings, run, read), self.context)
        values['carrier'] = '0'
        with self.assertRaises(ValueError): dns_policy.network_context(settings, run, read)

    def test_resolved_race_only_ignores_a_retired_interface(self):
        settings = {"ip": "ip", "resolvectl": "resolvectl", "tun": "Mihomo"}
        for gone, check in ((True, False), (True, True), (False, False)):
            seen = []
            def run(argv, **kwargs):
                if argv[0] == "resolvectl" or (gone and seen):
                    raise subprocess.CalledProcessError(1, argv)
                seen.append(argv)
                return subprocess.CompletedProcess(argv, 0, "Link 6 (Mihomo)", "")
            if gone and not check:
                resolved_policy.reconcile_tun(settings, run=run)
            else:
                with self.assertRaises(subprocess.CalledProcessError):
                    resolved_policy.reconcile_tun(settings, check, run)

    def test_resolved_reconcile_only_managed_tun(self):
        calls = []
        def run(argv, **kwargs):
            calls.append(argv)
            output = "Link 6 (Mihomo): 198.18.0.2" if "dns" in argv else "Link 6 (Mihomo): ~."
            return subprocess.CompletedProcess(argv, 0, output, "")
        settings = {"ip": "ip", "resolvectl": "resolvectl", "tun": "Mihomo"}
        with self.assertRaises(ValueError): resolved_policy.reconcile(settings, check=True, run=run)
        resolved_policy.reconcile(settings, run=run)
        self.assertIn(("resolvectl", "revert", "Mihomo"), calls)
        self.assertTrue(all("tailscale0" not in argv for argv in calls))


class StateTests(unittest.TestCase):
    def path_fixture(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        root = Path(temporary.name)
        boot = '00000000-1111-2222-3333-444444444444'
        snapshot = 'a' * 64
        observed = dict(mode='proxy', policy_version=8, monotonic_seconds=100)
        verification = dict(boot_id=boot, version=8, monotonic_seconds=100, result='degraded',
                            paths=dict(transparent='ready', strict='ready', relay='ready',
                                       dns='ready', dns_client='ready'))
        records = {'proxy-mode/state.json': observed | dict(authorization_lease_seconds=60,
                                                           source_snapshot_required=True),
                   'proxy-mode/heartbeat.json': observed,
                   'proxy-mode/source.json': dict(boot_id=boot, snapshot=snapshot),
                   'proxy-mode/authorization.json': dict(boot_id=boot, policy_version=8, until=160,
                                                         digest=snapshot, authorization_epoch='0'),
                   'netsec/state.json': verification, 'dns-upstream/state.json': observed,
                   'gost-relay/state.json': observed, 'dns-policy/state.json': observed | dict(status='applied')}

        def write(name, value):
            path = root / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps(value))

        for name, value in records.items():
            write(name, value)
        (root / 'proxy-mode/boot-id').write_text(boot)
        return root, records, write

    def test_readiness_uses_path_health_and_allows_independent_recovery(self):
        root, records, write = self.path_fixture()
        verification = records['netsec/state.json']

        def paths():
            result = state.readiness(root, now=101)
            self.assertEqual(result['ready'], result['paths']['full']['ready'])
            return result['paths']

        self.assertTrue(all(path['ready'] for path in paths().values()))
        # Missing guest/infrastructure services and a conditional resolver
        # warning leave these independently observed paths available.
        write('netsec/state.json', verification | dict(paths=verification['paths'] |
              dict(guest_dns='unavailable', guest_relay='unavailable')))
        self.assertTrue(all(path['ready'] for path in paths().values()))

        write('netsec/state.json', verification | dict(paths=verification['paths'] | dict(relay='unavailable')))
        self.assertFalse(paths()['relay']['ready'])
        self.assertFalse(paths()['full']['ready'])
        self.assertTrue(paths()['strict']['ready'])
        self.assertTrue(paths()['transparent']['ready'])
        write('gost-relay/state.json', records['gost-relay/state.json'] | dict(monotonic_seconds=101, listeners_ok=False))
        self.assertFalse(paths()['relay']['ready'])
        write('gost-relay/state.json', records['gost-relay/state.json'] | dict(monotonic_seconds=101, listeners_ok=True))
        self.assertTrue(paths()['relay']['ready'])

        write('dns-upstream/state.json', records['dns-upstream/state.json'] |
              dict(mode='resolver-error', dnssec_probe=None))
        alerts.update(root / 'netsec', 'dns-upstream.service', 'failed')
        self.assertFalse(paths()['dns']['ready'])
        self.assertFalse(paths()['full']['ready'])
        self.assertTrue(all(paths()[path]['ready'] for path in ('relay', 'strict', 'transparent', 'loopback')))
        alerts.update(root / 'netsec', 'dns-upstream.service')
        write('dns-upstream/state.json', records['dns-upstream/state.json'] | dict(monotonic_seconds=101))
        write('netsec/state.json', verification | dict(paths=verification['paths'] |
              dict(dns='unavailable', strict='unavailable')))
        self.assertTrue(paths()['dns']['ready'])
        self.assertFalse(paths()['strict']['ready'])
        self.assertTrue(paths()['transparent']['ready'])
        write('netsec/state.json', verification | dict(paths=verification['paths'] | dict(dns_client='unavailable')))
        self.assertIn('client DNS probe failed', paths()['dns']['reasons'])
        self.assertTrue(paths()['strict']['ready'])

    def test_verified_loopback_survives_expired_but_never_failed_shared_enforcement(self):
        root, records, write = self.path_fixture()
        egress_paths = ('full', 'core', 'transparent', 'relay', 'dns', 'strict')
        for name, change in (
                ('proxy-mode/authorization.json', dict(until=101)),
                ('proxy-mode/authorization.json', dict(authorization_epoch='1')),
                ('proxy-mode/source.json', dict(snapshot='b' * 64)),
                ('proxy-mode/source.json', {})):
            with self.subTest(name=name, change=change):
                write(name, records[name] | change if change else {})
                paths = state.readiness(root, now=101)['paths']
                self.assertTrue(paths['loopback']['ready'])
                for path in egress_paths:
                    self.assertIn('B kernel authorization expired or pending', paths[path]['reasons'])
                write(name, records[name])
        for name, change in (
                ('netsec/state.json', dict(boot_id='old-boot')),
                ('netsec/state.json', dict(version=7)),
                ('netsec/state.json', dict(result='failed')),
                ('proxy-mode/heartbeat.json', dict(policy_version=7))):
            with self.subTest(name=name, change=change):
                write(name, records[name] | change)
                self.assertTrue(all(not path['ready'] for path in state.readiness(root, now=101)['paths'].values()))
                write(name, records[name])
        alerts.update(root / 'netsec', 'nftables-verify', 'mismatch')
        self.assertTrue(all(not path['ready'] for path in state.readiness(root, now=101)['paths'].values()))

    def test_freshness_and_both_modes_require_current_verification(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / 'proxy-mode').mkdir(exist_ok=True)
            (root / 'proxy-mode/boot-id').write_text(Path('/proc/sys/kernel/random/boot_id').read_text())
            def write(path, value):
                target = root / path; target.parent.mkdir(parents=True, exist_ok=True)
                target.write_text(json.dumps(value))
            for mode, dns_mode in [("proxy", "proxy"), ("direct", "dot"), ("direct", "dot-priming")]:
                write("proxy-mode/state.json", {"mode": mode, "policy_version": 10})
                fresh = {"mode": mode, "policy_version": 10, "monotonic_seconds": 100}
                write("proxy-mode/heartbeat.json", fresh)
                write("gost-relay/state.json", fresh)
                write("dns-upstream/state.json", dict(fresh, mode=dns_mode, dnssec_status="secure"))
                write("dns-policy/state.json", dict(fresh, status="applied"))
                write("netsec/state.json", {"result": "ok", "version": 10, "monotonic_seconds": 100,
                                            "boot_id": Path('/proc/sys/kernel/random/boot_id').read_text().strip()})
                self.assertTrue(state.readiness(root, mode, now=101)["ready"])
                write("dns-policy/state.json", dict(fresh, status="suspended"))
                self.assertFalse(state.readiness(root, mode, now=101)["ready"])
                write("dns-policy/state.json", dict(fresh, status="applied"))
                self.assertFalse(state.readiness(root, mode, now=221)["ready"])
                write("netsec/state.json", {"result": "ok", "version": 9})
                self.assertFalse(state.readiness(root, mode, now=101)["ready"])

    def test_bounded_plaintext_window_is_readiness_not_a_blackout(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / 'proxy-mode').mkdir(exist_ok=True)
            (root / 'proxy-mode/boot-id').write_text(Path('/proc/sys/kernel/random/boot_id').read_text())
            def write(path, value):
                target = root / path; target.parent.mkdir(parents=True, exist_ok=True)
                target.write_text(json.dumps(value))
            fresh = {"mode": "direct", "policy_version": 10, "monotonic_seconds": 100}
            write("proxy-mode/state.json", {"mode": "direct", "policy_version": 10})
            write("proxy-mode/heartbeat.json", fresh)
            write("gost-relay/state.json", fresh)
            write("dns-policy/state.json", dict(fresh, status="applied"))
            write("netsec/state.json", {"result": "ok", "version": 10, "monotonic_seconds": 100,
                                        "boot_id": Path('/proc/sys/kernel/random/boot_id').read_text().strip()})
            # A failed verdict inside its budget still answers DNS, so it is not
            # an outage: the encrypted path keeps being retried underneath.
            write("dns-upstream/state.json", dict(fresh, mode="bootstrap-plaintext",
                                                  dnssec_status="validation-error",
                                                  window_until=200))
            result = state.readiness(root, "direct", now=101)
            self.assertTrue(result["ready"], result["reasons"])
            self.assertEqual(result["dns_verdict"], "validation-error")
            # The window itself is still a bound, and expiry is an outage again.
            write("dns-upstream/state.json", dict(fresh, mode="bootstrap-plaintext",
                                                  dnssec_status="validation-error",
                                                  window_until=50))
            self.assertFalse(state.readiness(root, "direct", now=101)["ready"])
            write("dns-upstream/state.json", dict(fresh, mode="degraded-dot-only",
                                                  dnssec_status="unavailable"))
            self.assertFalse(state.readiness(root, "direct", now=101)["ready"])

    def test_verification_requires_same_boot_and_its_own_freshness(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / 'proxy-mode').mkdir(exist_ok=True)
            (root / 'proxy-mode/boot-id').write_text(Path('/proc/sys/kernel/random/boot_id').read_text())
            documents = {"proxy-mode/state.json": {"mode": "proxy", "policy_version": 1},
                         "proxy-mode/heartbeat.json": {"mode": "proxy"},
                         "gost-relay/state.json": {"mode": "proxy"},
                         "dns-upstream/state.json": {"mode": "proxy"},
                         "dns-policy/state.json": {"status": "applied"}}
            for name, value in documents.items():
                value.update(monotonic_seconds=1000, policy_version=1)
                path = root / name; path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(json.dumps(value))
            path = root / "netsec/state.json"; path.parent.mkdir()
            good = {"result": "ok", "version": 1, "monotonic_seconds": 650, "boot_id": "boot"}
            def ready(value):
                path.write_text(json.dumps(value))
                return state.readiness(root, now=1000, boot_id="boot")
            # 350 seconds is older than consumer heartbeats but within a normal
            # verifier cycle (300s + timer accuracy + execution allowance).
            self.assertTrue(ready(good)["ready"])
            for change in ({"monotonic_seconds": None}, {"monotonic_seconds": True},
                           {"monotonic_seconds": "650"}, {"monotonic_seconds": float('nan')},
                           {"monotonic_seconds": float('inf')}, {"monotonic_seconds": 1001},
                           {"monotonic_seconds": 10 ** 1000}, {"monotonic_seconds": -1},
                           {"monotonic_seconds": 579}, {"boot_id": "old-boot"}, {"boot_id": None}):
                with self.subTest(change=change): self.assertFalse(ready(dict(good, **change))["ready"])
            self.assertFalse(ready({"result": "ok", "version": 1, "checked_at": "1970-01-01"})["ready"])
            self.assertNotIn('rules verification belongs to a different boot', ready(dict(good, boot_id=None))['reasons'])
            self.assertIn('rules verification belongs to a different boot', ready(dict(good, boot_id='old-boot'))['reasons'])

    def test_degraded_verification_is_reported_without_blocking_readiness(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / 'proxy-mode').mkdir(exist_ok=True)
            (root / 'proxy-mode/boot-id').write_text('boot')
            fresh = {"mode": "proxy", "policy_version": 1, "monotonic_seconds": 1000}
            documents = {"proxy-mode/state.json": {"mode": "proxy", "policy_version": 1},
                         "proxy-mode/heartbeat.json": fresh,
                         "gost-relay/state.json": fresh,
                         "dns-upstream/state.json": fresh,
                         "dns-policy/state.json": dict(fresh, status="applied")}
            for name, value in documents.items():
                path = root / name
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(json.dumps(value))
            path = root / 'netsec/state.json'
            path.parent.mkdir()
            verified = {"result": "degraded", "version": 1, "monotonic_seconds": 1000, "boot_id": "boot"}
            path.write_text(json.dumps(verified))
            result = state.readiness(root, now=1000, boot_id="boot")
            # The verifier keeps advisories on a warning channel. It is installed
            # and every hard check passed, so it must not read as unverified.
            self.assertTrue(result["ready"], result["reasons"])
            self.assertEqual(result["verification"], "degraded")
            self.assertEqual(result["phase"], "ready")
            for change in ({"result": "unknown"}, {"result": None}, {"result": []},
                           {"result": {}}, {"version": 2},
                           {"boot_id": "old"}, {"monotonic_seconds": 0},
                           {"monotonic_seconds": 1001}):
                with self.subTest(change=change):
                    path.write_text(json.dumps(dict(verified, **change)))
                    self.assertFalse(state.readiness(root, now=1000, boot_id="boot")["ready"])
            path.write_text(json.dumps(dict(verified, result="failed")))
            result = state.readiness(root, now=1000, boot_id="boot")
            self.assertFalse(result["ready"])
            self.assertIn("rules not verified for this generation", result["reasons"])
            # A degraded verdict never clears an alarm owned by another failure.
            (root / "netsec" / "failed").write_text("nftables-verify")
            path.write_text(json.dumps(verified))
            result = state.readiness(root, now=1000, boot_id="boot")
            self.assertFalse(result["ready"])
            self.assertIn("enforcement alarm active", result["reasons"])

    def test_alert_recovery_does_not_clear_another_owner(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / 'proxy-mode').mkdir(exist_ok=True)
            (root / 'proxy-mode/boot-id').write_text(Path('/proc/sys/kernel/random/boot_id').read_text())
            alerts.update(root, "dns-policy.service", "failed")
            alerts.update(root, "nftables.service", "failed")
            alerts.update(root, "nftables-verify", "mismatch")
            alerts.update(root, "nftables-verify")
            self.assertTrue((root / "failed").exists())
            self.assertEqual((root / "failed").read_text().strip(), "nftables.service")
            self.assertEqual((root / "dns-failed").read_text().strip(), "dns-policy.service")
            alerts.update(root, "dns-policy.service")
            self.assertFalse((root / "dns-failed").exists())
            self.assertTrue((root / "failed").exists())
            alerts.update(root, "nftables.service")
            self.assertFalse((root / "failed").exists())


class EventTests(unittest.TestCase):
    def test_only_lease_elements_skip_wake(self):
        self.assertFalse(events.needs_wake('flush set inet lf_filter b_authorization'))
        self.assertFalse(events.needs_wake('add element inet lf_filter b_authorization { ipv4 timeout 30s }'))
        self.assertTrue(events.needs_wake('delete set inet lf_filter b_authorization'))
        for name in ('trial4', 'trial6', 'preview4', 'preview6'):
            self.assertFalse(events.needs_wake(f'add element inet lf_routing {name} {{ fixture }}'))
            self.assertFalse(events.needs_wake(f'delete element inet lf_routing {name} {{ fixture }}'))
            self.assertTrue(events.needs_wake(f'delete set inet lf_routing {name}'))
        for name in ('exit_probe4', 'exit_probe6', 'recovery_probe4', 'recovery_probe6'):
            self.assertFalse(events.needs_wake(f'add element inet lf_filter {name} {{ fixture }}'))
            self.assertFalse(events.needs_wake(f'delete element inet lf_filter {name} {{ fixture }}'))
            self.assertFalse(events.needs_wake(f'flush set inet lf_filter {name}'))
            self.assertTrue(events.needs_wake(f'delete set inet lf_filter {name}'))
        for name in ("dns_plaintext4", "dns_split4", "dns_split6"):
            for operation in ("add", "delete"):
                self.assertFalse(events.needs_wake(f"{operation} element inet lf_filter {name} {{ 192.0.2.53 timeout 2m }}"))
            self.assertTrue(events.needs_wake(f"delete set inet lf_filter {name}"))
            self.assertTrue(events.needs_wake(f"add set inet lf_filter {name} {{ type ipv4_addr; }}"))
            # The revoke path flushes without elements; that is drift, not a
            # renewal, so supervision must still wake for it.
            self.assertTrue(events.needs_wake(f"flush set inet lf_filter {name}"))
        for line in ("delete rule inet lf_filter lf_blocked_guard handle 12",
                     "add rule inet lf_filter lf_dns_guard counter drop",
                     "add element inet lf_filter unrelated { 192.0.2.53 }",
                     "add rule inet mihomo output counter accept"):
            self.assertTrue(events.needs_wake(line))
        self.assertFalse(events.needs_wake("add rule inet libvirt_network input accept"))
        self.assertFalse(events.needs_wake('add element arp lf_arp enforce { "ens1" }'))
        self.assertFalse(events.needs_wake("flush set arp lf_arp bindings"))
        self.assertTrue(events.needs_wake("delete table arp lf_arp"))


class SleepTests(unittest.TestCase):
    def test_failed_revoke_retries_without_early_regrant(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / "dns-policy").mkdir()
            (root / "proxy-mode").mkdir()
            settings = {"nft": "nft", "systemctl": "systemctl"}
            failed, sleep_state, calls = [True], ["inactive"], []
            def run(argv, **kwargs):
                calls.append(argv)
                if argv[0] == "systemctl":
                    return subprocess.CompletedProcess(argv, 0, sleep_state[0] + "\n", "")
                if failed[0]:
                    raise subprocess.CalledProcessError(1, argv)
                self.assertNotIn("add element", kwargs["input"])
                return subprocess.CompletedProcess(argv, 0, "", "")
            marker = root / "dns-policy/sleeping"
            with self.assertRaises(subprocess.CalledProcessError):
                dns_sleep.transition(settings, "before", root, run)
            self.assertTrue(marker.exists())
            failed[0] = False
            for sleep_state[0] in ("activating", "active", "deactivating"):
                before = len(calls)
                with self.assertRaises(RuntimeError): dns_sleep.transition(settings, "resume", root, run)
                self.assertEqual(len(calls), before + 1)
                self.assertTrue(marker.exists())
            sleep_state[0] = "inactive"
            failed[0] = True
            with self.assertRaises(subprocess.CalledProcessError):
                dns_sleep.transition(settings, "resume", root, run)
            self.assertTrue(marker.exists())
            failed[0] = False
            dns_sleep.transition(settings, "resume", root, run)
            self.assertFalse(marker.exists())
            self.assertEqual(json.loads((root / "dns-policy/state.json").read_text())["status"], "revoked")


def policy_document():
    return {"nftables": [
        {"table": {"family": "inet", "name": "lf_filter"}},
        {"chain": {"family": "inet", "table": "lf_filter", "name": "input", "hook": "input", "prio": 0, "policy": "drop"}},
        {"chain": {"family": "inet", "table": "lf_filter", "name": "lf_blocked_guard", "hook": "output", "prio": -197}},
        {"rule": {"family": "inet", "table": "lf_filter", "chain": "input", "expr": [{"accept": None}]}},
        {"rule": {"family": "inet", "table": "lf_filter", "chain": "input", "expr": [{"drop": None}]}},
    ]}


class RulesTests(unittest.TestCase):
    def test_flush_folding_and_first_rule_difference_are_explicit(self):
        static = policy_document()
        chain = {'family': 'inet', 'table': 'lf_filter', 'name': 'lf_strict_reply_guard'}
        rule = {'family': 'inet', 'table': 'lf_filter', 'chain': chain['name'], 'expr': [{'drop': None}]}
        static['nftables'] += [{'chain': chain}, {'rule': rule}]
        echoed = copy.deepcopy(static)
        replacement = dict(rule, expr=[{'accept': None}])
        echoed['nftables'].append({'rule': replacement})
        with tempfile.TemporaryDirectory() as directory:
            fragment, output = Path(directory) / 'mode.nft', Path(directory) / 'expected.json'
            fragment.write_text('flush chain inet lf_filter lf_strict_reply_guard\n')
            rules.fold_mode(static, echoed, fragment, output)
            expected = json.loads(output.read_text())
            actual = copy.deepcopy(static)
            actual['nftables'][-1] = {'rule': replacement}
            rules.compare(expected, actual)
            actual['nftables'][-1] = {'rule': rule}
            with self.assertRaisesRegex(ValueError, r'lf_strict_reply_guard rule\[0\].*expected=.*actual='):
                rules.compare(expected, actual)

    def test_conntrack_protocol_echo_and_live_forms_are_equivalent(self):
        def match(value):
            return {"match": {"op": "==", "left": {"ct": {"key": "protocol"}}, "right": value}}
        self.assertEqual(rules.normalize(match("tcp")), rules.normalize(match(6)))
        self.assertEqual(rules.normalize(match("udp")), rules.normalize(match(17)))
        self.assertNotEqual(rules.normalize(match("tcp")), rules.normalize(match(17)))

    def test_split_lease_tuple_keeps_interface_and_timeout_validation(self):
        definition = {'name': 'dns_split4', 'type': ['ifname', 'ipv4_addr'], 'flags': ['timeout'], 'timeout': 120000}
        element = {'elem': {'val': {'concat': ['wlo1', '10.1.2.53']}, 'timeout': 1000, 'expires': 500}}
        self.assertEqual(rules.lease_set(dict(definition, elem=[element])), definition)
        for value in ('10.1.2.53', {'concat': ['', '10.1.2.53']}, {'concat': ['wlo1', 'fd00::53']}):
            invalid = copy.deepcopy(element)
            invalid['elem']['val'] = value
            with self.assertRaises(ValueError): rules.lease_set(dict(definition, elem=[invalid]))

    def test_blocked_diagnostics_accept_only_bounded_transport_tuples(self):
        definition = dict(name='recovery_probe4', timeout=24000, size=512)
        transport = ['wlo1', '8.8.8.8', 'tcp', 443]
        def check(parts, timeout=24000):
            return rules.lease_set(dict(definition, elem=[dict(elem=dict(val=dict(concat=parts), timeout=timeout))]))
        self.assertEqual(check(transport), definition)
        for index, value in enumerate(('', '::1', 'icmp', 0)):
            invalid = list(transport)
            invalid[index] = value
            with self.assertRaises(ValueError):
                check(invalid)
        with self.assertRaises(ValueError):
            check(transport, 24001)

    def test_only_bounded_dns_lease_elements_are_ignored(self):
        expected, actual = policy_document(), policy_document()
        definition = {"family": "inet", "table": "lf_filter", "name": "dns_plaintext4",
                      "type": "ipv4_addr", "flags": ["timeout"], "timeout": 120000}
        expected["nftables"].append({"set": definition})
        live = copy.deepcopy(definition)
        live["elem"] = [{"elem": {"val": "192.0.2.53", "timeout": 2000, "expires": 1000}}]
        actual["nftables"].append({"set": live})
        rules.compare(expected, actual)
        del live["elem"][0]["elem"]["timeout"]
        rules.compare(expected, actual)
        live["elem"][0]["elem"]["timeout"] = 121000
        with self.assertRaises(ValueError): rules.compare(expected, actual)
        live["elem"][0]["elem"]["timeout"] = 2000
        live["policy"] = "accept"
        with self.assertRaises(ValueError): rules.compare(expected, actual)

    def test_live_set_element_count_is_not_policy(self):
        expected, actual = policy_document(), policy_document()
        definition = {"family": "inet", "table": "lf_filter", "name": "magic_dns_link",
                      "type": "iface_index", "flags": ["timeout"], "timeout": 135, "size": 1}
        expected["nftables"].append({"set": definition})
        live = dict(definition, count=1)
        live["elem"] = [{"elem": {"val": "eth0", "timeout": 135000, "expires": 1000}}]
        actual["nftables"].append({"set": live})
        rules.compare(expected, actual)

    def test_authorization_lease_keeps_family_and_lifetime_bounds(self):
        definition = {"family": "inet", "table": "lf_filter", "name": "b_authorization",
                      "type": "nf_proto", "flags": ["timeout"], "timeout": 120000, "size": 2}
        element = {'elem': {'val': 'ipv4', 'timeout': 30000, 'expires': 20000}}
        self.assertEqual(rules.lease_set(dict(definition, elem=[element])), definition)
        for changes in ({'val': 'inet'}, {'timeout': 121000}, {'expires': 31000}, {'timeout': 0}):
            invalid = copy.deepcopy(element)
            invalid['elem'].update(changes)
            with self.assertRaises(ValueError): rules.lease_set(dict(definition, elem=[invalid]))

    def test_static_comparison_keeps_hook_policy_and_order(self):
        expected = policy_document()
        for mutate in (lambda d: d["nftables"][1]["chain"].update(policy="accept"),
                       lambda d: d["nftables"][2]["chain"].update(prio=0),
                       lambda d: d["nftables"].reverse()):
            actual = copy.deepcopy(expected)
            mutate(actual)
            with self.assertRaises(ValueError):
                rules.compare(expected, actual, static=True)

    def test_only_dynamic_rule_bodies_are_ignored(self):
        expected, actual = policy_document(), policy_document()
        actual["nftables"].append({"rule": {"family": "inet", "table": "lf_filter", "chain": "lf_blocked_guard", "expr": [{"drop": None}]}})
        rules.compare(expected, actual, static=True)
        with self.assertRaises(ValueError): rules.compare(expected, actual)
        actual["nftables"].append({"table": {"family": "inet", "name": "lf_bootstrap"}})
        with self.assertRaises(ValueError): rules.compare(expected, actual, static=True)

    def test_window_shares_static_definitions_and_checks_each_live_lease(self):
        direct = policy_document()
        proxy = copy.deepcopy(direct)
        blocked = copy.deepcopy(direct)
        proxy["nftables"] += [{"table": {"family": "ip", "name": "lf_proxymode_nat"}},
                              {"rule": {"family": "ip", "table": "lf_proxymode_nat", "chain": "output",
                                        "expr": [{"redirect": {"port": 33333}}]}}]
        blocked["nftables"].append({"rule": {"family": "inet", "table": "lf_filter", "chain": "lf_blocked_guard",
                                             "expr": [{"drop": None}]}})
        lease = {"family": "inet", "table": "lf_filter", "name": "b_authorization", "type": "nf_proto",
                 "timeout": 60000}
        for document in (direct, proxy, blocked):
            document["nftables"].append({"set": lease})
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            for mode, document in (("direct", direct), ("proxy", proxy), ("blocked", blocked)):
                (root / (mode + ".json")).write_text(json.dumps(document))
            expected = rules.prepare_window(root)
        self.assertNotIn("static", expected["proxy"])
        self.assertNotIn("static", expected["blocked"])
        proxy = copy.deepcopy(proxy)
        proxy["nftables"][-1]["set"]["elem"] = [
            {"elem": {"val": "ipv4", "timeout": 60000, "expires": 600}}]
        with patch.object(rules, "policy", wraps=rules.policy) as normalize:
            self.assertEqual(rules.window_matches(expected, proxy, 33333), ["proxy", "static", "active"])
            normalize.assert_called_once_with(proxy)
        self.assertEqual(rules.window_matches(expected, blocked, 33333), ["blocked", "static", "active"])
        self.assertEqual(rules.window_matches(expected, direct, 33333), ["direct", "static"])
        proxy["nftables"][-1]["set"]["elem"][0]["elem"]["expires"] = 60001
        with self.assertRaisesRegex(ValueError, "unbounded authorization lease"):
            rules.window_matches(expected, proxy, 33333)


class SupervisorTests(unittest.TestCase):
    def test_pending_fetch_runs_scheduler_only_after_unlocking_policy(self):
        with tempfile.TemporaryDirectory() as temporary:
            directory = Path(temporary)
            pending = directory / 'source-refresh-pending'
            pending.write_text('1')
            body = shell_function('sync_pass', controlled_sources=True).replace(
                '/run/proxy-mode/source-', str(directory / 'source-'))
            script = self.setup_shell(directory) + body + '''
requests=0; locked=0
lock_state() { locked=1; }; unlock_state() { locked=0; }
source_schedule() {
 [ "$locked" = 0 ] || exit 91
 [ "$#" = 0 ] || exit 92
 requests=$((requests+1))
 rm -f source-refresh-pending
}
SYSTEMCTL=false
sync_pass
[ "$requests" = 1 ] || exit 93
sync_pass
[ "$requests" = 1 ]
'''
            self.run_shell(script, directory)

    def test_desktop_on_uses_the_same_startup_recovery_as_on(self):
        branch = re.search(r'elif \[ "\$1" = on \] \|\| \[ "\$1" = desktop-on \]; then\n(.*?)\n          else\n', SOURCE, re.S)
        self.assertIsNotNone(branch)
        self.assertIn('explicit_start=1', branch.group(1))
        self.assertNotIn('if [ "$1" = on ]', branch.group(1))

    def test_activate_proxy_refuses_direct_intent(self):
        branch = re.search(r'^      --request-proxy\|--request-direct[^\n]*\)\n(.*?)^        ;;', SOURCE, re.M | re.S)
        self.assertIsNotNone(branch)
        with tempfile.TemporaryDirectory() as temporary:
            directory = Path(temporary)
            body = branch.group(1).replace('/run/proxy-mode', str(directory)).replace("''${", "${")
            body = re.sub(r"\$\{lib\.optionalString config\.my\.proxy\.runtimeRouting ''\n.*?^\s*''\}",
                          '', body, flags=re.M | re.S)
            (directory / 'intent').write_text('direct\n')
            template = '''
set -e
INTENT=%(intent)r
atomic_write() { printf '%%s\\n' "$2" > "$1"; }
read_intent() { cat "$INTENT"; }
set -- --activate-proxy
'''
            script = self.setup_shell(directory) + template % {'intent': str(directory / 'intent')} + body
            result = subprocess.run(["bash", "-c", script], cwd=directory, text=True, capture_output=True)
            self.assertNotEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertEqual((directory / 'intent').read_text().strip(), 'direct')
            self.assertEqual((directory / 'status').read_text().strip(), 'proxy')

    def test_internal_proxy_intent_guard_never_enqueues_an_update(self):
        branch = re.search(r'^      --request-proxy\|--request-direct[^\n]*\)\n(.*?)^        ;;', SOURCE, re.M | re.S)
        self.assertIsNotNone(branch)
        with tempfile.TemporaryDirectory() as temporary:
            directory = Path(temporary)
            body = branch.group(1).replace('/run/proxy-mode', str(directory)).replace("''${", "${")
            body = re.sub(r"\$\{lib\.optionalString config\.my\.proxy\.runtimeRouting ''\n.*?^\s*''\}",
                          '', body, flags=re.M | re.S)
            script = self.setup_shell(directory) + f'''
set -e
INTENT={str(directory / 'intent')!r}
atomic_write() {{ printf '%s\\n' "$2" > "$1"; }}
set -- --request-proxy
''' + body
            self.run_shell(script, directory)
            self.assertEqual((directory / 'intent').read_text().strip(), 'proxy')
            self.assertEqual((directory / 'status').read_text().strip(), 'blocked')
            self.assertFalse((directory / 'source-refresh-pending').exists())

    def run_shell(self, script, directory):
        result = subprocess.run(["bash", "-c", script], cwd=directory, text=True, capture_output=True)
        self.assertEqual(result.returncode, 0, result.stderr + result.stdout)
        return result.stdout

    def setup_shell(self, directory):
        for name, value in {"status": "proxy", "reason": "", "version": "10", "rules": "rules"}.items():
            (directory / name).write_text(value + "\n")
        return shell_function('health_clock') + '\n' + shell_function('decision_current') + f'''
STATUS={str(directory / 'status')!r}; REASON={str(directory / 'reason')!r}; VERSION={str(directory / 'version')!r}
MARKER={str(directory / 'marker')!r}; RULES={str(directory / 'rules')!r}
CAT=cat; IS_MIHOMO_ON=true; CORE_ROUTES=true; REQUIRE_TUN=1; static_ok=1; installed=proxy
obs_fails=0; fails=0; changed=0; woken=0; verifies=0; applies=0; full_repairs=0; snapshots=0
last_full_repair=-30
lock_state() {{ :; }}; unlock_state() {{ :; }}
read_intent() {{ echo proxy; }}; read_version() {{ cat "$VERSION"; }}
core_stamp() {{ echo 123; }}; rules_present() {{ return 0; }}
authorization_epoch() {{ echo 0; }}; routing_stamp() {{ :; }}; proof_context_current() {{ return 0; }}
tun_ready() {{ return 0; }}; mode_direct() {{ return 1; }}
forget_snapshot() {{ snapshots=$((snapshots+1)); }}; loud() {{ :; }}; log() {{ :; }}
request_verify() {{ verifies=$((verifies+1)); }}; request_wake() {{ :; }}
safety_mode() {{ echo blocked; }}
static_matches() {{ [ "$static_ok" = 1 ]; }}
matches() {{ [ "$static_ok" = 1 ] && [ "$installed" = "$1" ]; }}
load_complete() {{ full_repairs=$((full_repairs+1)); static_ok=1; installed="$1"; }}
publish_state() {{
 if [ "${{1:-policy}}" = policy ]; then echo "$(( $(read_version) + 1 ))" > "$VERSION"; request_verify; fi
 echo "$mode" > "$STATUS"; echo "$reason" > "$REASON"
}}
rules_on_proxy() {{ applies=$((applies+1)); installed=proxy; }}
rules_on_blocked() {{ installed=blocked; }}
health_ok() {{ return 0; }}
'''

    def supervised_shell(self, directory):
        functions = ('authorization_epoch', 'routing_stamp', 'proof_context_current', 'stop_health',
                     'watch_health', 'health_ok', 'publish_health', 'sync_pass')
        body = '\n'.join(map(shell_function, functions)).replace('/run/proxy-mode/', str(directory) + '/')
        body = body.replace('/run/dns-policy/sleeping', str(directory / 'sleeping'))
        body = body.replace('${pkgs.coreutils}/bin/date', 'date')
        return self.setup_shell(directory) + body + '''
JQ=jq; SLEEP=sleep; FLOCK=false; ROUTING=true
SETSID=setsid; HEALTH=bash; HEALTH_SCRIPT=probe; HEALTH_SETTINGS=fixture
TIMEOUT=fast_probe
fast_probe() { echo '{"reason":""}'; }
AUTHORIZATION_ENABLED=1; AUTHORIZATION=grant; grants=0
grant() { grants=$((grants+1)); }
read_intent() { cat intent; }; core_stamp() { cat core; }
seed() {
  echo fixture-boot > boot-id
  echo proxy > intent
  echo 123 > core
  echo 10 > version
  echo 6 > authorization-epoch
  echo fixture-snapshot > config-digest
  cp config-digest authorized-config
  echo '{"boot_id":"fixture-boot","routing_requested":"proxy-only","routing_epoch":7,"routing_policy_digest":"policy","egress_requested":"first","egress_epoch":3}' > routing.json
  rm -f sleeping
}
seed
'''

    def test_only_fresh_checks_skip_the_first_watchdog_pass(self):
        with tempfile.TemporaryDirectory() as temporary:
            directory = Path(temporary)
            script = self.supervised_shell(directory) + '''
clock=1000
health_clock() { health_tick=$clock; }
lock_state() { locked=1; }; unlock_state() { locked=0; }
tun_ready() { printf '%s' "$locked" >> tun-checks; }
fast_probe() { echo fast >> fast-checks; echo '{"reason":"direct-mode"}'; }
cat > probe <<'PROBE'
[ "$2" = --report-initial ] || exit 1
echo checked >&3
sleep .05
echo '{"ok":true,"reason":"","duration_ms":50}'
PROBE
sync_pass
[ "$grants" = 1 ] && [ "$(cat tun-checks)" = 01 ] && [ ! -e fast-checks ] || exit 1
cp health.json previous-health.json
# An inconclusive initial TUN observation requires a retry. Even a
# successful full probe cannot replace the proof under observer loss.
NFT=true
grant() { [ "$1" = --existing-observer-lease ] && [ "$2" = 10 ] && [ "$locked" = 1 ]; }
tun_ready() { printf '%s' "$locked" >> tun-checks; return 2; }
: > tun-checks
sync_pass
[ "$(cat tun-checks)" = 001 ] && [ "$mode" = proxy ] && [ "$reason" = observer-unavailable ] || exit 2
cmp -s previous-health.json health.json || exit 3
tun_ready() { printf '%s' "$locked" >> tun-checks; }
mode_direct() { clock=1100; return 1; }
: > tun-checks
cat > probe <<'PROBE'
echo "$$" > pid
exec sleep 3
PROBE
sync_pass
[ "$(cat tun-checks)" = 00 ] && [ "$(cat fast-checks)" = fast ] || exit 4
[ "$mode" = blocked ] && [ "$reason" = direct-mode ] && ! kill -0 "$(cat pid)" 2>/dev/null || exit 5
[ "$grants" = 1 ] && cmp -s previous-health.json health.json
'''
            self.run_shell(script, directory)

    def test_watchdog_interrupts_slow_data_paths_after_initial_notice(self):
        with tempfile.TemporaryDirectory() as temporary:
            directory = Path(temporary)
            script = self.supervised_shell(directory) + '''
health_clock() { health_tick=$((1000 + ticks * 100)); }
cat > probe <<'PROBE'
echo "$$" > pid
echo checked >&3
exec 3>&-
exec sleep 3
PROBE
SLEEP=advance
advance() {
  if [ "$1" = 0.2 ]; then
    ticks=$((ticks+1))
    case "$change" in
      epoch) echo 7 > authorization-epoch ;;
      sleeping) touch sleeping ;;
      off) echo direct > intent ;;
      core) IS_MIHOMO_ON=false ;;
    esac
  fi
  sleep 0.02
}
tun_ready() { [ "$ticks" = 0 ] || [ "$change" != no-tun ]; }
fast_probe() {
  [ "$ticks" = 1 ] && [ "$1" = 2 ] && [ "$5" = --fast ] || exit 1
  printf '{"reason":"%s"}' "$change"
}
for change in direct-mode config no-tun core epoch sleeping off; do
  seed
  echo proxy > status; installed=proxy; IS_MIHOMO_ON=true
  ticks=0; changed=0
  sync_pass
  [ "$ticks" = 1 ] && ! kill -0 "$(cat pid)" 2>/dev/null || exit 1
  [ "$grants" = 0 ] && [ ! -e health.json ] && [ ! -e "health.$$.json" ] || exit 2
  case "$change" in
    epoch|sleeping|off) [ "$changed" = 1 ] && [ "$health_gate" = interrupted ] || exit 3 ;;
    core) [ "$mode" = blocked ] && [ "$reason" = core-gone ] || exit 4 ;;
    *) [ "$mode" = blocked ] && [ "$reason" = "$change" ] || exit 5 ;;
  esac
done
'''
            self.run_shell(script, directory)

    def test_probe_survives_ordinary_wakes_and_discards_changed_authority(self):
        with tempfile.TemporaryDirectory() as temporary:
            directory = Path(temporary)
            script = self.supervised_shell(directory) + '''
trap 'woken=1' WINCH
cat > probe <<'PROBE'
for round in 1 2 3 4 5; do kill -WINCH "$PPID"; sleep .04; done
echo '{"ok":true,"reason":"","duration_ms":200}'
PROBE
sync_pass
[ "$woken" = 1 ] && [ "$grants" = 1 ] || exit 1
jq -e '.boot_id == "fixture-boot" and .policy_version == 10 and .authorization_epoch == "6" and .core_stamp == "123" and .digest == "fixture-snapshot"' health.json || exit 2
cp health.json previous-health.json
lock_state() { locked=1; }; unlock_state() { locked=0; }
tun_ready() { [ "$locked" = 0 ]; }
sync_pass
[ "$grants" = 1 ] && [ "$mode" = blocked ] && [ "$reason" = no-tun ] && cmp -s health.json previous-health.json || exit 3
tun_ready() { return 0; }
echo proxy > status; installed=proxy
health_ok() {
  health_attempted=1
  health_pending="$PWD/stale-proof.json"
  echo '{"ok":true,"duration_ms":1}' > "$health_pending"
  case "$change" in
    boot) echo another-boot > boot-id ;;
    off) echo direct > intent ;;
    core) echo 124 > core ;;
    version) echo 11 > version ;;
    epoch) echo 7 > authorization-epoch ;;
    digest) echo new-snapshot > config-digest ;;
    authority) echo new-snapshot > authorized-config ;;
    route) jq '.routing_epoch += 1' routing.json > changed.json; mv changed.json routing.json ;;
    egress) jq '.egress_requested = "second"' routing.json > changed.json; mv changed.json routing.json ;;
    sleeping) touch sleeping ;;
  esac
}
for change in boot off core version epoch digest authority route egress sleeping; do
  seed
  sync_pass
  [ "$grants" = 1 ] && [ ! -e stale-proof.json ] && cmp -s health.json previous-health.json || exit 4
done
'''
            self.run_shell(script, directory)

    def test_failed_tun_check_blocks_before_health_and_before_commit(self):
        with tempfile.TemporaryDirectory() as temporary:
            directory = Path(temporary)
            script = self.setup_shell(directory) + shell_function("sync_pass") + '''
tun_ready() { return 1; }
health_ok() { exit 99; }
sync_pass
[ "$mode" = blocked ] && [ "$reason" = no-tun ] && [ "$installed" = blocked ] || exit 1
tun_good=1
tun_ready() { [ "$tun_good" = 1 ]; }
health_ok() { tun_good=0; return 0; }
sync_pass
[ "$mode" = blocked ] && [ "$installed" = blocked ] && [ "$reason" = no-tun ]
'''
            self.run_shell(script, directory)

    def test_arp_binding_required_before_health_and_unchanged_at_commit(self):
        with tempfile.TemporaryDirectory() as temporary:
            directory = Path(temporary)
            script = self.setup_shell(directory) + shell_function("sync_pass") + '''
ARP_SYNC=arp_sync
arp_sync() { [ "$arp_token" != invalid ] && echo "$arp_token"; }
AUTHORIZATION_ENABLED=1
AUTHORIZATION=authorize
authorize() { grants=$((grants+1)); }
grants=0; arp_token=invalid
health_ok() { exit 99; }
sync_pass
[ "$mode" = blocked ] && [ "$reason" = arp-binding ] && [ "$grants" = 0 ] || exit 1
arp_token=before
health_ok() { arp_token=after; return 0; }
sync_pass
[ "$mode" = blocked ] && [ "$reason" = arp-binding ] && [ "$grants" = 0 ] || exit 1
health_ok() { return 0; }
sync_pass
[ "$mode" = proxy ] && [ "$grants" = 1 ]
'''
            self.run_shell(script, directory)

    def test_observer_outage_keeps_only_an_existing_lease(self):
        with tempfile.TemporaryDirectory() as temporary:
            directory = Path(temporary)
            script = self.setup_shell(directory) + shell_function("sync_pass") + '''
AUTHORIZATION_ENABLED=1; AUTHORIZATION=authorize
NFT=true; grants=0; lease_ok=1; tun_status_for_test=2
tun_ready() { return "$tun_status_for_test"; }
authorize() {
  if [ "$1" = --existing-observer-lease ]; then
    [ "$lease_ok" = 1 ] && [ "$2" = 10 ]
  else
    grants=$((grants+1))
  fi
}
health_ok() { health_gate=observer-unavailable; return 1; }
sync_pass
[ "$mode" = proxy ] && [ "$reason" = observer-unavailable ] && [ "$changed" = 1 ] || exit 1
[ "$grants" = 0 ] && [ "$applies" = 0 ] && [ "$(read_version)" = 10 ] || exit 2
tun_status_for_test=0
health_ok() { tun_status_for_test=2; return 0; }
sync_pass
[ "$mode" = proxy ] && [ "$grants" = 0 ] && [ "$applies" = 0 ] || exit 3
lease_ok=0
sync_pass
[ "$mode" = blocked ] && [ "$installed" = blocked ] && [ "$reason" = authorization-expired ] || exit 4
lease_ok=1
sync_pass
[ "$mode" = blocked ] && [ "$grants" = 0 ] && [ "$applies" = 0 ] || exit 5
tun_status_for_test=0
health_ok() { return 0; }
sync_pass
[ "$mode" = proxy ] && [ "$grants" = 1 ] && [ "$applies" = 1 ]
'''
            self.run_shell(script, directory)

    def test_host_route_install_failure_never_promotes_namespace_core(self):
        with tempfile.TemporaryDirectory() as temporary:
            directory = Path(temporary)
            script = self.setup_shell(directory) + shell_function('sync_pass') + '''
CORE_ROUTES=false
health_ok() { exit 99; }
sync_pass
[ "$mode" = blocked ] && [ "$reason" = no-tun ] && [ "$installed" = blocked ]
'''
            self.run_shell(script, directory)

    def test_reason_only_changes_do_not_invalidate_verification(self):
        with tempfile.TemporaryDirectory() as temporary:
            directory = Path(temporary)
            script = self.setup_shell(directory) + shell_function("sync_pass") + '''
health_ok() { health_gate=obs; return 1; }
sync_pass
health_ok() { return 0; }
sync_pass
[ "$(read_version)" = 10 ] && [ "$verifies" = 0 ] && [ "$reason" = "" ] && [ "$snapshots" -ge 4 ]
'''
            self.run_shell(script, directory)

    def test_network_failure_is_rechecked_promptly_and_success_resets_the_count(self):
        with tempfile.TemporaryDirectory() as temporary:
            directory = Path(temporary)
            script = self.setup_shell(directory) + shell_function("sync_pass") + '''
health_ok() { health_gate=obs; return 1; }
sync_pass
[ "$mode" = proxy ] && [ "$reason" = obs:1/3 ] && [ "$changed" = 1 ] || exit 1
[ "$(read_version)" = 10 ] || exit 2
health_ok() { return 0; }
sync_pass
[ "$mode" = proxy ] && [ "$reason" = "" ] && [ "$obs_fails" = 0 ] || exit 3
health_ok() { health_gate=obs; return 1; }
sync_pass
[ "$mode" = proxy ] && [ "$reason" = obs:1/3 ] || exit 4
sync_pass
[ "$mode" = proxy ] && [ "$reason" = obs:2/3 ] || exit 5
sync_pass
[ "$mode" = blocked ] && [ "$installed" = blocked ] && [ "$reason" = obs:3/3 ] || exit 6
[ "$(read_version)" = 11 ] || exit 7
health_ok() { return 0; }
sync_pass
[ "$mode" = proxy ] && [ "$reason" = "" ] && [ "$(read_version)" = 12 ]
'''
            self.run_shell(script, directory)

    def test_network_failure_cannot_promote_blocked_mode(self):
        with tempfile.TemporaryDirectory() as temporary:
            directory = Path(temporary)
            script = self.setup_shell(directory) + shell_function("sync_pass") + '''
echo blocked > "$STATUS"; installed=blocked
health_ok() { health_gate=obs; return 1; }
sync_pass
[ "$mode" = blocked ] && [ "$installed" = blocked ] && [ "$applies" = 0 ]
'''
            self.run_shell(script, directory)

    def test_confirmed_risks_cut_immediately_despite_network_failure_grace(self):
        for layer in ("config", "route", "tun", "direct-mode", "core-gone"):
            with self.subTest(layer=layer), tempfile.TemporaryDirectory() as temporary:
                directory = Path(temporary)
                script = self.setup_shell(directory) + shell_function("sync_pass") + "\n"
                script += "health_ok() { health_gate=obs; return 1; }; sync_pass\n"
                if layer == "direct-mode":
                    script += "mode_direct() { return 0; }\n"
                elif layer == "core-gone":
                    script += "IS_MIHOMO_ON=false\n"
                else:
                    script += f"health_ok() {{ health_gate={layer}; return 1; }}\n"
                script += f'sync_pass\n[ "$mode" = blocked ] && [ "$installed" = blocked ] && [ "$reason" = {layer} ]\n'
                self.run_shell(script, directory)

    def test_static_drift_is_fully_repaired(self):
        with tempfile.TemporaryDirectory() as temporary:
            directory = Path(temporary)
            script = self.setup_shell(directory) + shell_function("sync_pass") + '''
static_ok=0
sync_pass
[ "$full_repairs" = 1 ] && [ "$mode" = proxy ] && [ "$pass_verified" = 1 ] && [ "$applies" = 1 ]
'''
            self.run_shell(script, directory)

    def test_failed_full_repair_cannot_claim_proxy(self):
        with tempfile.TemporaryDirectory() as temporary:
            directory = Path(temporary)
            script = self.setup_shell(directory) + shell_function("sync_pass") + '''
static_ok=0
load_complete() { return 1; }
if sync_pass; then exit 1; fi
[ "$mode" = unenforced ] && [ "$verifies" = 1 ] && [ "$applies" = 0 ]
'''
            self.run_shell(script, directory)

    def test_failed_prearm_stops_before_health_probes(self):
        with tempfile.TemporaryDirectory() as temporary:
            directory = Path(temporary)
            script = self.setup_shell(directory) + shell_function("sync_pass") + '''
rules_present() { return 1; }
load_complete() { [ "$1" = blocked ] || exit 91; return 1; }
health_ok() { exit 92; }
if sync_pass; then exit 1; fi
[ "$mode" = unenforced ] && [ "$reason" = policy-repair-failed ] && [ "$verifies" = 1 ]
'''
            self.run_shell(script, directory)

    def test_mismatched_mode_and_failed_lease_fallback_are_not_published(self):
        for authorization in (False, True):
            with self.subTest(authorization=authorization), tempfile.TemporaryDirectory() as temporary:
                directory = Path(temporary)
                script = self.setup_shell(directory) + shell_function("sync_pass") + f'''
AUTHORIZATION_ENABLED={int(authorization)}; AUTHORIZATION=false
IS_MIHOMO_ON={'true' if authorization else 'false'}
rules_on_blocked() {{ :; }}
publish_state() {{ printf '%s %s\\n' "$mode" "${{1:-policy}}" >> published; }}
if sync_pass; then exit 1; fi
[ "$mode" = unenforced ] && grep -qx 'unenforced observation' published && ! grep -q '^blocked ' published
'''
                self.run_shell(script, directory)

    def test_new_snapshot_window_observes_external_drift(self):
        with tempfile.TemporaryDirectory() as temporary:
            directory = Path(temporary)
            (directory / "window.json").write_text("valid\n")
            (directory / "live").write_text("valid\n")
            nft = directory / "nft"
            nft.write_text('#!/bin/sh\nif [ "$1" = -f ]; then cat "$2" > "$LIVE"; exit 1; fi\n'
                           'echo read >> "$READS"\ncat "$LIVE"\n')
            nft.chmod(0o700)
            check = directory / "check"
            check.write_text('#!/bin/sh\necho normalized >> "$CHECKS"\n'
                             'if cmp -s "$2" "$3"; then echo "proxy static active"; fi\n')
            check.chmod(0o700)
            forget = next(line.strip() for line in SOURCE.splitlines() if line.strip().startswith("forget_snapshot()"))
            take = shell_function("take_snapshot").replace("/run/proxy-mode", str(directory))
            snapshot_helper = ROOT / "system/config/network/firewall/rules-snapshot.sh"
            commit = re.sub(r"\$\{if config\.my\.proxy\.runtimeRouting[^\n]+(?= \|\| rc)", '$NFT -f "$2"',
                            shell_function("commit_rules"))
            script = f'''export READS={str(directory / 'reads')!r} LIVE={str(directory / 'live')!r}
export CHECKS={str(directory / 'checks')!r}
NFT={str(nft)!r}; RULE_CHECK={str(check)!r}; EXPECTED={str(directory)!r}; SNAPSHOT=""
GOST_REDIRECT=33333
source {str(snapshot_helper)!r}
snapshot_ok=0
''' + "\n".join((forget, take, shell_function("snapshot_has"), shell_function("matches"), commit)) + '''
matches proxy || exit 1
snapshot_has static || exit 2
snapshot_has active || exit 3
[ "$(wc -l < "$READS")" = 1 ] && [ "$(wc -l < "$CHECKS")" = 1 ] || exit 4
echo drifted > "$LIVE"
forget_snapshot
if matches proxy; then exit 1; fi
echo valid > repair
if commit_rules proxy repair; then exit 5; fi
matches proxy || exit 6
[ "$(wc -l < "$READS")" = 3 ] && [ "$(wc -l < "$CHECKS")" = 3 ]
'''
            self.run_shell(script, directory)

    def test_acknowledging_old_request_does_not_erase_new_request(self):
        verifier = (ROOT / "system/config/network/firewall/verify.nix").read_text()
        ack = next(line.strip() for line in verifier.splitlines() if line.strip().startswith("ack_requests()"))
        ack = ack.replace("''${", "${")
        with tempfile.TemporaryDirectory() as temporary:
            directory = Path(temporary)
            script = f'''touch {str(directory / 'old')!r}
requests=({str(directory / 'old')!r})
touch {str(directory / 'new')!r}
''' + ack + f'''\nack_requests
test ! -e {str(directory / 'old')!r}
test -e {str(directory / 'new')!r}
'''
            self.run_shell(script, directory)

    def test_publisher_separates_policy_version_and_observation_revision(self):
        with tempfile.TemporaryDirectory() as temporary:
            directory = Path(temporary)
            source = shell_function("publish_state").replace("/run/proxy-mode", str(directory))
            source = source.replace("${pkgs.coreutils}/bin/date", "date")
            source = source.replace("${lib.boolToString config.my.proxy.managedCoreEnabled}", "true")
            script = f'''JQ=jq; VERSION={str(directory / 'version')!r}; STATUS={str(directory / 'status')!r}; REASON={str(directory / 'reason')!r}
mode=proxy; reason=""; verifies=0
read_version() {{ cat "$VERSION" 2>/dev/null || echo 0; }}
atomic_write() {{ printf '%s\\n' "$2" > "$1"; }}
request_verify() {{ verifies=$((verifies+1)); }}
''' + source + '''
publish_state
reason=obs:1/3; publish_state observation
reason=""; publish_state observation
[ "$(jq -r '.policy_version' ''' + str(directory / "state.json") + ''')" = 1 ] && [ "$verifies" = 1 ] &&
    [ "$(jq -r '.source_snapshot_required' ''' + str(directory / "state.json") + ''')" = true ]
'''
            self.run_shell(script, directory)



class RecoveryAndDiagnosticsTests(unittest.TestCase):
    def test_dns_backup_restore_and_manual_conflict(self):
        with tempfile.TemporaryDirectory() as directory:
            settings = {'state': directory, 'nmcli': 'nmcli'}
            uuid = '00000000-0000-0000-0000-000000000007'
            original = ['no', 'no', '10.1.2.3', 'fd00::53', 'corp.example', '~corp.example']
            values = list(original)
            def command(args):
                if '-g' in args:
                    return '\n'.join(values)
                offset = args.index(uuid) + 1
                for key, value in zip(args[offset::2], args[offset + 1::2]):
                    values[nm_dns.PROPERTIES.index(key)] = value
                return ''
            nm_dns.profile(settings, uuid, 'apply', command)
            self.assertEqual(values, nm_dns.MANAGED)
            self.assertTrue(nm_dns.profile(settings, uuid, 'plan', command)['restorable'])
            values[2] = '10.9.8.7'
            with self.assertRaisesRegex(ValueError, 'manually'):
                nm_dns.profile(settings, uuid, 'restore', command)
            values[:] = nm_dns.MANAGED
            nm_dns.profile(settings, uuid, 'restore', command)
            self.assertEqual(values, original)
            record = json.loads(nm_dns.record_path(settings, uuid).read_text())
            self.assertEqual(set(record), {'original', 'managed'})
            self.assertNotIn('password', json.dumps(record))

    def test_dns_backup_survives_interruption_at_each_publication_step(self):
        uuid = '00000000-0000-0000-0000-000000000007'
        original = ['no', 'no', '', '', '', '']
        for phase in ('created', 'partial write', 'published', 'before modify'):
            with self.subTest(phase=phase), tempfile.TemporaryDirectory() as directory:
                settings = {'state': directory, 'nmcli': 'nmcli'}
                path = nm_dns.record_path(settings, uuid)
                temporary = path.with_name(f'.{path.name}.new')
                open_stream, link = os.fdopen, os.link

                def interrupt_stream(fd, mode='r', *args, **kwargs):
                    if mode == 'w' and phase in ('created', 'partial write'):
                        if phase == 'partial write':
                            os.write(fd, b'{"original":')
                        os._exit(75)
                    return open_stream(fd, mode, *args, **kwargs)

                def interrupt_link(*args, **kwargs):
                    link(*args, **kwargs)
                    if phase == 'published':
                        os._exit(75)

                def interrupt_modify(argv):
                    if '-g' in argv:
                        return '\n'.join(original)
                    os._exit(75 if phase == 'before modify' else 1)

                child = os.fork()
                if child == 0:
                    try:
                        with patch.object(nm_dns.os, 'fdopen', side_effect=interrupt_stream), \
                                patch.object(nm_dns.os, 'link', side_effect=interrupt_link):
                            nm_dns.profile(settings, uuid, 'apply', interrupt_modify)
                    finally:
                        os._exit(1)
                _, status = os.waitpid(child, 0)
                self.assertEqual(os.waitstatus_to_exitcode(status), 75)
                before = nm_dns.load_record(path)
                if phase in ('created', 'partial write'):
                    self.assertIsNone(before)
                else:
                    self.assertEqual(before['original'], original)
                if phase != 'before modify':
                    self.assertEqual(temporary.stat().st_mode & 0o777, 0o600)

                values = list(original)
                synced = False
                fsync = os.fsync
                def sync(fd):
                    nonlocal synced
                    fsync(fd)
                    if stat.S_ISDIR(os.fstat(fd).st_mode):
                        synced = True

                def command(argv):
                    if '-g' in argv:
                        return '\n'.join(values)
                    self.assertTrue(synced, 'the backup directory must be synced before profile changes')
                    self.assertEqual(nm_dns.load_record(path)['original'], original)
                    offset = argv.index(uuid) + 1
                    values[:] = argv[offset + 1::2]
                    return ''
                with patch.object(nm_dns.os, 'fsync', side_effect=sync):
                    nm_dns.profile(settings, uuid, 'apply', command)
                self.assertEqual(values, nm_dns.MANAGED)
                self.assertEqual(path.stat().st_mode & 0o777, 0o600)
                self.assertFalse(temporary.exists())
                nm_dns.profile(settings, uuid, 'restore', command)
                self.assertEqual(values, original)

    def test_dns_backup_diagnoses_invalid_records_without_changing_them_or_the_profile(self):
        with tempfile.TemporaryDirectory() as directory:
            settings = {'state': directory, 'nmcli': 'nmcli'}
            uuid = '00000000-0000-0000-0000-000000000007'
            path = nm_dns.record_path(settings, uuid)
            for content in (b'', b'{"original":', b'\xff', b'[]', b'{"original":[],"managed":[]}'):
                with self.subTest(content=content):
                    path.write_bytes(content)
                    path.chmod(0o600)
                    def unexpected(_):
                        self.fail('an invalid backup must be diagnosed before using NetworkManager')
                    plan = nm_dns.profile(settings, uuid, 'plan', unexpected)
                    self.assertEqual(plan['backup_status'], 'invalid')
                    self.assertFalse(plan['restorable'])
                    self.assertEqual(plan['backup_path'], str(path))
                    for action in ('apply', 'restore'):
                        with self.assertRaisesRegex(nm_dns.InvalidBackup, 'proxy-dns-profile plan'):
                            nm_dns.profile(settings, uuid, action, unexpected)
                    self.assertEqual(path.read_bytes(), content)

    def test_tun_candidates_tolerate_dns_failure_but_not_policy_failure(self):
        probe = health.Probe({'budget_seconds':12, 'require_tun': True,
                              'tun_probe_name':'one.example', 'tun_probe_names':['one.example','two.example']})
        probe.fake_ip = lambda _: '198.18.0.2'
        seen = []
        def target(name, _):
            seen.append(name)
            if name == 'one.example': raise health.ProbeFailure('dns', 'no answer')
        probe.tun_target = target
        probe.tun_test()
        self.assertIn('two.example', seen)
        def invalid(name, _): raise health.ProbeFailure('config', 'invalid policy')
        probe.tun_target = invalid
        with self.assertRaises(health.ProbeFailure): probe.tun_test()

    def test_inspection_keeps_safe_error_categories(self):
        inspect = module('inspect')
        for error, expected in [(PermissionError(), 'permission-denied'),
                                (FileNotFoundError(), 'command-missing'),
                                (subprocess.TimeoutExpired('fixture',1), 'timeout')]:
            with patch.object(inspect.subprocess, 'run', side_effect=error):
                result = inspect.command(['fixture'])
                self.assertFalse(result['available'])
                self.assertEqual(result['error'], expected)
        for stderr, expected in [('Failed to connect to bus: Operation not permitted', 'permission-denied'),
                                  ('Cannot find device "fixture"', 'not-found'),
                                  ('Connection refused', 'service-unavailable')]:
            with patch.object(inspect.subprocess, 'run', return_value=subprocess.CompletedProcess([], 1, '', stderr)):
                result = inspect.command(['fixture'])
                self.assertEqual(result['error'], expected)
                self.assertNotIn('stderr', result)

    def test_auto_readiness_follows_intent(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / 'proxy-mode').mkdir()
            (root / 'proxy-mode/intent').write_text('direct')
            result = state.readiness(root, 'auto', now=100, boot_id='fixture')
            self.assertEqual(result['target'], 'direct')
            self.assertIn('phase', result)

    def drop_snapshot(self, rules):
        return {'nftables': [{'table': {'family': 'inet', 'name': 'lf_filter'}}] + [
            {'rule': {'family': 'inet', 'table': 'lf_filter', 'chain': chain,
                      'expr': expressions, 'comment': 'private subscription: must not escape'}}
            for chain, expressions in rules]}

    def test_drop_summary_separates_roles_verdicts_and_identity(self):
        inspect = module('inspect')
        settings = {'policy': {'guests': {'interfaces': ['virbr0', 'ap0']}}}
        def match(field):
            return {'match': {'op': '!=', 'left': {'payload': {'protocol': 'th', 'field': field}}, 'right': 53}}
        def counted(count, verdict='drop'):
            return [{'counter': {'packets': count, 'bytes': count * 100}}, {verdict: None}]
        document = self.drop_snapshot([
            ('lf_blocked_guard', counted(4)), ('lf_blocked_guard', counted(999, 'accept')),
            ('lf_blocked_guard', [{'drop': None}]),
            ('lf_guest_from_1', [match('saddr'), *counted(2)]),
            ('lf_guest_from_1', [match('daddr'), *counted(3)]),
            ('lf_local_dns_guard', [match('sport'), *counted(5)]),
            ('lf_local_dns_guard', [match('dport'), *counted(6)]),
            ('lf_local_proxy_guard', counted(7)), ('foreign_secret_chain', counted(888))])
        groups = inspect.summarize_drops(document, settings)
        indexed = {group['reason']: group for group in groups if group['installed']}
        self.assertEqual(indexed['mode-c-output']['packets'], 4)
        self.assertEqual(indexed['mode-c-output']['uncounted_rules'], 1)
        for reason, count in [('guest-source-policy', 2), ('guest-target-policy', 3),
                              ('dns-listener-identity', 5), ('dns-client-policy', 6),
                              ('proxy-listener-identity', 7)]:
            self.assertEqual(indexed[reason]['packets'], count)
        self.assertEqual(indexed['guest-target-policy']['role'], 'ap0')
        absent = next(group for group in groups if group['reason'] == 'socket-guest-target-policy')
        self.assertFalse(absent['installed'])
        self.assertIsNone(absent['packets'])
        ordinary = json.dumps(groups)
        self.assertNotIn('private subscription', ordinary)
        self.assertNotIn('foreign_secret_chain', ordinary)
        document['nftables'][1]['rule']['expr'][0]['counter']['packets'] = 10**18
        flooded = inspect.summarize_drops(document, settings)
        self.assertEqual(len(flooded), len(groups))
        self.assertLess(len(json.dumps(flooded)) - len(ordinary), 25)
        # An undeclared source family is refused by nfproto without a saddr
        # expression. It must not be misreported as a destination refusal.
        document = self.drop_snapshot([('lf_guest_from_0', [
            {'match': {'left': {'meta': {'key': 'nfproto'}}, 'op': '==', 'right': 'ipv6'}},
            *counted(9)])])
        source = next(group for group in inspect.summarize_drops(document, settings)
                      if group['reason'] == 'guest-source-policy' and group['role'] == 'virbr0')
        self.assertEqual(source['packets'], 9)

    def test_drop_collection_never_reports_failed_or_malformed_reads_as_zero(self):
        inspect = module('inspect')
        settings = {'nft': '/fixture/nft', 'policy': {'guests': {'interfaces': []}}}
        policy = {'mode': 'blocked', 'reason': 'no-tun', 'policy_version': 7, 'revision': 9, 'boot_id': 'fixture'}
        failures = [dict(available=False, error=error, output='', returncode=1)
                    for error in ('permission-denied', 'timeout', 'command-missing')]
        failures += [dict(available=True, error=None, output=output, returncode=0)
                     for output in ('not-json private data', '{"nftables":[]}', '{"nftables":null}',
                                    json.dumps(self.drop_snapshot([('lf_blocked_guard', [
                                        {'counter': {'packets': -1, 'bytes': 0}}, {'drop': None}])])))]
        for snapshot in failures:
            with self.subTest(error=snapshot['error'], output=snapshot['output']), \
                 patch.object(inspect, 'command', return_value=snapshot) as command, \
                 patch.object(inspect, 'read_json', return_value=policy):
                result = inspect.collect_drops(settings)
                self.assertFalse(result['available'])
                self.assertEqual(result['groups'], [])
                self.assertEqual(result['error'], snapshot['error'] or 'invalid-snapshot')
                self.assertNotIn('private data', json.dumps(result))
                command.assert_called_once_with(['/fixture/nft', '-j', 'list', 'table', 'inet', 'lf_filter'])

    def test_drop_collection_marks_mode_races_and_unknown_state(self):
        inspect = module('inspect')
        settings = {'nft': '/fixture/nft', 'policy': {'guests': {'interfaces': []}}}
        policy = {'mode': 'blocked', 'reason': 'no-tun', 'policy_version': 7, 'revision': 9}
        snapshot = dict(available=True, error=None, output=json.dumps(self.drop_snapshot([])), returncode=0)
        for before, after, expected in [(policy, policy, True), (policy, policy | {'revision': 10}, False),
                                         (policy, policy | {'mode': 'proxy'}, False), (None, None, False)]:
            with patch.object(inspect, 'command', return_value=snapshot), \
                 patch.object(inspect, 'read_json', side_effect=[before, after]):
                result = inspect.collect_drops(settings)
            self.assertTrue(result['available'])
            self.assertEqual(result['state_consistent'], expected)
            self.assertEqual(result['policy'], after and {key: after.get(key) for key in
                             ('mode', 'reason', 'policy_version', 'revision', 'boot_id',
                              'routing_epoch', 'routing_policy_digest', 'routing_phase')})



class SubscriptionAndStatusTests(unittest.TestCase):
    def test_certificate_summary_matches_merge_and_core_boolean_forms(self):
        preflight = module('preflight')
        for value in [False, 0, 0.0, 'false', 'False', 'FALSE', '0', 'f', 'F']:
            self.assertFalse(preflight.disables_tls({'TLS': {'SKIP_CERT_VERIFY': value}}))
        for value in [True, 1, 'true', 'yes', '', None, []]:
            self.assertTrue(preflight.disables_tls({'tls': {'skip-cert-verify': value}}))
        document = {'proxies': [{'name':'safe'}, {'name':'allowed','skip-cert-verify':True},
                                 {'name':'rejected','tls':{'skip_cert_verify':True}}]}
        summary, issues = preflight.subscription_check(document, {'insecure-proxy-exceptions':['allowed']})
        self.assertEqual(summary['certificate_exceptions_allowed'], 0)
        self.assertEqual(summary['certificate_exceptions_rejected'], 2)
        self.assertEqual(len(issues), 1)
        self.assertNotIn('allowed', issues[0])

    def test_provider_preparation_scope_is_explicit_and_fixed_mode_rejects(self):
        preflight = module('preflight')
        document = {'proxy-providers': {'fixture': {'url':'https://user:secret@example.com/path?token=secret'}}}
        summary, issues = preflight.subscription_check(document, {})
        self.assertFalse(issues)
        self.assertEqual(summary['provider_contents'], 'runtime-validation')
        self.assertEqual(summary['provider_hosts'], ['example.com'])
        self.assertTrue(preflight.subscription_check(document, {'subscription-trust':'fixed'})[1])
        for cache_path in ['providers/sub.yaml', '../cache.yaml', '/tmp/cache.yaml']:
            document['proxy-providers']['fixture']['path']=cache_path
            self.assertTrue(preflight.subscription_check(document,{})[1])
        document['proxy-providers']['fixture']['path']='proxies/sub.yaml'
        self.assertFalse(preflight.subscription_check(document,{})[1])


    def test_preflight_record_is_private_data_free_and_atomic(self):
        preflight = module('preflight')
        with tempfile.TemporaryDirectory() as tmp, patch.object(preflight.os, 'geteuid', return_value=0):
            preflight.publish({'ready':False,'phase':'prepare-policy',
                               'subscription':{'inline_nodes':65,'provider_hosts':['private.example'],
                                               'certificate_exceptions_rejected':16}}, {'state':tmp})
            path = Path(tmp) / 'preflight.json'
            record = json.loads(path.read_text())
            self.assertNotIn('private.example', path.read_text())
            self.assertEqual(record['subscription']['certificate_exceptions_rejected'],16)
            self.assertEqual(path.stat().st_mode & 0o777,0o644)
            self.assertEqual(list(Path(tmp).glob('*.new.*')),[])

    def test_preparation_record_requires_current_boot_and_fresh_timestamp(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp); (root/'proxy-mode').mkdir()
            path=root/'proxy-mode/preflight.json'
            for record, visible in [({'boot_id':'old','monotonic_seconds':99}, False),
                                    ({'boot_id':'current','monotonic_seconds':101}, False),
                                    ({'boot_id':'current','monotonic_seconds':99,'phase':'prepare-policy'}, True)]:
                path.write_text(json.dumps(record))
                result=state.readiness(root,'auto',now=100,boot_id='current')
                self.assertEqual(bool(result['last_preflight']),visible)

    def test_human_status_modes_width_and_no_terminal_control_injection(self):
        status = module('status')
        for mode in ['direct','proxy','blocked','unenforced','unknown']:
            value = {'mode':mode,'target':'proxy','ready':mode in ['direct','proxy'],
                     'reason':'node','reasons':['bad\x1b[31m\nline'],
                     'observations':{},'budget_remaining':120,'budget_total':1800}
            for columns in [32,48,88]:
                rendered = status.render(value,columns)
                self.assertTrue(all(status.width(line)==columns for line in rendered.splitlines()))
                self.assertNotIn('\x1b',rendered)
                self.assertIn('Network status',rendered)
            self.assertNotIn('╭',status.render(value,plain=True))

    def test_routing_overview_is_shown_in_proxy_and_protected_modes(self):
        status = module('status')
        value = dict(routing_schema=1, routing_requested='proxy-only', routing_applied='rules',
                     routing_phase='verifying', routing_epoch=3, core_mode='rule',
                     sampled_egress_identity='a' * 12,
                     capabilities=dict(dns='pending', udp='not-probed', icmp='blocked'))
        for mode in ('direct', 'blocked', 'unknown', 'proxy'):
            rows = dict(status.rows(value | dict(mode=mode)))
            self.assertEqual('Routing requested' in rows, mode in ('proxy', 'blocked'))
            self.assertEqual('Routing applied' in rows, mode in ('proxy', 'blocked'))
            if mode in ('proxy', 'blocked'):
                self.assertEqual(rows['Routing requested'], 'proxy-only')
                self.assertEqual(rows['Routing applied'], 'rules')
                self.assertIn('UDP: not-probed', rows['Protocol coverage'])

    def test_chain_status_uses_the_independent_identity_entry_when_selected(self):
        status = module('status')
        chain = dict(entry='a' * 64, exit='b' * 64, identity='c' * 64)
        value = dict(mode='proxy', routing_schema=1, chain=chain, ready=True, identity_ready=True)
        self.assertEqual(dict(status.rows(value))['Firefox Identity'], 'a' * 12 + ' → ' + 'c' * 12 + ' · verified')
        chain['identity_entry'] = 'd' * 64
        rows = dict(status.rows(value))
        self.assertEqual(rows['Firefox Identity'], 'd' * 12 + ' → ' + 'c' * 12 + ' · verified')
        self.assertEqual(rows['Active TCP chain'], 'a' * 12 + ' → ' + 'b' * 12)

    def test_probe_layers_explain_partial_failure_without_claiming_readiness(self):
        status = module('status')
        value = dict(mode='blocked', target='proxy', ready=False, observations={},
                     last_proxy_health=dict(ok=False, reason='dns', data_plane_ok=True,
                                            route_ok=True, dns_ok=False, tun_ok=None))
        rows = dict(status.rows(value))
        self.assertIn('Mixed HTTP: Passed', rows['Probe layers'])
        self.assertIn('DNS: Failed', rows['Probe layers'])
        self.assertIn('TUN: Not proven', rows['Probe layers'])
        self.assertNotEqual(rows['Last proxy probe'], 'Passed')
        self.assertFalse(value['ready'])

    def test_status_keeps_last_preflight_failure_separate_from_current_readiness(self):
        status = module('status')
        value = {'ready':True,'mode':'direct','target':'direct',
                 'last_preflight':{'ready':False,'phase':'prepare-policy',
                    'subscription':{'inline_nodes':65,'certificate_exceptions_rejected':16}}}
        rendered=status.render(value,plain=True)
        self.assertIn('Ready',rendered)
        self.assertIn('Certificate or subscription policy rejected',rendered)
        self.assertIn('rejected 16',rendered)

    def test_status_reports_dropped_leaves_when_non_zero(self):
        status = module('status')
        value = {'ready': True, 'mode': 'proxy', 'target': 'proxy',
                 'source_trust': {'provenance': 'controlled-fetch', 'dropped': 10}}
        self.assertEqual(dict(status.rows(value))['Dropped leaves'],
                         '10 · unresolved, loopback or unapproved TLS')
        value['source_trust']['dropped'] = 0
        self.assertNotIn('Dropped leaves', dict(status.rows(value)))

    def test_status_reports_session_counts_and_dns_selection_separately_from_import_drops(self):
        status = module('status')
        rows = dict(status.rows(dict(mode='blocked', target='proxy', source_trust=dict(dropped=3,
            drop_counts=dict(unresolved=1, loopback=1, unapproved_tls=1)), last_proxy_health={
                'failure_stage': 'node-auth', 'dns_leaf': 'a' * 12, 'dns_leaf_session': 'node-auth',
                'leaf_sessions': {'ok': 0, 'node-auth': 1, 'session-unavailable': 2}})))
        self.assertIn('rejected authentication', rows['Last proxy probe'])
        self.assertEqual(rows['lf-dns leaf'], 'a' * 12 + ' · Authentication rejected')
        self.assertEqual(rows['Dropped leaves'], '3 · 1 unresolved, 1 loopback, 1 unapproved TLS')
        self.assertIn('2 unavailable', rows['Leaf session sample'])

    def test_status_separates_approved_update_changes_from_other_warnings(self):
        status = module('status')
        findings = {'verdict': 'warn', 'deny': {}, 'warn': {'node_identity': 45}, 'unknown': {}}
        value = {'ready': True, 'mode': 'proxy', 'target': 'proxy',
                 'source_trust': {'provenance': 'controlled-fetch'},
                 'profile_refresh': {'result': 'accepted', 'policy': 'auto', 'reason': None,
                                     'at': 1000, 'snapshot_at': 900, 'audit': findings}}
        before = copy.deepcopy(value)
        displayed = dict(status.rows(value))
        self.assertEqual(displayed['Content audit'], 'Approved')
        self.assertEqual(displayed['Approved changes'], '45 · explicit approval for this update')
        self.assertEqual(value, before)
        findings['warn']['rule_volume'] = 1
        displayed = dict(status.rows(value))
        self.assertEqual(displayed['Content audit'], '1 warning')
        self.assertIn('45', displayed['Approved changes'])
        findings.update(deny={'certificate': 2}, unknown={'route_unknown': 1})
        self.assertEqual(dict(status.rows(value))['Content audit'], '2 denied · 1 warning · 1 unresolved')
        value['source_trust']['provenance'] = 'legacy-unverified'
        self.assertNotIn('Approved changes', dict(status.rows(value)))
        for verdict, label in (('deny', 'Denied'), ('unknown', 'Unresolved')):
            self.assertEqual(dict(status.audit_rows({'verdict': verdict}, False))['Content audit'], label)

    def test_firewall_check_reports_warnings_without_calling_them_failed(self):
        status = module('status')
        aged = {'fresh': True, 'generation_matches': True, 'age_seconds': 3}
        for verdict, label in (('ok', 'Passed · 3s ago'), ('degraded', 'Passed · warnings · 3s ago'),
                               ('failed', 'Not passed · 3s ago'), (None, 'Not passed · 3s ago')):
            value = {'ready': verdict is not None, 'mode': 'proxy', 'target': 'proxy',
                     'observations': {'verification': dict(aged)}}
            if verdict is not None:
                value['verification'] = verdict
            self.assertEqual(dict(status.rows(value))['Firewall check'], label, verdict)

    def test_status_shows_automatic_counts_and_fallback_cause(self):
        status = module('status')
        summary = dict(at=1000, nodes=45, categories={'node_identity': 45})
        value = dict(ready=True, mode='proxy', target='proxy',
            source_trust={'provenance': 'controlled-fetch'},
            profile_refresh=dict(policy='auto', result='fallback', reason='blocked by audit',
                at=1100, snapshot_at=900, last_auto_approval=summary,
                audit=dict(verdict='deny', deny={'hosts_override': 1}, warn={}, unknown={})))
        rows = dict(status.rows(value))
        self.assertIn('fallback', rows['Profile refresh'])
        self.assertIn('blocked by audit', rows['Profile refresh'])
        self.assertEqual(rows['Audit denied'], 'hosts_override=1')
        self.assertIn('45 nodes · node_identity=45', rows['Last auto approval'])
        value['profile_refresh']['audit'] = dict(verdict='warn', deny={}, warn={'node_identity': 45}, unknown={}, auto_approval=summary)
        rows = dict(status.rows(value))
        self.assertEqual(rows['Content audit'], 'Auto-approved')
        self.assertNotIn('Approved changes', rows)

    def test_status_distinguishes_chain_pause_from_past_downloads(self):
        status = module('status')
        value = dict(mode='proxy', target='proxy', auto_update=dict(state='controlled', schedule='paused-chain'),
                     source_fetch=dict(result='deferred', at=1200, reason='waiting for stable proxy'))
        rows = dict(status.rows(value))
        self.assertIn('Paused while chaining', rows['Auto update'])
        self.assertNotIn('waiting for stable proxy', str(rows))
        self.assertNotIn('Subscription download', rows)
        value['source_fetch'] = dict(result='failed', reason='http rejected', http_status=403, at=1300)
        self.assertIn('failed · http rejected · HTTP 403', dict(status.rows(value))['Last download'])
        value['auto_update']['schedule'] = 'waiting-stable'
        self.assertIn('until the proxy is stable', dict(status.rows(value))['Auto update'])
        value['auto_update']['schedule'] = 'scheduled'
        self.assertNotIn('Paused', dict(status.rows(value))['Auto update'])

    def test_status_reports_selection_deferral_separately_from_download(self):
        status = module('status')
        value = dict(mode='direct', target='direct',
            source_fetch=dict(result='downloaded', at=1200),
            profile_refresh=dict(policy='auto', result='fallback', reason='operator authorization required',
                                 at=1100, snapshot_at=900, selection_issues={'lf-remote': 'default-changed'}))
        rows = dict(status.rows(value))
        self.assertIn('downloaded', rows['Subscription download'])
        self.assertIn('operator authorization required', rows['Profile refresh'])
        self.assertEqual(rows['Exit selection'], 'lf-remote default changed')
        self.assertNotIn('Subscription update', rows)
        value['source_fetch'].update(application='exit-deferred', selection_issues={'MATCH': 'choice-missing'})
        rows = dict(status.rows(value))
        self.assertIn('MATCH selected member absent', rows['Subscription download'])

    def test_ready_status_does_not_claim_publisher_signature_verification(self):
        status = module('status')
        displayed = dict(status.rows({'ready': True, 'mode': 'proxy', 'target': 'proxy'}))
        self.assertEqual(displayed['Publisher signature'], 'Not checked · verification is not implemented')


class PostureTests(unittest.TestCase):
    def test_unix_metadata_refuses_symlinked_parents(self):
        posture = module('posture')
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            real = root / 'real'
            real.mkdir()
            (real / 'endpoint').touch()
            (root / 'link').symlink_to(real, target_is_directory=True)
            self.assertEqual(posture.unix_status({
                'direct': {'path': real / 'endpoint'},
                'linked': {'path': root / 'link' / 'endpoint'},
            }), {'direct': {'status': 'not-a-socket'}, 'linked': {'status': 'unknown'}})

    def test_scoped_listener_addresses_are_accepted(self):
        posture = module('posture')
        self.assertEqual(posture.socket_address('127.0.0.53%lo', 4), '127.0.0.53')
        self.assertEqual(posture.socket_address('[fe80::1]%wlo1', 6), 'fe80::1')
        self.assertEqual(posture.socket_address('fe80::1]%wlo1', 6), 'fe80::1')

    def test_tailscale_reports_booleans_without_service_details(self):
        posture = module('posture')
        documents = iter([
            dict(RunSSH=False, CorpDNS=False, RouteAll=True, PrivateNodeKey='fixture-key'),
            {'Foreground': {'session-id': {
                'Web': {'private.example': {}}, 'AllowFunnel': {'private.example': True},
            }}},
        ])

        def command(_args):
            return {'available': True, 'output': json.dumps(next(documents))}

        self.assertEqual(posture.tailscale_status(command, '/fake/tailscale'),
                         dict(ssh=False, accept_dns=False, accept_routes=True, serve=True, funnel=True))
        empty = posture.tailscale_status(lambda _args: {'available': True, 'output': 'null'}, '/fake/tailscale')
        self.assertEqual(empty, dict(ssh=None, accept_dns=None, accept_routes=None, serve=False, funnel=False))

    def test_ingress_distinguishes_mode_and_family(self):
        posture = module('posture')
        policy = {
            'lan': {'tcp': [], 'udp': [], 'transportPort': 41641},
            'tailnet': {'tcp': ['47989'], 'udp': []},
            'guests': [{'interface': 'vm', 'gateways': ['192.168.122.1'],
                        'hostTcpPorts': [47989], 'hostUdpPorts': []}],
            'privateProxyPorts': [33332],
        }
        row = dict(binding='wildcard', address='::', ipv6_only=False, protocol='tcp', port=47989)
        self.assertEqual(posture.ingress_for(row, policy, 'proxy'),
                         dict(lan='denied', tailnet='listed', guests=['vm']))
        self.assertEqual(posture.ingress_for(dict(row, ipv6_only=True), policy, 'blocked'),
                         dict(lan='denied', tailnet='denied', guests='denied'))
        self.assertEqual(posture.ingress_for(row, policy, 'unknown'), dict.fromkeys(
            ('lan', 'tailnet', 'guests'), 'unknown'))
        self.assertEqual(posture.ingress_for(dict(row, protocol='udp', port=41641), policy, 'direct')['lan'],
                         'marked-transport-only')


if __name__ == "__main__":
    unittest.main(verbosity=2)
