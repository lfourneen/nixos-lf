"""Immutable selection, failure boundaries, status binding and real DNS isolation."""
from contextlib import ExitStack, nullcontext
import copy
import fcntl
import importlib.util
import json
import os
from pathlib import Path
import socket
import stat
import subprocess
import sys
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

ROOT = Path(sys.argv.pop(1)) if len(sys.argv) > 1 else Path(__file__).resolve().parents[3]


def module(name, relative):
    spec = importlib.util.spec_from_file_location(name, ROOT / relative)
    result = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(result)
    return result


routing = module('routing', 'system/config/network/proxy/routing.py')
state = module('state', 'system/config/network/proxy/state.py')
dns = module('real_dns', 'system/config/network/dns/real_proxy.py')


probe = module('probe', 'system/config/network/proxy/exit_probe.py')
broker = module('broker', 'system/programs/mihomo/control/broker.py')


chain = module('chain', 'system/config/network/proxy/chain.py')
watch = module('chain_watch', 'system/config/network/proxy/chain_watch.py')
worker = module('worker', 'system/programs/mihomo/service/source_worker.py')
authorization = module('authorization', 'system/config/network/proxy/authorization.py')


class ChainTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.nodes = [dict(name=f'leaf{i}', type='ss', server=f'1.1.1.{i}', port=8443, udp=True,
                           password=f'secret-{i}', cipher='aes-128-gcm') for i in range(1, 5)]
        self.nodes[0]['lf-node-alternates'] = ['2606:4700:4700::1111']
        self.base = {'proxies': self.nodes, 'proxy-groups': [
            dict(name='Remote', type='select', proxies=[n['name'] for n in self.nodes]),
            dict(name='Nested', type='select', proxies=['Remote'])],
            'rules': ['DOMAIN,domestic.example,DIRECT', 'DOMAIN,blocked.example,REJECT',
                      'IP-CIDR,9.9.9.0/24,Nested,no-resolve', 'MATCH,Remote']}
        self.record = dict(boot_id='boot', routing_epoch=2, routing_policy_digest='a' * 64)
        self.source = Mock()
        self.source.selected.return_value = self.root / 'example'
        self.source.pending_revocation.return_value = {}
        self.source.local_source.return_value = (worker, self.base, None, self.root / ('b' * 64),
                                                 dict(revision='c' * 64, source_id='example'))
        self.source.renderer_settings.return_value = {}
        self.enterContext(patch.object(routing, 'module', return_value=self.source))
        self.settings = {'source_tool': 'broker', 'policies': {}, 'chain': {'mark': 6666}, 'state': self.root,
                         'interface': 'Mihomo', 'uplinks': ['wired']}
        self.tokyo = dict(country='JP', region='Tokyo', city='Shibuya City')
        self.osaka = dict(country='JP', region='Osaka', city='Osaka')
        self.places = {node['server']: self.tokyo for node in self.nodes}
        self.enterContext(patch.object(chain, 'locations', return_value=self.places))
        for mode in routing.MODES:
            path = self.root / mode
            path.write_text(json.dumps({'lf-private-targets': {'chain': True, 'proxy-only': mode == 'proxy-only'}}))
            self.settings['policies']['chain-' + mode] = path
        self.public = chain.catalog(routing, self.settings, {'root': self.root}, self.record)[0]
        self.ids = [n['id'] for n in self.public['nodes']]
        self.request = dict(action='on', entry=self.ids[0], exit=self.ids[1], binding=self.public['binding'])

    def plan(self, mode='rules', current=None, **request):
        return chain.plan(routing, self.settings, {'root': self.root}, current or self.record, mode, request or self.request)

    def test_roles_are_disjoint_and_routes_have_no_fallback(self):
        self.assertNotIn('secret-', json.dumps(self.public))
        for mode in routing.MODES:
            result = self.plan(mode, **dict(self.request, identity=self.ids[2]))
            first, second = json.loads(result['first']), worker.load(result['second'])
            self.assertEqual(set(first), {'mode', 'ipv6', 'log-level', 'tunnels', 'rules', 'proxies'})
            self.assertEqual([n['password'] for n in first['proxies']], ['secret-1'])
            self.assertEqual([t['target'] for t in first['tunnels']], ['1.1.1.2:8443', '1.1.1.3:8443'])
            self.assertTrue(all(t['network'] == ['tcp'] and t['proxy'] == 'lf-entry' for t in first['tunnels']))
            self.assertEqual([n['password'] for n in second['proxies']], ['secret-2', 'secret-3'])
            self.assertEqual([g['proxies'] for g in second['proxy-groups']], [['lf-exit'], ['lf-identity-exit']])
            self.assertEqual(second['rules'][:2], ['IN-NAME,lf-identity,lf-identity-remote', 'IN-NAME,lf-strict,lf-remote'])
            self.assertEqual(second['rules'][2:], ([] if mode == 'proxy-only' else [
                *self.base['rules'][:2], 'IP-CIDR,9.9.9.0/24,lf-remote,no-resolve']) + ['MATCH,lf-remote'])
            self.assertEqual(result['boundary']['outer'], [(4, '1.1.1.1', 'tcp', 8443)])
            guard, accepted = chain.host_filter(self.settings, result['boundary'], True)
            self.assertIn('2606:4700:4700::1111', guard)
            for item in accepted:
                self.assertNotIn('1.1.1.2', item)
                self.assertNotIn('1.1.1.3', item)
            self.assertNotIn('secret-', str(result['chain']))

    def test_independent_chain_binds_four_unique_roles_and_never_falls_back(self):
        a, b, c, d = self.ids
        for mode in routing.MODES:
            result = self.plan(mode, **self.request, identity=c, identity_entry=d)
            selected = result['chain']
            current = dict(self.record, chain=selected, identity_preference=c, identity_entry_preference=d)
            first, second = json.loads(result['first']), worker.load(result['second'])
            self.assertEqual(first['rules'], ['MATCH,REJECT'])
            self.assertEqual([n['password'] for n in first['proxies']], ['secret-1', 'secret-4'])
            self.assertEqual([n['password'] for n in second['proxies']], ['secret-2', 'secret-3'])
            self.assertEqual([(n['target'], n['proxy']) for n in first['tunnels']],
                             [('1.1.1.2:8443', 'lf-entry'), ('1.1.1.3:8443', 'lf-identity-entry')])
            self.assertEqual([n['name'] for n in second['proxies']], ['lf-exit', 'lf-identity-exit'])
            self.assertEqual([n['address'] for n in first['tunnels']], [f'{chain.ENTRY}:{port}' for port in chain.PORTS])
            self.assertEqual([ip for _, ip, *_ in result['boundary']['outer']], ['1.1.1.1', '1.1.1.4'])
            self.assertEqual(self.plan(mode, current, action='keep')['chain'], selected)
            catalog = self.public, dict(zip(self.ids, self.nodes))
            for role in watch.ROLES:
                self.assertFalse(list(watch.candidates(routing, catalog, selected, role, set())))
            shared = self.plan(mode, current, action='keep', identity_entry='follow')
            self.assertNotIn('identity_entry', shared['chain'])
            self.assertEqual(shared['chain']['identity'], c)
            self.assertEqual(len(json.loads(shared['first'])['proxies']), 1)
            follow = self.plan(mode, current, action='keep', identity='follow')
            self.assertIsNone(follow['chain']['identity'])
            self.assertNotIn('identity_entry', follow['chain'])
            self.assertEqual(len(json.loads(follow['first'])['tunnels']), 1)
        for conflict in (a, b, c):
            with self.assertRaisesRegex(ValueError, 'overlapping chain endpoints'):
                self.plan(**self.request, identity=c, identity_entry=conflict)
        with self.assertRaisesRegex(ValueError, 'identity requires a chain'):
            self.plan(**self.request, identity_entry=d)

    def test_independent_chain_repeats_each_path_before_authorization(self):
        chain_result = self.plan(**self.request, identity=self.ids[2], identity_entry=self.ids[3])
        for name, value in [('status', 'blocked'), ('intent', 'proxy')]:
            (self.root / name).write_text(value)
        for directory, side in [('entry', 'first'), ('chain', 'second')]:
            (self.root / directory).mkdir()
            (self.root / directory / 'mihomo.yaml').write_bytes(chain_result[side])
        settings = dict(self.settings, runtime=self.root, chain=dict(runtime=self.root / 'entry'))
        record = dict(self.record, pending_comparison=True, routing_phase='verifying')
        def check(settings, chain, policy, first, last):
            return watch.Probe((first['name'], last and last['name'], 'JP'), 'ok', 'ok')
        reference = dict(entry=['lf-entry', None, 'JP'], identity_entry=['lf-identity-entry', None, 'JP'],
                         exit=['lf-entry', 'lf-exit', 'JP'], identity=['lf-identity-entry', 'lf-identity-exit', 'JP'])
        proof = dict(epoch=1, until=watch.clock() + 60, reference=reference)
        self.enterContext(patch.object(routing, 'chain_tool', return_value=chain))
        self.enterContext(patch.object(watch, 'confirmation', return_value=proof))
        self.enterContext(patch.object(watch, 'observe', side_effect=check))
        reference['identity'][0] = 'lf-entry'
        with self.assertRaisesRegex(ValueError, 'did not match'):
            watch.confirm(settings, routing, record)
        self.assertFalse((self.root / 'authorize-window').exists())
        reference['identity'][0] = 'lf-identity-entry'
        watch.confirm(settings, routing, record)
        self.assertTrue((self.root / 'authorize-window').exists())
        self.assertNotIn('pending_comparison', record)

    def test_other_source_binds_only_the_selected_leaf_and_never_supplies_rules(self):
        other = self.root / 'sources' / 'secondary'
        other.mkdir(parents=True)
        primary = self.source.local_source.return_value
        secondary = (worker, dict(proxies=[self.nodes[3]], rules=['MATCH,DIRECT']), None,
                     other / ('d' * 64), dict(revision='e' * 64, source_id='secondary'))
        self.source.source_path.return_value = other
        self.source.local_source.side_effect = lambda _, path, mode: secondary if path == other else primary
        public = chain.catalog(routing, self.settings, {'root': self.root}, self.record)[0]
        other_id, = [node['id'] for node in public['nodes'] if node['source'] == 'secondary']
        self.assertNotEqual(other_id, self.ids[3])
        self.assertNotIn('secret-', json.dumps(public))
        request = dict(self.request, exit=other_id)
        plan = self.plan(**request)
        self.assertEqual(plan['chain']['origins'], {'exit': dict(source_id='secondary', revision='e' * 64,
                                                                accepted='d' * 64)})
        result = worker.load(plan['second'])
        self.assertEqual(result['rules'][-1], 'MATCH,lf-remote')
        self.assertEqual([n['password'] for n in result['proxies']], ['secret-4'])
        self.assertNotIn(b'secret-4', plan['first'])
        source_tool = module('test_chain_source', 'system/programs/mihomo/service/source_broker.py')
        self.assertTrue(source_tool.chain_uses(plan['chain'], 'secondary'))
        self.assertFalse(source_tool.chain_uses(plan['chain'], 'unrelated'))
        with self.assertRaises(source_tool.DefinitionError):
            source_tool.register(self.root, b'{"id":"secondary"}', None, None, plan['chain'])
        secondary[-1]['revision'] = 'f' * 64
        with self.assertRaisesRegex(ValueError, 'chain node unavailable'):
            self.plan(**request)
        secondary[-1]['revision'] = 'e' * 64
        self.source.pending_revocation.return_value = dict(source_id='secondary')
        with self.assertRaisesRegex(ValueError, 'chain node unavailable'):
            self.plan(**request)

    def test_secondary_must_still_be_approved_on_restart(self):
        stage = module('chain_stage', 'system/programs/mihomo/service/mihomo-stage.py')
        folder = self.root / 'approved/rules'
        folder.mkdir(parents=True)
        (self.root / 'registry.json').write_text('{"id":"two"}')
        revision = chain.sha((self.root / 'registry.json').read_bytes())
        manifest = dict(source_id='two', revision=revision)
        directory = folder / 'candidate'
        directory.mkdir()
        (directory / 'source-manifest.json').write_text(json.dumps(manifest))
        (directory / 'mihomo.yaml').write_text('approved')
        digest = stage.snapshot_digest(directory)
        directory.rename(folder / digest)
        marker = folder / 'settled.json'
        marker.write_text(json.dumps(dict(digest=digest)))
        value = dict(origins=dict(entry=dict(manifest, accepted=digest)))
        with patch.object(stage, 'source_directory', return_value=self.root):
            self.assertTrue(stage.chain_sources_current({}, value))
            (folder / digest / 'mihomo.yaml').write_text('unaccepted')
            self.assertFalse(stage.chain_sources_current({}, value))
            (folder / digest / 'mihomo.yaml').write_text('approved')
            marker.unlink()
            self.assertFalse(stage.chain_sources_current({}, value))

    def test_explicit_identity_and_saved_single_exit_are_independent(self):
        first = self.plan(**dict(self.request, identity=self.ids[2]))
        current = dict(self.record, chain=first['chain'], egress_requested=self.ids[1])
        self.assertEqual(self.plan('proxy-only', current, action='keep')['chain']['identity'], self.ids[2])
        follow = self.plan(current=current, action='keep', identity='follow')
        self.assertEqual(len(json.loads(follow['first'])['tunnels']), 1)
        self.assertNotIn(b'secret-3', follow['second'])
        with patch.object(routing, 'egress_catalog', return_value=(worker, self.nodes, 'version')):
            with self.assertRaises(ValueError):
                self.plan('proxy-only', current, action='off')
            current['single_egress'] = self.ids[3]
            self.assertEqual(self.plan('proxy-only', current, action='off')['fixed'], self.ids[3])

    def test_chain_uses_the_same_remote_only_catchall_as_normal_rules(self):
        self.source.renderer_settings.return_value = {'remote_only_catchall': True}
        self.base['proxy-groups'][0]['proxies'].append('DIRECT')
        normal = worker.load(worker.render(self.base, {}, {}, remote_only_catchall=True))
        self.assertNotIn('DIRECT', normal['proxy-groups'][0]['proxies'])
        chained = worker.load(self.plan()['second'])
        self.assertEqual(chained['rules'][2:], [*self.base['rules'][:2],
                         'IP-CIDR,9.9.9.0/24,lf-remote,no-resolve', 'MATCH,lf-remote'])
        # A different mixed group remains ambiguous even when the catch-all is pruned.
        self.base['proxy-groups'].append(dict(name='Other', type='select', proxies=['DIRECT', 'Remote']))
        self.base['rules'].insert(0, 'DOMAIN,other.example,Other')
        with self.assertRaisesRegex(ValueError, 'ambiguous chain rules'):
            self.plan()

    def test_stale_invalid_and_ambiguous_selection_fails_before_render(self):
        for change in (dict(binding='0' * 64), dict(exit=self.ids[0]), dict(identity=self.ids[1]),
                       dict(entry=''), dict(exit=None), dict(extra='option')):
            with self.assertRaises(ValueError):
                self.plan(**(self.request | change))
        self.base['proxy-groups'][0].update(type='fallback')
        self.base['proxy-groups'][0]['proxies'].append('DIRECT')
        with self.assertRaisesRegex(ValueError, 'ambiguous'):
            self.plan()
        self.assertTrue(self.plan('proxy-only')['chain'])
        self.nodes[1]['lf-node-alternates'] = self.nodes[0]['lf-node-alternates']
        with self.assertRaisesRegex(ValueError, 'overlapping'):
            self.plan(exit=worker.node_identity(self.nodes[1]), entry=self.ids[0], action='on')
        for change in ({'type': 'hysteria2'}, {'dialer-proxy': 'other'}, {'network': 'kcp'}, {'ech-opts': {}}):
            self.assertFalse(chain.eligible(worker, self.nodes[0] | change))

    def test_automatic_candidates_stay_in_role_and_source(self):
        selected = self.plan(**dict(self.request, identity=self.ids[2]))['chain']
        catalog = (self.public, dict(zip(self.ids, self.nodes)))
        for role in watch.ROLES:
            if not selected.get(role):
                continue
            self.assertEqual(list(watch.candidates(routing, catalog, selected, role, set())), self.ids[3:])
            excluded = routing.node_endpoints([self.nodes[3]])
            self.assertFalse(list(watch.candidates(routing, catalog, selected, role, excluded)))
        self.public['nodes'][-1]['source'] = 'other'
        self.assertFalse(list(watch.candidates(routing, catalog, selected, 'entry', set())))
        self.public['nodes'][-1]['source'] = 'example'
        self.nodes[3]['lf-node-alternates'] = self.nodes[0]['lf-node-alternates']
        self.assertFalse(list(watch.candidates(routing, catalog, selected, 'exit', set())))

    def test_verified_country_allows_city_variation_and_never_uses_a_label(self):
        def record(country, region, city):
            return dict(country={'iso_code': country}, subdivisions=[{'names': {'en': region}}],
                        city={'names': {'en': city}})
        self.assertEqual(chain.location(record('JP', 'Tokyo', 'Shibuya City')), self.tokyo)
        self.assertEqual(chain.location(record('HK', 'Islands', 'Tung Chung')),
                         chain.location({'country': {'iso_code': 'HK'}}))
        for invalid in (None, {}, record('JP', 'Tokyo', ''), record('US', '', 'Portland'),
                        record('ZZ', 'Unknown', 'Unknown')):
            self.assertIsNone(chain.location(invalid))
        for state_code in ('Maine', 'Oregon'):
            city = chain.location(record('US', state_code, 'Portland'))
            self.assertEqual(city['region'], state_code)
        sample = ('13.112.0.11', '2406:da14::11', 'JP')
        changed = ('13.112.0.16', '2406:da14::16', 'JP')
        places = {ip: self.tokyo for ip in (*sample[:2], *changed[:2])}
        self.assertEqual(watch.city_check(sample, places), (self.tokyo, 'initial'))
        self.assertEqual(watch.city_check(changed, places, self.tokyo), (self.tokyo, 'match'))
        foreign = dict(country='US', region='Oregon', city='Portland')
        self.assertEqual(watch.city_check(changed, places, self.osaka), (self.tokyo, 'country-match'))
        self.assertEqual(watch.city_check(changed, places, foreign), (self.tokyo, 'different'))
        self.assertEqual(watch.city_check((*sample[:2], 'US'), places), (None, 'country-mismatch'))
        self.assertEqual(watch.city_check(sample, places | {sample[1]: self.osaka}), (self.tokyo, 'family-mismatch'))
        self.assertEqual(watch.city_check((sample[0], '', 'JP'), places), (self.tokyo, 'initial'))
        for different, reason in ((foreign, 'country-mismatch'), (None, 'missing-v6')):
            self.assertEqual(watch.city_check(sample, places | {sample[1]: different}), (None, reason))
        self.assertEqual(watch.city_check(sample, {}), (None, 'missing-both'))
        selected = self.plan()['chain']
        self.public['nodes'][2]['location'] = self.osaka
        self.places[self.nodes[2]['server']] = self.osaka
        catalog = self.public, dict(zip(self.ids, self.nodes))
        self.assertEqual(list(watch.candidates(routing, catalog, selected, 'exit', set())), [self.ids[3], self.ids[2]])
        self.assertEqual(self.plan(**self.request, exit_backup=[self.ids[2]])['chain']['backups'], {'exit': [self.ids[2]]})
        for location in (foreign, None):
            self.public['nodes'][2].update(name='Tokyo', location=location)
            pool = watch.candidates(routing, (self.public, dict(zip(self.ids, self.nodes))), selected, 'exit', set())
            self.assertEqual(list(pool), [self.ids[3]])
            self.places[self.nodes[2]['server']] = location
            with self.assertRaisesRegex(ValueError, 'invalid chain backup'):
                self.plan(**self.request, exit_backup=[self.ids[2]])

    def test_reserves_run_last_and_cannot_be_borrowed_or_relabelled(self):
        entry, exit_id, reserve, auto = self.ids
        selected = self.plan(**self.request, entry_backup=[reserve])['chain']
        self.assertEqual(selected['backups'], {'entry': [reserve]})
        catalog = (self.public, dict(zip(self.ids, self.nodes)))
        self.assertEqual(list(watch.candidates(routing, catalog, selected, 'entry', set())), [auto, reserve])
        self.assertEqual(list(watch.candidates(routing, catalog, selected, 'exit', set())), [auto])
        for choices in ([entry], [exit_id], [auto, auto], ['f' * 64], 'secret'):
            with self.assertRaises(ValueError):
                self.plan(**self.request, entry_backup=choices)
        with self.assertRaises(ValueError):
            self.plan(**self.request, entry_backup=[reserve], exit_backup=[reserve])
        current = self.record | {'chain': selected}
        cleared = self.plan(current=current, action='keep', entry_backup=[])['chain']
        self.assertNotIn('backups', cleared)
        self.assertEqual(self.plan('proxy-only', current, action='keep')['chain']['backups'], selected['backups'])
        self.nodes[3].update(server=self.nodes[2]['server'])
        self.assertEqual(list(watch.candidates(routing, catalog, selected, 'entry', set())), [reserve])
        self.assertFalse(list(watch.candidates(routing, catalog, selected, 'exit', set())))

    def test_same_logical_server_cannot_fill_two_roles_after_repinning(self):
        self.nodes[0]['lf-source-server'] = 'node.example.'
        self.nodes[1]['lf-source-server'] = 'NODE.example'
        ids = [worker.node_identity(node) for node in self.nodes]
        with self.assertRaisesRegex(ValueError, 'overlapping chain endpoints'):
            self.plan(action='on', entry=ids[0], exit=ids[1])
        selected = self.plan(action='on', entry=ids[0], exit=ids[2])['chain']
        catalog = chain.catalog(routing, self.settings, {'root': self.root}, self.record)
        self.assertEqual(list(watch.candidates(routing, catalog, selected, 'exit', set())), [ids[3]])

    def test_original_city_survives_two_promotions_and_watcher_restart(self):
        entry, exit_id, reserve, auto = self.ids
        selected = self.plan(**self.request, entry_backup=[reserve])['chain']
        record = self.record | {'chain': selected}
        with patch.object(routing, 'chain_tool', return_value=chain):
            monitor = watch.Watch(dict(self.settings, authorization_tool='auth'), routing)
        monitor.reset(record, ['entry', 'core'])
        samples = dict.fromkeys(('entry', 'exit'), ('13.112.0.11', '2406:da14::11', 'JP'))
        monitor.remember(dict(entry=self.tokyo, exit=self.osaka), samples)
        for next_id in (auto, reserve):
            with patch.dict(os.environ, LF_CHAIN_CHECK_FD='32'):
                plan = self.plan(current=record, action='on', entry=next_id, exit=exit_id)
            record['chain'] = plan['chain']
            self.assertEqual(record['chain']['anchors'], {'entry': entry})
            self.assertEqual(record['chain']['backups'], {'entry': [reserve]})
            monitor.reset(record, ['next', 'next'])
            monitor.remember(dict(entry=self.osaka, exit=self.tokyo), samples)
            self.assertEqual(monitor.cities, dict(entry=self.tokyo, exit=self.osaka))
        self.assertEqual((self.root / 'chain-cities.json').stat().st_mode & 0o777, 0o600)
        manual = self.plan(current=record, action='on', entry=auto, exit=exit_id)['chain']
        self.assertNotIn('anchors', manual)
        self.assertNotIn('backups', manual)
        self.assertEqual(chain.baselines(self.settings, manual), dict(exit=self.osaka))
        chain.cleanup(dict(self.settings, runtime=self.root, chain={'runtime': self.root/'entry'}))
        self.assertEqual(chain.baselines(self.settings, selected), {})

    def watcher(self, **choices):
        selected = self.plan(**self.request, **choices)['chain']
        record = dict(self.record, chain=selected, routing_phase='ready', routing_requested='rules')
        settings = dict(self.settings, authorization_tool='auth', source_settings=self.root / 'source')
        settings['source_settings'].write_text(json.dumps({'root': str(self.root)}))
        (self.root / 'intent').write_text('proxy')
        (self.root / 'status').write_text('proxy')
        routing.atomic(self.root / 'health.json', dict(ok=True, core_stamp='core', routing_epoch=2))
        stamp = ['entry', 'core']
        self.enterContext(patch.object(routing, 'chain_tool', return_value=chain))
        self.enterContext(patch.object(routing, 'binding', return_value=record))
        self.enterContext(patch.object(watch, 'current_stamp', return_value=stamp))
        self.enterContext(patch.object(watch, 'trial', side_effect=lambda *_: nullcontext()))
        self.enterContext(patch.object(routing, 'transition_locks', return_value=nullcontext()))
        self.enterContext(patch('builtins.print'))
        return watch.Watch(settings, routing)

    def test_split_city_entry_yields_to_a_verified_reserve_without_waiting_for_the_next_baseline(self):
        entry, exit_id, reserve, auto = self.ids
        monitor = self.watcher(entry_backup=[reserve])
        def sample(index):
            return (f'13.112.0.{index}', f'2406:da14::{index}', 'JP')
        for index in range(1, 5):
            self.places.update(dict.fromkeys(sample(index)[:2], self.tokyo))
        self.places[sample(1)[1]] = self.osaka
        self.places.update(dict.fromkeys(sample(3)[:2], self.osaka))
        calls = []
        online = True
        def measure(_settings, _chain, _policy, outer, inner, *, baseline):
            self.assertEqual(baseline, online)
            index = self.nodes.index(outer) + 1
            calls.append((index, bool(inner)))
            if index == 1 and not online:
                return watch.Probe(None, 'dial', 'dial')
            if index == 4 and inner:
                return watch.Probe(None, 'ok', 'ok', 'unavailable')
            return watch.Probe(sample(2 if inner else index), 'ok', 'ok', 'ok' if inner else 'skip')
        self.enterContext(patch.object(watch, 'observe', side_effect=measure))
        monitor.tick()
        self.assertEqual(routing.read(self.root/'chain-watch.json')['result'], 'ready')
        self.assertEqual(routing.read(self.root/'chain-checks.json')['city_issues'], {'entry': 'family-mismatch'})
        self.assertEqual(monitor.cities, dict(entry=self.tokyo, exit=self.tokyo))
        online = False
        (self.root / 'status').write_text('blocked')
        routing.atomic(self.root / 'health.json', dict(ok=False, failure_streak=2, core_stamp='core', routing_epoch=2))
        self.assertIsNone(monitor.tick())
        self.assertIsNone(monitor.tick())
        self.assertIn((4, True), calls)
        self.assertNotIn((3, False), calls)
        self.assertEqual(routing.read(self.root/'chain-watch.json')['result'], 'unavailable')
        mode, request, proof = monitor.tick()
        self.assertEqual((mode, request['entry'], request['exit']), ('rules', reserve, exit_id))
        self.assertIn((3, True), calls)
        self.assertEqual(proof['reference']['entry'], sample(3))
        self.assertEqual(proof['chain']['entry'], entry)
        self.assertNotIn(str(sample(3)[0]), json.dumps(request))
        self.assertNotIn(auto, json.dumps(request))

    def test_incomplete_baselines_back_off_and_health_changes_interrupt_the_delay(self):
        monitor = self.watcher()
        now = self.enterContext(patch.object(watch, 'clock', return_value=100))
        sample = ('13.112.0.11', '2406:da14::11', 'JP')
        self.places[sample[0]] = self.tokyo
        observe = self.enterContext(patch.object(watch, 'observe', return_value=watch.Probe(sample, 'ok', 'ok')))
        for number, delay in enumerate((30, 60, 120, 240, 300, 300), 1):
            monitor.tick()
            report = routing.read(self.root / 'chain-watch.json')
            self.assertEqual(report['result'], 'unknown-city' if number == 1 else 'unavailable')
            self.assertEqual(report['next_retry'] - report['at'], delay)
            self.assertFalse(monitor.reference)
            now.return_value += delay - 1
            monitor.tick()
            self.assertEqual(observe.call_count, 2 * number)
            if number < 6:
                now.return_value += 1
            observe.return_value = watch.Probe(None, 'timeout', 'timeout')
        (self.root / 'status').write_text('blocked')
        proof = dict(ok=False, failure_streak=2, core_stamp='core', routing_epoch=2)
        routing.atomic(self.root / 'health.json', proof | dict(reason='node'))
        monitor.tick()
        monitor.tick()
        self.assertEqual(routing.read(self.root / 'chain-watch.json')['result'], 'unobserved')
        self.assertEqual(observe.call_count, 14)
        routing.atomic(self.root / 'health.json', proof | dict(reason='dns'))
        monitor.tick()
        self.assertEqual(observe.call_count, 14)
        (self.root / 'status').write_text('proxy')
        routing.atomic(self.root / 'health.json', proof | dict(ok=True))
        self.places[sample[1]] = self.osaka
        observe.return_value = watch.Probe(sample, 'ok', 'ok')
        monitor.tick()
        report = routing.read(self.root / 'chain-watch.json')
        self.assertEqual(report['result'], 'ready')
        self.assertNotIn('next_retry', report)
        self.assertEqual(monitor.next_sample, now.return_value + 300)

    def test_manual_operation_after_live_observation_preempts_trial(self):
        monitor = self.watcher()
        sample = ('13.112.0.11', '2406:da14::11', 'JP')
        self.places.update(dict.fromkeys(sample[:2], self.tokyo))
        observe = self.enterContext(patch.object(watch, 'observe', return_value=watch.Probe(sample, 'ok', 'ok')))
        monitor.tick()
        observe.return_value = watch.Probe(None, 'timeout', 'timeout')
        (self.root / 'status').write_text('blocked')
        routing.atomic(self.root / 'health.json', dict(ok=False, failure_streak=3, core_stamp='core', routing_epoch=2))
        def operator(_):
            with (self.root / 'operator.lock').open('a') as lock:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                (self.root / 'intent').write_text('direct')
        with patch.object(watch.time, 'sleep', side_effect=operator) as handoff:
            monitor.tick()
            self.assertIsNone(monitor.tick())
            handoff.assert_called_once()
        watch.trial.assert_not_called()
        self.assertEqual(observe.call_count, 4)

    def test_helper_timeout_does_not_blame_a_hop_or_repeat_each_tick(self):
        monitor = self.watcher()
        with patch.object(watch, 'observe', side_effect=subprocess.TimeoutExpired('helper', 6)) as observe:
            with self.assertRaises(subprocess.TimeoutExpired):
                monitor.tick()
            calls = observe.call_count
            monitor.tick()
            self.assertEqual(observe.call_count, calls)
        report = routing.read(self.root / 'chain-watch.json')
        self.assertEqual(report['result'], 'unavailable')
        self.assertIsNone(report['role'])
        self.assertEqual(report['next_retry'] - report['at'], 30)
        self.assertFalse((self.root / 'chain-fault.json').exists())

    def test_identity_proof_for_a_previous_guest_is_not_a_healthy_baseline(self):
        monitor = self.watcher(identity=self.ids[2])
        record = routing.binding(self.settings)
        stamp = ['entry', 'core']
        monitor.reset(record, stamp)
        proof = dict(boot_id='boot', digest='snapshot', authorization_epoch='1',
                     core_stamp='core', entry_stamp='entry', routing_epoch=2)
        with patch.object(watch, 'clock', return_value=100):
            for change, expected in (({}, True), (dict(core_stamp='old'), False),
                                     (dict(entry_stamp='old'), False), (dict(until=123), False)):
                identity = dict(proof, until=115) | change
                with patch.object(routing, 'read', side_effect=[dict(proof, ok=True), identity]):
                    self.assertEqual(monitor.health_state(record, stamp), ('proxy', expected))

    def test_ipv4_only_reference_can_gain_but_never_lose_a_confirmed_family(self):
        monitor = self.watcher()
        v4, v6 = '13.112.0.11', '2406:da14::11'
        self.places.update({v4: self.tokyo, v6: self.osaka})
        single = watch.decode_probe(dict(ipv4='ok', ipv6='no-ipv6-session', dns='ok',
                                         sample=[v4, '', 'JP']), require_dns=True)
        observe = self.enterContext(patch.object(watch, 'observe', return_value=single))
        monitor.tick()
        self.assertEqual(routing.read(self.root / 'chain-watch.json')['result'], 'ready-ipv4')
        self.assertEqual(routing.read(self.root / 'chain-checks.json')['checks'],
                         {'entry': 'ok-ipv4', 'exit': 'ok-ipv4'})
        self.assertEqual(monitor.ipv4_only, {'entry', 'exit'})
        monitor.epoch = None
        observe.return_value = watch.Probe((v4, v6, 'JP'), 'ok', 'ok', 'ok')
        monitor.tick()
        self.assertEqual(routing.read(self.root / 'chain-watch.json')['result'], 'ready')
        self.assertFalse(monitor.ipv4_only)
        monitor.epoch = None
        observe.return_value = single
        monitor.tick()
        self.assertEqual(routing.read(self.root / 'chain-watch.json')['result'], 'unavailable')
        self.assertFalse(monitor.reference)
        self.assertFalse(monitor.ipv4_only)
        for path in ('chain-cities.json', 'chain-checks.json', 'chain-watch.json'):
            for address in (v4, v6):
                self.assertNotIn(address, (self.root / path).read_text())

    def test_independent_entry_rechecks_its_own_exit_before_promotion(self):
        self.nodes.append(dict(self.nodes[-1], server='1.1.1.5', name='spare'))
        self.places['1.1.1.5'] = self.tokyo
        public = chain.catalog(routing, self.settings, {'root': self.root}, self.record)[0]
        entry, system, identity, dedicated, spare = [n['id'] for n in public['nodes']]
        selected = self.plan(action='on', entry=entry, exit=system, identity=identity, identity_entry=dedicated,
                             identity_entry_backup=[spare])['chain']
        record = dict(self.record, chain=selected, routing_phase='ready', routing_requested='rules')
        settings = dict(self.settings, authorization_tool='auth', source_settings=self.root / 'source',
                        exit_probe={'tool': 'probe'})
        settings['source_settings'].write_text(json.dumps({'root': str(self.root)}))
        (self.root / 'intent').write_text('proxy')
        (self.root / 'status').write_text('proxy')
        routing.atomic(self.root / 'health.json', dict(ok=True, core_stamp='core', routing_epoch=2))
        stamp = ['entry', 'core']
        self.enterContext(patch.object(routing, 'chain_tool', return_value=chain))
        self.enterContext(patch.object(routing, 'binding', return_value=record))
        self.enterContext(patch.object(watch, 'current_stamp', return_value=stamp))
        self.enterContext(patch.object(routing, 'transition_locks', return_value=nullcontext()))
        self.enterContext(patch('builtins.print'))
        monitor = watch.Watch(settings, routing)
        monitor.reset(record, stamp)
        def sample(index):
            return (f'13.112.0.{index}', f'2406:da14::{index}', 'JP')
        for index in range(1, 6):
            self.places.update(dict.fromkeys(sample(index)[:2], self.tokyo))
        monitor.cities = dict.fromkeys(watch.ROLES, self.tokyo)
        monitor.reference = {role: sample(i) for i, role in enumerate(watch.ROLES, 1)}
        monitor.until = watch.clock() + 900
        calls = []
        def measure(_settings, _chain, _policy, outer, inner, *, baseline):
            self.assertFalse(baseline)
            first = self.nodes.index(outer) + 1
            last = self.nodes.index(inner) + 1 if inner else None
            calls.append((first, last))
            if first == 4:
                return watch.Probe(None, 'dial', 'dial')
            return watch.Probe(sample(last or first), 'ok', 'ok', 'ok' if inner else 'skip')
        self.enterContext(patch.object(watch, 'observe', side_effect=measure))
        monitor.failures = 1
        mode, request, proof = monitor.tick()
        self.assertEqual((mode, request['entry'], request['exit']), ('rules', entry, system))
        self.assertEqual((request['identity_entry'], request['identity']), (spare, identity))
        self.assertCountEqual(calls, [(1, None), (1, 2), (4, None), (4, 3), (5, None), (5, 3)])
        self.assertEqual(proof['reference']['identity_entry'], sample(5))
        self.assertEqual(proof['reference']['identity'], sample(3))
        self.assertEqual(self.source.preview_lease.call_args.args[4], [(4, '1.1.1.5', 'tcp', 8443)])
        self.assertFalse(monitor.excluded['entry'] & routing.chain_peers(self.nodes[3]))
        self.assertTrue(monitor.excluded['entry'] >= routing.chain_peers(self.nodes[2]))

    def test_retry_only_the_verified_blocked_route_after_persistent_node_failures(self):
        settings = dict(self.settings, authorization_tool='auth', systemctl='systemctl')
        self.enterContext(patch.object(routing, 'chain_tool', return_value=chain))
        monitor = watch.Watch(settings, routing)
        record = dict(self.record, routing_phase='ready', chain=self.request)
        selected = self.enterContext(patch.object(routing, 'binding', return_value=record))
        self.enterContext(patch.object(routing, 'transition_locks', return_value=nullcontext()))
        self.enterContext(patch.object(watch, 'current_core', return_value='core'))
        restart = self.enterContext(patch.object(subprocess, 'run'))
        self.enterContext(patch('builtins.print'))
        (self.root / 'status').write_text('blocked')
        proof = dict(ok=False, reason='node', failure_stage='leaf-unavailable', core_stamp='core',
                     failure_streak=5, routing_epoch=2, monotonic_seconds=watch.clock())
        dns_failure = dict(reason='dns', failure_stage='validator-dns', failure_stages=['mixed-request', 'validator-dns'],
                           managed_dns_ok=False)
        for invalid in (dict(reason='dns'), dict(failure_stage='node-auth'), dict(core_stamp='other'),
                        dict(dns_failure, managed_dns_ok=True), dict(dns_failure, failure_stages=['validator-dns']),
                        dict(ok=True), dict(failure_streak=4), dict(routing_epoch=1),
                        dict(monotonic_seconds=watch.clock()-60)):
            routing.atomic(self.root / 'health.json', proof | invalid)
            monitor.retry_current(record)
        routing.atomic(self.root / 'health.json', proof)
        selected.return_value = dict(record, routing_epoch=3)
        monitor.retry_current(record)
        selected.return_value = record
        self.source.speed_binding.return_value = None
        monitor.retry_current(record)
        self.source.speed_binding.return_value = 'active'
        monitor.retry_current(dict(record, pending_comparison=True))
        (self.root / 'status').write_text('proxy')
        monitor.retry_current(record)
        restart.assert_not_called()
        (self.root / 'status').write_text('blocked')
        monitor.retry_current(record)
        routing.atomic(self.root / 'health.json', proof | dns_failure)
        monitor.retry_current(record)
        restart.assert_called_once()
        self.assertEqual(restart.call_args.args[0],
                         ['systemctl', '--no-block', 'try-restart', 'mihomo.service', 'mihomo-entry.service'])
        routing.atomic(self.root / 'last-guest-retry.json', dict(at=watch.clock()-601))
        selected.return_value = dict(record, chain=None)
        monitor.retry_current(selected.return_value)
        restart.assert_called_once()
        selected.return_value = record
        monitor.retry_current(record)
        self.assertEqual(restart.call_count, 2)
        routing.atomic(self.root / 'last-guest-retry.json', dict(at=watch.clock()-601))
        selected.return_value = dict(record, chain=None)
        routing.atomic(self.root / 'health.json', proof)
        monitor.retry_current(selected.return_value)
        self.assertEqual(restart.call_args.args[0], ['systemctl', '--no-block', 'try-restart', 'mihomo.service'])

    def test_probe_journal_explains_incomplete_and_rotating_paths_without_addresses(self):
        addresses = ['8.8.8.8', '2001:4860:4860::8888', 'US']
        valid = dict(ipv4='ok', ipv6='ok', sample=addresses)
        report = watch.decode_probe(valid)
        self.assertEqual(report.sample, tuple(addresses))
        for dns in (None, 'unavailable', 'not-a-status'):
            self.assertIsNone(watch.decode_probe(dict(valid, dns=dns), require_dns=True).sample)
        self.assertEqual(watch.decode_probe(dict(valid, dns='ok'), require_dns=True).sample, report.sample)
        partial = watch.decode_probe(dict(valid, ipv6='timeout'))
        self.assertIsNone(partial.sample)
        for bad in (dict(valid, ipv6='private-node'), dict(valid, sample=addresses[:2]), {},
                    dict(valid, sample=['127.0.0.1', *addresses[1:]]),
                    dict(valid, sample=[addresses[0], '::ffff:8.8.8.8', 'US']),
                    dict(valid, ipv6='no-ipv6-session'), dict(valid, sample=[addresses[0], '', 'US'])):
            with self.assertRaises(ValueError):
                watch.decode_probe(bad)
        with patch.object(routing, 'chain_tool', return_value=chain):
            monitor = watch.Watch(dict(self.settings, state=self.root, authorization_tool='auth'), routing)
        monitor.reset(dict(self.record, chain=self.plan()['chain']), ['service/42', '56'])
        monitor.reference = {'entry': tuple(addresses)}
        with patch('builtins.print') as output:
            for _ in range(2):
                monitor.probe_status('baseline', 'entry', partial, {})
                for reason in ('timeout', 'timeout', 'private-node'):
                    failed = watch.decode_probe(dict(valid, dns='unavailable', dns_reason=reason), require_dns=True)
                    self.assertIsNone(failed.sample)
                    monitor.probe_status('baseline', 'exit', failed, {})
            monitor.probe_status('candidate', 'entry', watch.decode_probe(
                dict(valid, sample=[addresses[0], '2001:4860:4860::8844', 'DE'])), {addresses[0]: self.tokyo})
        self.assertEqual(output.call_count, 6)
        lines = str(output.call_args_list)
        self.assertEqual(lines.count('dns_reason=timeout'), 2)
        self.assertNotIn('private-node', lines)
        self.assertIn('role=entry ipv4=ok ipv6=timeout comparison=incomplete', lines)
        self.assertIn('comparison=ipv6+country', lines)
        self.assertIn('city=missing-v6', lines)
        for private in (*addresses, '8844', 'DE', 'Tokyo', 'Shibuya'):
            self.assertNotIn(private, lines)

    def test_chain_trial_permits_one_short_entry_comparison_only_in_c(self):
        boundary = self.plan()['boundary']
        for blocked in (False, True):
            guard, post = chain.host_filter(self.settings, boundary, True, blocked=blocked)
            self.assertEqual(guard.count('timeout 7s; size 1;'), 2 if blocked else 0)
            self.assertEqual(any('@trial4' in line for line in post), blocked)
            self.assertEqual(any('@trial6' in line for line in post), blocked)
            self.assertEqual(guard.count('timeout 24s; size 48;'), 2)
            self.assertTrue(any('@preview4' in line for line in post))
            self.assertTrue(any('@preview6' in line for line in post))
            self.assertNotIn('1.1.1.2 tcp dport 8443 accept', guard)

    def test_off_revokes_entry_and_probes_before_files_disappear(self):
        plan = self.plan()
        record = dict(self.record, routing_requested='rules', routing_phase='ready', chain=plan['chain'])
        boundary = self.root / 'chain-boundary.json'
        boundary.write_bytes(chain.encode(plan['boundary']))
        with patch.object(routing, 'binding', return_value=record), patch.object(routing, 'chain_tool', return_value=chain):
            self.assertIn('@trial4', routing.firewall(self.settings, 'blocked'))
            (self.root / 'chain-stopping').touch()
            stopping = routing.firewall(self.settings, 'blocked')
            self.assertNotIn('@trial', stopping)
            self.assertNotIn('8443 accept', stopping)
            self.assertIn('iifname "lf-entry-wan" counter drop', stopping)
            self.assertIn('iifname "Mihomo" ct direction original counter drop', stopping)
            boundary.unlink()
            self.assertEqual(routing.firewall(self.settings, 'blocked'), stopping)

    def test_preview_protects_running_exits_their_reserves_and_aliases(self):
        first, second, third, reserve = self.ids
        selected = self.plan(**self.request, identity=third, exit_backup=[reserve])['chain']
        record = dict(self.record, chain=selected)
        catalog = self.public, dict(zip(self.ids, self.nodes))
        self.assertEqual(probe.preview_nodes(routing, record, catalog, self.request),
                         (self.nodes[0], self.nodes[1]))
        for denied in (second, third, reserve):
            with self.assertRaisesRegex(ValueError, 'overlapping'):
                probe.preview_nodes(routing, record, catalog, dict(self.request, entry=denied, exit=first))
        with self.assertRaisesRegex(ValueError, 'overlapping'):
            probe.preview_nodes(routing, self.record, catalog, dict(self.request, exit=first))
        with self.assertRaisesRegex(ValueError, 'catalog-changed'):
            probe.preview_nodes(routing, record, catalog, dict(self.request, binding='0' * 64))
        self.nodes[0]['lf-node-alternates'].append(self.nodes[2]['server'])
        with self.assertRaisesRegex(ValueError, 'overlapping'):
            probe.preview_nodes(routing, record, catalog, self.request)

    def test_live_diagnosis_does_not_blame_an_exit_behind_a_failed_entry(self):
        timeout = watch.Probe(None, 'timeout', 'dial')
        ok = watch.Probe(('8.8.8.8', '2606:4700:4700::1111', 'US'), 'ok', 'ok')
        failed = dict(entry=timeout, exit=timeout, identity=timeout)
        self.assertEqual(watch.path_checks(failed), dict(entry='unreachable', exit='upstream', identity='upstream'))
        self.assertEqual(watch.path_checks(dict(failed, identity_entry=ok)),
                         dict(entry='unreachable', exit='upstream', identity='unreachable', identity_entry='ok'))
        self.assertEqual(watch.path_checks(dict(failed, entry=ok, exit=ok, identity_entry=timeout)),
                         dict(entry='ok', exit='ok', identity='upstream', identity_entry='unreachable'))
        refused = watch.decode_probe(dict(ipv4='dial', ipv6='no-ipv6-session'))
        self.assertEqual(watch.path_checks(dict(failed, entry=ok, exit=ok, identity_entry=refused)),
                         dict(entry='ok', exit='ok', identity='upstream', identity_entry='unreachable'))
        self.assertEqual(watch.path_checks(dict(entry=refused, exit=timeout)),
                         dict(entry='unreachable', exit='upstream'))
        self.assertEqual(watch.path_checks(dict(entry=watch.Probe(None, 'invalid-country', 'no-ipv6-session'))),
                         dict(entry='incomplete'))
        self.assertEqual(watch.path_checks(dict(failed, entry=ok, identity=ok)),
                         dict(entry='ok', exit='unreachable', identity='ok'))
        self.assertEqual(watch.path_checks(dict(entry=ok, exit=watch.Probe(None, 'timeout', 'ok'),
                                                identity=watch.Probe(None, 'ok', 'timeout'))),
                         dict(entry='ok', exit='ipv4-timeout', identity='ipv6-timeout'))
        self.assertEqual(watch.path_checks(dict(entry=ok, exit=watch.Probe(None, 'ok', 'ok', 'unavailable'),
                                                identity=watch.Probe(None, 'ok', 'invalid-country'))),
                         dict(entry='ok', exit='dns', identity='ipv6'))
        with patch.object(routing, 'chain_tool', return_value=chain):
            monitor = watch.Watch(dict(self.settings, authorization_tool='auth'), routing)
        record = dict(self.record, chain=self.plan()['chain'])
        with patch('builtins.print') as log:
            monitor.diagnose(record, 'baseline', watch.path_checks(failed))
            self.assertFalse((self.root / 'chain-fault.json').exists())
            monitor.diagnose(record, 'live', watch.path_checks(failed))
        self.assertIn('role=entry', str(log.call_args))
        self.assertNotIn(self.ids[0], str(log.call_args))
        self.assertEqual(routing.read(self.root / 'chain-fault.json')['node'], self.ids[0])

    def test_stale_comparison_cannot_reverse_manual_routing_or_off(self):
        settings = dict(self.settings, state=self.root, authorization_tool='auth')
        live = dict(self.record, chain=self.plan()['chain'], routing_phase='ready')
        stamp = ['service/42', '56']
        proof = dict(chain=live['chain'], epoch=live['routing_epoch'], stamp=stamp, at=99, mode='blocked')
        self.enterContext(patch.object(watch, 'clock', return_value=100))
        self.enterContext(patch.object(watch, 'current_stamp', return_value=stamp))
        self.enterContext(patch.object(watch, 'confirmation', return_value=proof))
        (self.root / 'status').write_text('blocked')
        (self.root / 'intent').write_text('proxy')
        watch.validate_request(settings, routing, live)
        for changed in (dict(routing_epoch=3), dict(chain=self.plan(**dict(self.request, exit=self.ids[2]))['chain']),
                        dict(routing_phase='verifying')):
            with self.assertRaisesRegex(ValueError, 'obsolete'):
                watch.validate_request(settings, routing, live | changed)
        for changed in (dict(at=95), dict(at=101), dict(stamp=['service/41', '56']),
                        dict(stamp=['service/42', '57']), dict(mode='proxy')):
            with patch.dict(proof, changed), self.assertRaisesRegex(ValueError, 'obsolete'):
                watch.validate_request(settings, routing, live)
        (self.root / 'intent').write_text('direct')
        with self.assertRaisesRegex(ValueError, 'obsolete'):
            watch.validate_request(settings, routing, live)

    def test_chain_second_comparison_keeps_both_families_and_country_mandatory(self):
        first = ['8.8.8.8', '2001:4860:4860::8888', 'US']
        second = ['9.9.9.9', '2606:4700:4700::1111', 'CA']
        self.assertIsNone(watch.observation(first[:2]))
        self.assertIsNone(watch.observation([*second[:2], 'XX']))
        entry, output = self.root / 'entry', self.root / 'chain'
        entry.mkdir()
        output.mkdir()
        (entry / 'mihomo.yaml').write_text('{"proxies":[{"name":"a"}]}')
        (output / 'mihomo.yaml').write_text('{"proxies":[{"name":"b"}],"lf-private-targets":{}}')
        (self.root / 'intent').write_text('proxy')
        (self.root / 'status').write_text('blocked')
        settings = dict(state=self.root, runtime=self.root, chain={'runtime':entry})
        trial = dict(pending_comparison=True, routing_epoch=4, routing_phase='verifying')
        proof = dict(epoch=3, reference=dict(entry=first, exit=second), until=watch.clock() + 60)
        self.enterContext(patch.object(routing, 'chain_tool', return_value=chain))
        self.enterContext(patch.object(watch, 'confirmation', return_value=proof))
        def verify(value):
            def observe(_settings, _chain, _policy, _entry, node):
                return watch.Probe(tuple(first) if node is None else value, 'ok', 'ok')
            with patch.object(watch, 'observe', side_effect=observe):
                watch.confirm(settings, routing, trial.copy())
        for change in (None, (*second[:2], 'US'), (first[0], *second[1:]),
                       (second[0], first[1], second[2])):
            with self.assertRaisesRegex(ValueError, 'did not match'):
                verify(change)
            self.assertFalse((self.root / 'authorize-window').exists())
        (self.root / 'intent').write_text('direct')
        with self.assertRaisesRegex(ValueError, 'invalid chain trial'):
            verify(tuple(second))
        (self.root / 'intent').write_text('proxy')
        verify(tuple(second))
        self.assertTrue((self.root / 'authorize-window').exists())
        self.assertNotIn('pending_comparison', routing.read(self.root / 'routing.json'))

    def test_service_instance_and_both_configurations_bind_the_proof(self):
        record = dict(self.record, chain=self.plan()['chain'], chain_snapshot='digest')
        proof = dict(chain=record['chain'], digest='digest', entry_stamp='service/42')
        with patch.object(authorization, 'entry_stamp', return_value='service/42'):
            self.assertTrue(authorization.chain_proof(record, proof))
            for changed in (dict(chain={}), dict(entry_stamp='service/41'), dict(digest='other')):
                self.assertFalse(authorization.chain_proof(record, proof | changed))

    def test_identity_failure_does_not_change_the_system_lease(self):
        directory = self.root / 'proxy-mode'
        directory.mkdir()
        selection = dict(self.record, chain=self.plan()['chain'], isolation_backend='microvm', routing_phase='ready',
                         routing_applied='rules', routing_requested='rules', routing_consistent=True)
        policy = dict(selection, mode='proxy', policy_version=4, authorization_lease_seconds=60)
        lease = dict(policy, until=150, entry_stamp='service/43', core_stamp='56',
                     digest='a' * 64, authorization_epoch='0')
        (directory / 'state.json').write_text(json.dumps(policy))
        (directory / 'authorization.json').write_text(json.dumps(lease))
        self.enterContext(patch.object(state, 'routing_view', side_effect=lambda *args: selection.copy()))
        self.enterContext(patch.object(state, 'enforcement_reasons', return_value=[]))
        self.enterContext(patch.object(state, 'current_entry', side_effect=lambda stamp: stamp == 'service/43'))
        proof = self.root / 'mihomo-identity-health/status.json'
        proof.parent.mkdir()
        for override, ready in ((None, False), ({'until': 100}, False), ({'until': 122}, True),
                                ({'until': 111, 'routing_epoch': 1}, False),
                                ({'until': 110, 'core_stamp': '57'}, False),
                                ({'until': 109, 'entry_stamp': 'service/41'}, False)):
            if override is not None:
                proof.write_text(json.dumps(lease | override))
            current = state.readiness(self.root, now=100, path='strict', boot_id='boot')
            self.assertEqual(current['identity_ready'], ready, current['reasons'])
            self.assertTrue(current['ready'])
            self.assertEqual(current['authorization_lease']['remaining'], 50)

    def test_broker_only_reports_known_preflight_refusals(self):
        cases = [(b'proxy routing: ambiguous-chain-rules\n', 'ambiguous-chain-rules'),
                 (b'proxy routing: overlapping-chain-endpoints\n', 'overlapping-chain-endpoints'),
                 (b'proxy routing: chain-catalog-changed\n', 'chain-catalog-changed'),
                 (b'proxy routing: secret-node\n', 'chain-preflight-failed'),
                 (b'proxy routing: chain-node-unavailable\nsecret-node\n', 'chain-preflight-failed')]
        for stderr, expect in cases:
            refused = subprocess.CompletedProcess([], 65, stderr=stderr)
            with patch.object(broker.subprocess, 'run', return_value=refused), patch.object(broker.syslog, 'syslog') as log:
                with self.assertRaisesRegex(broker.Refused, f'^{expect}$'):
                    broker.run_control({'control': 'proxy-control'}, 'desktop-chain', 'rules')
                log.assert_called_once_with(broker.syslog.LOG_NOTICE, f'mihomo chain preflight mode=rules result={expect}')
                with self.assertRaisesRegex(broker.Refused, '^egress-selection-changed$'):
                    broker.run_control({'control': 'proxy-control'}, 'desktop-fixed', self.ids[0])

    def test_broker_rejects_incomplete_or_unbound_requests(self):
        args = dict(action='proxy.routing', mode='rules', chain='on', entry=self.ids[0], exit=self.ids[1],
                    identity=self.ids[2], binding=self.public['binding'])
        approve = Mock(return_value=Mock(return_value={}))
        with patch.object(broker, 'run_control') as control:
            for key in ('entry', 'exit', 'binding'):
                with self.assertRaises(broker.Refused):
                    broker.dispatch({}, {k: v for k, v in args.items() if k != key}, approve)
            control.assert_not_called()
            broker.dispatch({}, args, approve)
            approve.assert_not_called()
            self.assertIs(control.call_args.kwargs['route_approval'], approve)
            self.assertEqual(control.call_args.args, ({}, 'desktop-chain', 'rules'))
            self.assertEqual(json.loads(control.call_args.kwargs['environment']['LF_CHAIN_REQUEST']),
                             dict(self.request, identity=self.ids[2]))
            for invalid in (None, 'secret', [self.ids[3], self.ids[3]], ['secret']):
                with self.assertRaises(broker.Refused):
                    broker.dispatch({}, dict(args, entry_backup=invalid), approve)
            broker.dispatch({}, dict(args, entry_backup=[self.ids[3]]), approve)
            self.assertEqual(json.loads(control.call_args.kwargs['environment']['LF_CHAIN_REQUEST']),
                             dict(self.request, identity=self.ids[2], entry_backup=[self.ids[3]]))


class SpeedTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.cfg = {'state': str(self.root), 'authorization_tool': 'auth', 'runtime': str(self.root),
                    'exit_probe': dict(core='core', uid=10, gid=11), 'uplinks': ['wan'],
                    'policies': {'proxy-only': self.root / 'policy'}, 'real_dns_port': 12053}
        (self.root / 'policy').write_text('{"lf-private-targets":{}}')
        self.route = Mock()
        self.route.module.return_value.speed_binding.return_value = 'a' * 64
        self.route.view.return_value = {'routing_applied': 'rules'}
        self.route.transition_locks.side_effect = lambda _: nullcontext('source')
        self.request = dict(generation='a' * 64, name='node / +', direction='download', sample='batch')
        a, b = socket.socketpair()
        self.peer, self.client = self.enterContext(a), self.enterContext(b)

    def test_chain_measurement_flushes_before_exit_and_tolerates_broker_disconnect(self):
        self.client.settimeout(1)
        routing.measurement_reply(self.peer.fileno(), {'delay': 23})
        self.assertEqual(self.client.recv(64), b'{"delay": 23}\n')
        self.client.close()
        routing.measurement_reply(self.peer.fileno(), {'error': 'controller-denied'})

    def test_cancelling_one_preview_leaves_overlapping_leases_intact(self):
        cfg = dict(self.cfg, ipv6=True, nft='nft')
        endpoints = {(4, '1.1.1.1', 'tcp', 443)}
        with patch.object(subprocess, 'run') as nft, ExitStack() as slow:
            probe.preview_lease(cfg, chain, False, True, endpoints, slow)
            with ExitStack() as cancelled:
                probe.preview_lease(cfg, chain, False, True, endpoints | {(4, '8.8.8.8', 'tcp', 443)}, cancelled)
            script = nft.call_args.kwargs['input']
            self.assertIn('destroy element inet lf_filter recovery_probe4', script)
            self.assertIn('8.8.8.8', script)
            self.assertNotIn('1.1.1.1', script)
        self.assertIn('1.1.1.1', nft.call_args.kwargs['input'])
        self.assertNotIn('flush', str(nft.call_args_list))
        self.assertFalse(list(self.root.glob('preview-*.lock')))

    def test_chain_delay_only_reports_bounded_attempts_and_fixed_categories(self):
        with patch('builtins.print') as journal:
            for report, expected in [
                (dict(delay=42, attempts=2), dict(delay=42, attempts=2, reason='ok')),
                (dict(delay=42, attempts=2, primary='timeout'), dict(delay=42, attempts=2, reason='ok', primary='timeout')),
                (dict(attempts=2, reason='timeout', primary='private'), dict(delay=None, attempts=2, reason='timeout')),
                (dict(attempts=1, reason='tls-certificate'), dict(delay=None, attempts=1, reason='tls-certificate')),
                (dict(attempts=1, reason='node-auth'), dict(delay=None, attempts=1, reason='node-auth')),
                (dict(attempts=2, reason='timeout'), dict(delay=None, attempts=2, reason='timeout')),
                (dict(delay=True, attempts=999, reason='private'), dict(delay=None, attempts=0, reason='failed')),
            ]:
                self.assertEqual(probe.delay_report(dict(report, peer='private'), True), expected)
            timeout = probe.delay_report(dict(attempts=2, primary='timeout', reason='timeout'), True, batch=True)
            self.assertEqual(timeout, dict(delay=None, attempts=2, primary='timeout', reason='timeout'))
            self.assertEqual(probe.delay_report(dict(attempts=1, delay=73), True, web=True),
                             dict(delay=73, attempts=1, reason='ok'))
            self.assertIn('target=backup-dns limit_ms=2500', str(journal.call_args_list))
            self.assertIn('target=primary-dns limit_ms=4500', str(journal.call_args_list))
            probe.delay_report(dict(reason='dns'), False, web=True)
            self.assertIn('target=web limit_ms=8000', str(journal.call_args_list))
            self.assertNotIn('private', str(journal.call_args_list))
            self.assertIn('path=pair attempts=2 result=timeout', str(journal.call_args_list))

    def test_entry_preview_only_tries_distinct_configured_dns_targets(self):
        self.cfg['policies']['chain-proxy-only'] = 'policy'
        self.cfg['chain'] = dict(resolvers=['a', 'a', 'b', 'c'], nsenter='nsenter')
        self.route.read.return_value = {'lf-private-targets': {}}
        with patch.object(probe, 'fixed_speed') as transfer:
            probe.measure_path(self.cfg, self.route, chain, True, {'name': 'x'}, None, 'delay', lambda: True)
            command, _, payload, _ = transfer.call_args.args
            self.assertIn('--net=/run/netns/' + chain.NS, command)
            self.assertEqual(payload['resolvers'], ['a', 'b'])
            self.assertEqual(payload['nodes'], [{'name': 'lf-entry'}])
            self.assertNotIn('streams', payload)

    def test_chain_speed_broker_only_forwards_one_paired_path_and_observes_disconnect(self):
        settings = {'routing': 'tool'}
        request = dict(action='speed.measure', ticket='2' * 64, generation='a' * 64,
                       entry='b' * 64, exit='c' * 64, binding='d' * 64, direction='delay', sample='batch')
        props = dict(User='1', Active='yes', Seat='seat0', Type='wayland', Remote='no', LockedHint='no')
        self.enterContext(patch.object(broker, 'session_properties', return_value=props))
        sockets = self.enterContext(patch.object(socket, 'socket'))
        sock = sockets.return_value.__enter__.return_value
        sock.getsockopt.return_value = broker.struct.pack('3i', 42, 1, 1)
        sock.recv.return_value = b'ok\n'
        ready = self.enterContext(patch.object(broker.select, 'select', return_value=([sock], [], [])))
        def submit(data):
            return broker.speed_request(settings, self.peer, 42, 1, 's1', data)
        for bad in (dict(name='arbitrary'), dict(id='e' * 64), dict(url='invalid'), dict(sample='single'),
                    dict(direction='resolve-speed'), dict(entry='invalid'), dict(exit='invalid')):
            with self.assertRaises(broker.Refused):
                submit(request | bad)
        with self.assertRaises(broker.Refused):
            submit({k: v for k, v in request.items() if k != 'entry'})
        sockets.assert_not_called()
        sock.makefile.return_value.__enter__.return_value.readline.return_value = b'{"delay":42}\n'
        self.assertEqual(submit(request), {'delay': 42})
        self.assertEqual(sock.connect.call_args.args, ('/run/mihomo-chain-measure.sock',))
        self.assertEqual(json.loads(sock.sendall.call_args.args[0]),
                         {k: v for k, v in request.items() if k not in ('ticket', 'action')})
        ready.return_value = ([sock, self.peer], [], [])
        with self.assertRaisesRegex(broker.Refused, 'speed-cancelled'):
            submit(request)

    def test_speed_broker_rejects_unpaired_or_locked_requests_and_wrong_peer(self):
        settings = {'routing': 'tool'}
        data = dict(self.request, action='speed.measure', ticket='2' * 64)
        props = dict(User='1', Active='yes', Seat='seat0', Type='wayland', Remote='no', LockedHint='yes')
        self.enterContext(patch.object(broker, 'session_properties', return_value=props))
        socket_mock = self.enterContext(patch.object(socket, 'socket'))
        sock = socket_mock.return_value.__enter__.return_value
        run = self.enterContext(patch.object(subprocess, 'run', return_value=SimpleNamespace(stdout=b'{"status":"ok"}')))
        def submit(session='s1', payload=data):
            return broker.speed_request(settings, self.peer, 42, 1, session, payload)
        with self.assertRaises(broker.Refused):
            submit()
        props['LockedHint'] = 'no'
        with self.assertRaises(broker.Refused):
            submit(None)
        with self.assertRaises(broker.Refused):
            submit(payload=data | dict(url='https://invalid/'))
        socket_mock.assert_not_called()
        sock.getsockopt.return_value = broker.struct.pack('3i', 41, 1, 1)
        with self.assertRaises(broker.Refused):
            submit()
        sock.getsockopt.return_value = broker.struct.pack('3i', 42, 1, 1)
        sock.recv.return_value = b''
        with self.assertRaises(broker.Refused):
            submit()
        run.assert_not_called()
        sock.recv.return_value = b'ok\n'
        self.assertEqual(submit()['status'], 'ok')
        self.assertEqual(json.loads(run.call_args.kwargs['input']), self.request)
        self.assertEqual(run.call_args.kwargs['pass_fds'], (self.peer.fileno(),))

    def test_single_leaf_and_no_request_on_revocation_or_disconnect(self):
        with patch.object(probe, 'rules_speed', return_value={'status': 'ok'}) as drive:
            def submit():
                return probe.speed(self.cfg, self.request, self.peer, self.route)
            self.assertEqual(submit()['status'], 'ok')
            self.assertEqual(drive.call_args.args[1], 'node / +')
            self.route.module.return_value.speed_binding.return_value = None
            self.assertEqual(submit()['error'], 'controller-denied')
            self.route.module.return_value.speed_binding.return_value = 'a' * 64
            self.client.close()
            self.assertEqual(submit()['error'], 'controller-denied')
            drive.assert_called_once()

    def test_rules_request_uses_only_the_controller_and_closes_on_generation_change(self):
        with patch.object(socket, 'socket') as client, patch.object(probe.select, 'select', return_value=([], [], [])):
            reply = probe.rules_speed(self.cfg, self.request['name'], dict(direction='upload', sample='single'),
                                      Mock(side_effect=[True, False]))
            self.assertEqual(reply['error'], 'controller-denied')
            client.assert_called_once_with(socket.AF_UNIX)
            client.return_value.connect.assert_called_once_with(str(self.root / 'core/mihomo.sock'))
            self.assertIn(b'GET /proxies/node%20%2F%20%2B/speed?direction=upload&sample=single HTTP',
                          client.return_value.sendall.call_args.args[0])
            client.return_value.close.assert_called_once()

    def test_fixed_job_grants_only_one_exit_and_flushes_on_error(self):
        self.route.view.return_value = {'routing_applied': 'proxy-only'}
        worker = Mock()
        selected = {'name': 'only'}
        worker.select_pinned_egress.return_value = selected
        worker.node_identity.return_value = 'e' * 64
        self.route.egress_catalog.return_value = worker, [selected, {'name': 'other'}], 'b' * 64
        self.route.node_endpoints.return_value = [(4, '192.0.2.1', 'tcp', 443)]
        data = dict(self.request, id='e' * 64, binding='b' * 64)
        del data['name']
        with patch.object(probe, 'apply') as apply, patch.object(probe, 'fixed_speed', side_effect=OSError) as transfer:
            with self.assertRaises(OSError):
                probe.speed(self.cfg, data, self.peer, self.route)
            self.route.node_endpoints.assert_called_once_with([selected])
            self.assertEqual(transfer.call_args.args[2]['nodes'], [selected])
            self.assertEqual(apply.call_count, 2)
            self.assertIn('192.0.2.1', apply.call_args_list[0].args[1])
            self.assertEqual(apply.call_args.args[1], probe.FLUSH)
            apply.reset_mock()
            data['binding'] = 'c' * 64
            self.assertEqual(probe.speed(self.cfg, data, self.peer, self.route)['error'], 'egress-selection-changed')
            apply.assert_not_called()

    def test_fixed_child_stops_on_revocation(self):
        script = (
            'import json, os, sys; fd = json.load(sys.stdin)["cancel_fd"]; '
            'assert os.read(fd, 1) == b""; open("closed", "w").close()')
        result = probe.fixed_speed([sys.executable, '-c', script], dict(cwd=self.root, text=True),
                                   {}, Mock(side_effect=[True, True, False]))
        self.assertEqual(result['error'], 'controller-denied')
        self.assertTrue((self.root / 'closed').exists())


class RoutingTests(unittest.TestCase):
    def test_fixed_exit_catalog_binding_expires_when_snapshot_or_route_changes(self):
        source_root = self.root / 'sources'
        source_root.mkdir()
        source_settings = self.root / 'source-settings.json'
        source_settings.write_text(json.dumps({'root': str(source_root)}))
        self.settings.update(source_settings=source_settings, source_tool='broker')
        worker = SimpleNamespace(egress_nodes=Mock(return_value=['approved']),
                                 select_pinned_egress=lambda nodes, egress: egress if egress in nodes else None)
        snapshot = Mock(return_value=(worker, {}, None, Path('/approved/first'), {'revision': 'revision'}))
        broker = SimpleNamespace(selected=Mock(return_value=source_root / 'one'),
                                 pending_revocation=Mock(return_value={}), local_source=snapshot)
        with patch.object(routing, 'module', return_value=broker):
            with routing.transition_locks(self.settings) as source:
                _, _, binding = routing.egress_catalog(self.settings, source)
            routing.check_egress(self.settings, 'approved', binding)
            with self.assertRaises(routing.EgressSelectionChanged):
                routing.check_egress(self.settings, 'removed', binding)
            record = routing.binding(self.settings)
            routing.atomic(self.state / 'routing.json', dict(record, routing_epoch=record['routing_epoch'] + 1))
            with self.assertRaises(routing.EgressSelectionChanged):
                routing.check_egress(self.settings, 'approved', binding)
            routing.atomic(self.state / 'routing.json', record)
            snapshot.return_value = (worker, {}, None, Path('/approved/second'), {'revision': 'revision'})
            with self.assertRaises(routing.EgressSelectionChanged):
                routing.check_egress(self.settings, 'approved', binding)

    def test_unknown_egress_and_cross_egress_proofs_fail_closed(self):
        with self.assertRaises(ValueError):
            routing.begin(self.settings, 'proxy-only', '../node')
        record = routing.binding(self.settings)
        routing.activate(self.settings, 'proxy-only')
        record.update(routing_requested='proxy-only', egress_requested='a' * 64, egress_epoch=1,
            routing_policy_digest=routing.sha(Path(self.settings['policies']['proxy-only']).read_bytes()))
        routing.atomic(self.state / 'routing.json', record)
        (self.state / 'config-digest').write_text('snapshot')
        proof = dict(record, ok=True, digest='snapshot',
            scope={'requests': ['mixed-tcp', 'fake-ip-tcp', 'real-address-dns']},
            **dict.fromkeys(('data_plane_ok', 'route_ok', 'dns_ok', 'tun_ok', 'config_ok', 'listener_ok', 'real_dns_ok'), True))
        for change in (dict(egress_epoch=0), dict(egress_requested='b' * 64)):
            routing.atomic(self.state / 'health.json', proof | change)
            with self.assertRaises(ValueError):
                routing.applied(self.settings)
        routing.atomic(self.state / 'health.json', proof)
        routing.applied(self.settings)
        self.assertEqual(routing.binding(self.settings)['routing_phase'], 'ready')

    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.state = self.root / 'proxy-mode'
        self.state.mkdir()
        (self.state / 'boot-id').write_text('fixture-boot')
        self.settings = dict(enabled=True, state=str(self.state), runtime=str(self.root / 'core'),
                             source_recovery_connmark='0x4c460003', core_link_connmark_bit=2147483648,
                             reference_nft='test-reference-nft',
                             authorization_tool=str(ROOT / 'system/config/network/proxy/authorization.py'),
                             rules_tool=str(ROOT / 'system/config/network/firewall/rules.py'),
                             ip_tunnel_cleanup={'ownership': self.state / 'ip-tunnel-owner.json', 'module': 'tunnel'},
                             policies={}, artifacts={})
        for mode in routing.MODES:
            artifact = self.root / mode
            artifact.mkdir()
            policy = artifact / 'policy.json'
            policy.write_text(json.dumps({'proxy-only': mode == 'proxy-only'}))
            self.settings['policies'][mode] = str(policy)
            self.settings['artifacts'][mode] = str(artifact)
        routing.initialize(self.settings)
        permission = patch.object(routing, 'safe_file', side_effect=lambda path, private=False: Path(path))
        permission.start()
        self.addCleanup(permission.stop)

    def test_boot_defaults_to_rules_and_restarts_do_not_reset_selection(self):
        record = routing.binding(self.settings)
        self.assertEqual(record['routing_requested'], 'rules')
        routing.activate(self.settings, 'proxy-only')
        routing.atomic(self.state / 'routing.json', dict(record, routing_requested='proxy-only',
            routing_policy_digest=routing.sha(Path(self.settings['policies']['proxy-only']).read_bytes()), routing_epoch=2))
        routing.initialize(self.settings)
        self.assertEqual(routing.binding(self.settings)['routing_requested'], 'proxy-only')
        (self.state / 'boot-id').write_text('another-boot')
        with self.assertRaises(ValueError):
            routing.initialize(self.settings)

    def test_direct_switch_rebinds_stale_policy_without_requesting_proxy(self):
        record = routing.binding(self.settings)
        routing.activate(self.settings, 'proxy-only')
        routing.atomic(self.state / 'routing.json', dict(record, routing_requested='proxy-only',
            routing_applied='proxy-only', routing_phase='ready', egress_requested='a' * 64,
            routing_policy_digest=routing.sha(Path(self.settings['policies']['proxy-only']).read_bytes())))
        Path(self.settings['policies']['proxy-only']).write_text('{"proxy-only":true,"changed":true}')
        (self.state / 'intent').write_text('direct')
        routing.initialize(self.settings, 'blocked')
        with self.assertRaises(routing.StalePolicy):
            routing.binding(self.settings)
        routing.initialize(self.settings, 'direct')
        current = routing.binding(self.settings)
        self.assertEqual(current['routing_epoch'], record['routing_epoch'] + 1)
        self.assertEqual(current['routing_requested'], 'rules')
        self.assertIsNone(current['routing_applied'])
        self.assertIsNone(current['egress_requested'])
        self.assertEqual((self.state / 'intent').read_text(), 'direct')
        self.assertFalse((self.state / 'authorized-config').exists())

    def test_blocked_transport_reloads_when_candidate_authority_appears(self):
        record = routing.binding(self.settings)
        routing.activate(self.settings, 'proxy-only')
        routing.atomic(self.state / 'routing.json', dict(record, routing_requested='proxy-only',
            routing_policy_digest=routing.sha(Path(self.settings['policies']['proxy-only']).read_bytes())))
        self.settings.update(topology={'core4': '10.255.253.2', 'core6': 'fd46:6c66:636f::2'},
            interface='mihomo0', uplinks=['uplink'], guest_interfaces=[], guests=[], dhcp_uid=101, stage_tool='stage')
        calls = []

        def firewall_call(settings, *args, **kwargs):
            if 'input' in kwargs and '-e' not in args:
                calls.append(kwargs['input'])
            return SimpleNamespace(stdout='{}')

        verify = Mock()
        with patch.object(routing, 'nft', side_effect=firewall_call), \
                patch.object(routing, 'table_views', side_effect=lambda settings, document,
                             names=tuple(routing.FIREWALL_TABLES.values()), **kwargs: {
                                 name: dict(objects={}, rules={}) for name in names}), \
                patch.object(routing, 'module', return_value=SimpleNamespace(verify=verify)):
            routing.enforce(self.settings, 'blocked')
            effective = Path(self.settings['runtime']) / 'effective'
            effective.mkdir(parents=True)
            (effective / 'source-manifest.json').write_text(json.dumps({'policy':
                routing.binding(self.settings)['routing_policy_digest']}))
            (effective / 'mihomo.yaml').write_text('proxies: [{server: 1.1.1.1, port: 443, type: vless}]')
            (self.state / 'authorized-config').write_text('candidate')
            routing.enforce(self.settings, 'blocked')
            routing.enforce(self.settings, 'blocked')
        self.assertEqual(len(calls), 2)
        self.assertNotIn('elements =', calls[0])
        self.assertIn('1.1.1.1 . tcp . 443', calls[1])
        verify.assert_called_with(effective, self.state / 'config-digest', self.state / 'authorized-config', fast=True)

    def test_corrupt_candidate_cannot_stall_blocked_transport_enforcement(self):
        record = routing.binding(self.settings)
        routing.activate(self.settings, 'proxy-only')
        routing.atomic(self.state / 'routing.json', dict(record, routing_requested='proxy-only',
            routing_policy_digest=routing.sha(Path(self.settings['policies']['proxy-only']).read_bytes())))
        self.settings.update(topology={'core4': '10.255.253.2', 'core6': 'fd46:6c66:636f::2'},
            interface='mihomo0', uplinks=['uplink'], guest_interfaces=[], guests=[], dhcp_uid=101)
        with patch.object(routing, 'endpoints', side_effect=ValueError('invalid snapshot')):
            blocked = routing.firewall(self.settings, 'blocked')
            self.assertNotIn('elements =', blocked)
            self.assertIn('counter drop', blocked)
            with self.assertRaisesRegex(ValueError, 'invalid snapshot'):
                routing.firewall(self.settings, 'proxy')

    def test_unknown_stale_digest_and_foreign_policy_paths_never_become_rules(self):
        original = json.loads((self.state / 'routing.json').read_text())
        for change in (dict(routing_requested='global'), dict(routing_epoch=0), dict(boot_id='old'),
                       dict(routing_policy_digest='0' * 64), dict(routing_phase='accepted')):
            routing.atomic(self.state / 'routing.json', original | change)
            with self.subTest(change=change), self.assertRaises(ValueError):
                routing.binding(self.settings)
        routing.atomic(self.state / 'routing.json', original)
        (self.state / 'routing-active').unlink()
        (self.state / 'routing-active').symlink_to(self.root)
        with self.assertRaises(ValueError):
            routing.binding(self.settings)

    def test_new_generation_requires_explicit_rules_and_retires_old_egress(self):
        previous = dict(routing.binding(self.settings), routing_requested='proxy-only',
                        routing_applied='proxy-only', routing_epoch=3, routing_phase='ready',
                        egress_requested='a' * 64, egress_epoch=2,
                        routing_policy_digest=routing.sha(Path(self.settings['policies']['proxy-only']).read_bytes()))
        routing.activate(self.settings, 'proxy-only')
        routing.atomic(self.state / 'routing.json', previous)
        source = self.root / 'source'
        source.mkdir()
        source_settings = self.root / 'source-settings'
        source_settings.write_text(json.dumps({'root': str(source)}))
        next_artifact = self.root / 'updated-strict'
        next_artifact.mkdir()
        next_policy = next_artifact / 'policy.json'
        next_policy.write_text('{"proxy-only": true, "new-generation": true}')
        self.settings.update(source_settings=source_settings, stage_tool='stage', source_tool='source',
                             ip_tunnel=None)
        self.settings['policies']['proxy-only'] = next_policy
        self.settings['artifacts']['proxy-only'] = next_artifact
        (self.state / 'intent').write_text('proxy')
        (self.state / 'health.json').write_text('old')
        (self.state / 'authorize-window').touch()
        self.settings['ip_tunnel_cleanup']['ownership'].touch()

        routing.initialize(self.settings)
        self.assertEqual(routing.read(self.state / 'routing.json'), previous)
        with self.assertRaises(routing.StalePolicy):
            routing.binding(self.settings)
        with self.assertRaises(routing.StalePolicy):
            routing.begin(self.settings, 'proxy-only', 'b' * 64)
        (self.root / 'proxy-only/policy.json').unlink()
        (self.root / 'proxy-only').rmdir()
        routing.initialize(self.settings)

        calls = Mock()
        stage = SimpleNamespace(clear_refresh=Mock())
        broker = SimpleNamespace(selected=lambda root: root, render_local=calls.render)
        tools = {'stage': stage, 'source': broker, 'tunnel': SimpleNamespace(stop=calls.stop)}
        with patch.object(routing, 'module', side_effect=lambda path, _: tools[path]), \
                patch.object(routing, 'enforce', calls.enforce):
            routing.begin(self.settings, 'rules')

        record = routing.binding(self.settings)
        self.assertEqual((record['routing_requested'], record['routing_epoch']), ('rules', 4))
        self.assertEqual((record['egress_requested'], record['egress_epoch']), (None, 3))
        self.assertEqual(record['routing_phase'], 'verifying')
        self.assertFalse((self.state / 'health.json').exists())
        self.assertEqual([call[0] for call in calls.mock_calls], ['enforce', 'stop', 'render'])

    def test_partial_cross_epoch_and_cross_digest_proofs_cannot_apply_routing(self):
        record = routing.binding(self.settings)
        (self.state / 'config-digest').write_text('snapshot')
        proof = dict(ok=True, boot_id='fixture-boot', digest='snapshot', isolation_backend='microvm',
                     routing_epoch=record['routing_epoch'], routing_policy_digest=record['routing_policy_digest'],
                     scope={'requests': ['mixed-tcp', 'fake-ip-tcp']},
                     **dict.fromkeys(('data_plane_ok', 'route_ok', 'dns_ok', 'tun_ok', 'config_ok', 'listener_ok'), True))
        for change in (dict(ok=False, data_plane_ok=True), dict(routing_epoch=0), dict(isolation_backend='netns'),
                       dict(routing_policy_digest='b' * 64), dict(digest='another'), dict(boot_id='old'),
                       dict(scope={'requests': []}), dict(tun_ok=False), dict(dns_ok=False)):
            routing.atomic(self.state / 'health.json', proof | change)
            with self.subTest(change=change), self.assertRaises(ValueError):
                routing.applied(self.settings)
        self.assertIsNone(routing.binding(self.settings)['routing_applied'])
        routing.atomic(self.state / 'health.json', proof)
        routing.applied(self.settings)
        applied = routing.binding(self.settings)
        self.assertEqual((applied['routing_applied'], applied['routing_phase']), ('rules', 'ready'))

    def test_preparation_failure_revokes_authority_and_preserves_the_requested_mode(self):
        source = self.root / 'source'
        source.mkdir()
        source_settings = self.root / 'source-settings'
        source_settings.write_text(json.dumps({'root': str(source)}))
        self.settings.update(source_settings=str(source_settings), stage_tool='stage', source_tool='source')
        for name in ('authorized-config', 'config-digest', 'health.json'):
            (self.state / name).write_text('old')
        (self.state / 'intent').write_text('proxy')
        stage = SimpleNamespace(clear_refresh=Mock())
        broker = SimpleNamespace(selected=lambda root: root, render_local=Mock(side_effect=ValueError('refused')))
        with patch.object(routing, 'module', side_effect=lambda path, _: stage if path == 'stage' else broker), \
                patch.object(routing, 'enforce') as enforce:
            with self.assertRaises(ValueError):
                routing.begin(self.settings, 'proxy-only')
        self.assertFalse((self.state / 'authorized-config').exists())
        self.assertFalse((self.state / 'health.json').exists())
        self.assertEqual(routing.binding(self.settings)['routing_requested'], 'proxy-only')
        self.assertEqual((self.state / 'intent').read_text(), 'proxy')
        enforce.assert_called_once_with(self.settings, 'blocked')

    def test_direct_transition_retires_a_pending_routing_epoch(self):
        previous = routing.binding(self.settings)
        self.assertEqual(previous['routing_phase'], 'verifying')
        routing.initialize(self.settings, 'direct')
        inactive = routing.binding(self.settings)
        self.assertEqual(inactive['routing_phase'], 'inactive')
        self.assertEqual(inactive['routing_requested'], previous['routing_requested'])
        self.assertEqual(inactive['routing_epoch'], previous['routing_epoch'] + 1)
        self.assertIsNone(inactive['routing_applied'])
        routing.initialize(self.settings, 'direct')
        self.assertEqual(routing.binding(self.settings), inactive)

    def test_interrupted_preparation_removes_partial_authority_and_restores_verifying_phase(self):
        record = dict(routing.binding(self.settings), routing_phase='preparing')
        routing.atomic(self.state / 'routing.json', record)
        routing.activate(self.settings, 'proxy-only')
        (self.state / 'intent').write_text('proxy')
        for name in ('authorized-config', 'config-digest', 'health.json'):
            (self.state / name).write_text('partial')

        routing.recover(self.settings)

        self.assertEqual(routing.binding(self.settings), dict(record, routing_phase='verifying'))
        self.assertEqual((self.state / 'intent').read_text(), 'proxy')
        for name in ('authorized-config', 'config-digest', 'health.json'):
            self.assertFalse((self.state / name).exists())

    def test_recovery_reopens_older_failed_records_with_existing_authority(self):
        record = dict(routing.binding(self.settings), routing_phase='failed')
        routing.atomic(self.state / 'routing.json', record)
        authority = self.state / 'authorized-config'
        authority.write_text('validated')

        routing.recover(self.settings)

        self.assertEqual(routing.binding(self.settings), dict(record, routing_phase='verifying'))
        self.assertEqual(authority.read_text(), 'validated')

    def test_legacy_authority_requires_a_fresh_microvm_epoch_in_a(self):
        for backend in ('netns', None):
            previous = routing.binding(self.settings)
            legacy = dict(previous, isolation_backend=backend)
            if backend is None:
                del legacy['isolation_backend']
            routing.atomic(self.state / 'routing.json', legacy)
            with self.assertRaises(routing.StalePolicy):
                routing.binding(self.settings)
            with self.assertRaises(routing.StalePolicy):
                routing.recover(self.settings)
            routing.initialize(self.settings, 'direct')
            record = routing.binding(self.settings)
            self.assertEqual(record['isolation_backend'], 'microvm')
            self.assertEqual(record['routing_phase'], 'inactive')
            self.assertGreater(record['routing_epoch'], previous['routing_epoch'])

    def test_recovery_never_adopts_a_changed_policy(self):
        record = dict(routing.binding(self.settings), routing_phase='failed')
        routing.atomic(self.state / 'routing.json', record)
        Path(self.settings['policies']['rules']).write_text('{}')

        with self.assertRaises(routing.StalePolicy):
            routing.recover(self.settings)

        self.assertEqual(routing.read(self.state / 'routing.json'), record)

    def test_status_redacts_bad_records_and_marks_applied_policy_mismatch(self):
        record = routing.binding(self.settings)
        info = SimpleNamespace(st_uid=0, st_mode=stat.S_IFREG | 0o644)
        with patch.object(Path, 'lstat', return_value=info):
            view = state.routing_view(self.root, record, 'fixture-boot')
            self.assertTrue(view['routing_consistent'])
            view = state.routing_view(self.root, record | dict(routing_epoch=2), 'fixture-boot')
            self.assertFalse(view['routing_consistent'])
            routing.atomic(self.state / 'routing.json', record | dict(routing_requested='private-token'))
            view = state.routing_view(self.root, record, 'fixture-boot')
            self.assertEqual(view['routing_requested'], 'unknown')
            self.assertNotIn('private-token', json.dumps(view))

    def test_strict_dns_failure_does_not_fall_back_to_host_unbound(self):
        record = routing.binding(self.settings)
        routing.atomic(self.state / 'routing.json', record | dict(routing_requested='proxy-only'))
        (self.state / 'intent').write_text('proxy')
        packet = b'\x12\x34\x01\x00\x00\x01' + b'\x00' * 6 + b'\x01a\x00\x00\x01\x00\x01'
        fake = Mock()
        fake.__enter__ = Mock(return_value=fake)
        fake.__exit__ = Mock(return_value=False)
        fake.connect.side_effect = ConnectionRefusedError()
        with patch.object(Path, 'lstat', return_value=SimpleNamespace(st_uid=0, st_mode=stat.S_IFREG | 0o644)), \
                patch.object(dns.socket, 'socket', return_value=fake), patch.object(dns.socket, 'create_connection') as host:
            with self.assertRaises(ConnectionRefusedError):
                dns.query({'state': str(self.state)}, packet)
            host.assert_not_called()
        reply = dns.error_reply(packet)
        self.assertEqual(reply[:2], packet[:2])
        self.assertEqual(reply[3] & 15, 2)
        self.assertFalse(reply[3] & 32, 'SERVFAIL cannot claim authenticated data')

    def test_dns_stream_deadline_is_shared_across_all_bytes(self):
        stream = Mock()
        stream.recv.return_value = b'x'
        with patch.object(dns.time, 'monotonic', side_effect=[0.0, .4, 1.1]):
            with self.assertRaises(TimeoutError):
                dns.receive(stream, 4, 1)
        self.assertEqual(stream.recv.call_count, 2)

    def test_stale_application_real_dns_route_cannot_use_the_infrastructure_resolver(self):
        packet = b'\x12\x34\x01\x00\x00\x01' + b'\x00' * 6 + b'\x01a\x00\x00\x01\x00\x01'
        settings = {'state': str(self.state), 'infrastructure_validator_port': 1061}
        for intent in ('direct', 'proxy'):
            (self.state / 'intent').write_text(intent)
            with patch.object(Path, 'lstat', return_value=SimpleNamespace(st_uid=0, st_mode=stat.S_IFREG | 0o644)), \
                    patch.object(dns.socket, 'create_connection') as host, patch.object(dns, 'exchange'):
                with self.assertRaisesRegex(ValueError, 'application DNS unavailable'):
                    dns.query(settings, packet)
                host.assert_not_called()
                dns.query(settings, packet, infrastructure=True)
                self.assertEqual(host.call_args.args, (('127.0.0.1', 1061),))

    def test_entry_lease_counts_can_change_but_bounds_and_definitions_cannot(self):
        table = {'table': {'family': 'inet', 'name': 'lf_routing'}}
        for prefix, timeout in (('trial', 7000), ('preview', 24000)):
            for family, address in ((4, '1.1.1.1'), (6, '2606:4700:4700::1111')):
                declaration = dict(family='inet', table='lf_routing', name=prefix + str(family),
                                   timeout=timeout, size=1, count=0)
                def view(**fields):
                    return routing.table_view(self.settings, {'nftables': [table, {'set': declaration | fields}]})
                item = {'elem': dict(val={'concat': [address, 443]}, expires=timeout - 1)}
                self.assertEqual(view(), view(count=1, elem=[item]))
                self.assertNotEqual(view(), view(size=2))
                self.assertNotEqual(view(), view(timeout=timeout + 1))
                for bad in (dict(count=2), dict(elem=[item, item]),
                            dict(elem=[{'elem': item['elem'] | dict(timeout=timeout + 1)}]),
                            dict(elem=[{'elem': item['elem'] | dict(val={'concat': [address, 0]})}])):
                    with self.assertRaises(ValueError):
                        view(**bad)

    def test_nft_echo_and_listing_preserve_exact_node_tuples(self):
        table = {'table': {'family': 'inet', 'name': 'lf_routing'}}
        declaration = dict(family='inet', table='lf_routing', name='nodes4',
                           type=['ipv4_addr', 'inet_proto', 'inet_service'])
        echo = {'nftables': [{'add': entry} for entry in [table, {'set': declaration}, {'element': dict(
            family='inet', table='lf_routing', name='nodes4', elem={'set': [{'concat': ['1.1.1.1', 6, 443]}]})}]]}
        live = {'nftables': [table, {'set': declaration | dict(elem=[{'concat': ['1.1.1.1', 'tcp', 443]}])}]}
        self.assertEqual(routing.table_view(self.settings, echo), routing.table_view(self.settings, live))
        changed = copy.deepcopy(live)
        changed['nftables'][1]['set']['elem'][0]['concat'][2] = 8443
        self.assertNotEqual(routing.table_view(self.settings, echo), routing.table_view(self.settings, changed))

    def test_commit_checks_the_live_transaction_against_an_isolated_reference(self):
        self.settings.update(topology={'core4': '10.255.253.2', 'core6': 'fd46:6c66:636f::2'},
            interface='mihomo0', uplinks=['uplink'], guest_interfaces=[], guests=[], dhcp_uid=101)
        names = ('lf_routing', 'lf_policy_guard')
        live = {name: [{'table': {'family': 'inet', 'name': name}}] for name in names}
        guard = live['lf_policy_guard']
        guard.extend({'chain': {'family': 'inet', 'table': 'lf_policy_guard', 'name': chain}}
                     for chain in ('lf_guard_require_input', 'lf_routing_require_input'))
        echo = [{'add': entry} for entries in live.values() for entry in entries]
        transactions = []
        references = []
        reads = []

        def firewall_call(settings, *args, **kwargs):
            if '-e' in args:
                references.append(kwargs['input'])
                self.assertTrue(kwargs['reference'])
                return SimpleNamespace(stdout=json.dumps({'nftables': echo}))
            if '-f' in args:
                self.assertFalse(kwargs.get('reference', False))
                transactions.append(kwargs['input'])
                return SimpleNamespace(stdout='')
            self.assertEqual(args, ('-j', 'list', 'ruleset'))
            reads.append(args)
            return SimpleNamespace(stdout=json.dumps({'nftables': [entry for entries in live.values() for entry in entries]}))

        prefix = 'table inet fixture_main { }\n'
        reset = ('flush chain inet lf_policy_guard lf_routing_require_input\n'
                 'destroy chain inet lf_policy_guard lf_routing_require_input\n')
        observed = {'nftables': [entry for entries in live.values() for entry in entries]}
        with patch.object(routing, 'nft', side_effect=firewall_call), \
                patch.object(routing, 'binding', side_effect=FileNotFoundError):
            routing.commit(self.settings, 'blocked', prefix, observed)
            script = routing.firewall(self.settings, 'blocked')
            self.assertEqual(references, [script])
            self.assertEqual(transactions, [reset + prefix + '\n' + script])
            self.assertEqual(len(reads), 1)
            routing.check(self.settings, 'blocked', observed)
            self.assertEqual(len(reads), 1)
            with patch.dict(live, {'lf_policy_guard': []}):
                with self.assertRaisesRegex(ValueError, 'routing guard table is absent'):
                    routing.check(self.settings, 'blocked')
            with patch.dict(live, {'lf_routing': []}):
                with self.assertRaisesRegex(ValueError, 'routing firewall is absent'):
                    routing.check(self.settings, 'blocked')
            guard.pop()
            with self.assertRaisesRegex(ValueError, 'routing firewall differs'):
                routing.check(self.settings, 'blocked')
            with self.assertRaisesRegex(ValueError, 'routing firewall differs'):
                routing.commit(self.settings, 'blocked', prefix, observed)
            self.assertEqual(len(reads), 5)

    def test_fixed_tcp_alternate_is_bound_to_the_snapshot_and_port(self):
        runtime = self.root / 'runtime'
        directory = runtime / 'effective'
        directory.mkdir(parents=True)
        self.settings.update(runtime=str(runtime), stage_tool='unused')
        (self.state / 'authorized-config').touch()
        record = dict(routing_policy_digest='policy')
        (directory / 'source-manifest.json').write_text(json.dumps(dict(policy='policy')))
        node = dict(server='1.1.1.1', port=443, type='trojan',
                    **{'lf-node-alternates': ['2606:4700:4700::1111']})
        profile = directory / 'mihomo.yaml'
        profile.write_text(json.dumps(dict(proxies=[node])))
        with patch.object(routing, 'module', return_value=SimpleNamespace(verify=Mock())):
            self.assertEqual(routing.endpoints(self.settings, record), [
                (4, '1.1.1.1', 'tcp', 443), (4, '1.1.1.1', 'udp', 443),
                (6, '2606:4700:4700::1111', 'tcp', 443)])
            self.assertEqual(routing.endpoints(self.settings, dict(routing_policy_digest='other')), [])
            profile.write_text(json.dumps(dict(proxies=[dict(node, type='anytls', udp=True)])))
            self.assertEqual(routing.endpoints(self.settings, record), [
                (4, '1.1.1.1', 'tcp', 443), (6, '2606:4700:4700::1111', 'tcp', 443)])
            node['lf-node-alternates'] = ['169.254.169.254']
            profile.write_text(json.dumps(dict(proxies=[node])))
            with self.assertRaises(ValueError):
                routing.endpoints(self.settings, record)


if __name__ == '__main__':
    unittest.main()
