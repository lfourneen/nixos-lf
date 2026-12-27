"""Exercise the installed source renderer with the managed TUN and routing policy."""

import importlib.util
import json
from pathlib import Path
import sys

import yaml

spec = importlib.util.spec_from_file_location('source_worker', sys.argv[2])
worker = importlib.util.module_from_spec(spec)
spec.loader.exec_module(worker)

output = Path(sys.argv[3])
document = {
    'proxies': [{'name': 'Remote', 'type': 'ss', 'server': '1.1.1.1', 'port': 443,
                 'cipher': 'aes-128-gcm', 'password': 'fixture'}],
    'proxy-groups': [
        {'name': 'Catchall', 'type': 'select', 'proxies': ['DIRECT', 'Choice']},
        {'name': 'Choice', 'type': 'url-test', 'proxies': ['Remote'], 'interval': 123},
        {'name': 'Unrelated', 'type': 'select', 'proxies': ['DIRECT', 'Remote']},
    ],
    'rules': ['DOMAIN-SUFFIX,ip.cn,DIRECT', 'DOMAIN-SUFFIX,msftconnecttest.com,DIRECT', 'MATCH,Catchall'],
}

for case in json.loads(Path(sys.argv[1]).read_text()):
    expected = case['expected']
    policy = case['policy']
    data = yaml.safe_load(worker.render(document, {}, policy,
        probe_domains=expected['probeDomains'], remote_only_catchall=expected['remoteOnlyCatchAll']))
    tun = data['tun']
    assert tun['enable'] == expected['tun'], case['name']
    assert tun['file-descriptor'] == 0
    assert data['mixed-port'] == expected['mixed']
    assert data['tproxy-port'] == expected['tproxy']
    assert data['ipv6'] == expected['ipv6']
    assert data['mode'] == 'rule'
    assert data['sniffer']['enable'] is False
    assert data['lf-private-targets'] == policy['lf-private-targets']
    assert data['lf-private-targets']['proxy-only'] == expected['proxyOnly']
    assert data['lf-private-targets']['remote-target-grants'] == []
    assert data['lf-private-targets']['nat64-prefixes'] == ['64:ff9b::/96']
    assert '127.0.0.0/8' in data['lf-private-targets']['local-target-cidrs']
    assert data['lf-private-targets']['fake-ip-prefix'].endswith('/16')
    assert not data['allow-lan']
    assert data['bind-address'] == '*'
    assert all(data[key] == 0 for key in ('port', 'socks-port', 'redir-port'))
    assert all(key not in data for key in ('inet6-address', 'congestion-controller', 'route-exclude-address'))
    assert data['dns']['enhanced-mode'] == ('fake-ip' if expected['tun'] else 'redir-host')
    assert data['dns']['fake-ip-disable-mapping'] is (expected['tun'] and expected['proxyOnly'])
    assert data['dns']['fake-ip-range'] == expected['fakeIpRange']
    assert all(name in data['dns']['fake-ip-filter'] for name in expected['realTimeNames'])

    if expected['tun']:
        assert tun['device'] == expected['device']
        assert tun['stack'] == expected['stack']
        assert tun['mtu'] == expected['mtu']
        assert tun['route-exclude-address']
        health = json.loads(Path(case['health']).read_text())
        assert health['expected']['tun']['route-exclude-address'] == sorted(tun['route-exclude-address'])
        assert all((cidr in tun['route-exclude-address']) == expected['privateRoutes']
                   for cidr in expected['privateV4'])
        assert tun['auto-route'] and tun['auto-redirect'] and tun['strict-route']
        assert tun['dns-hijack'] == ['any:53', 'tcp://any:53']
        assert tun['dns-mode'] == 'hijack'
        for key, value in expected['routing'].items():
            assert tun[key] == value, (case['name'], key)
        assert tun['inet6-address'] == ([expected['address']] if expected['ipv6'] else [])
    else:
        assert 'dns-hijack' not in tun and 'inet6-address' not in tun
    groups = {group['name']: group for group in data['proxy-groups']}
    strict_catchall = expected['proxyOnly'] or expected['remoteOnlyCatchAll']
    assert groups['Catchall']['proxies'] == (['Choice'] if strict_catchall else ['DIRECT', 'Choice'])
    assert groups['Unrelated']['proxies'] == ['DIRECT', 'Remote']
    assert groups['Choice']['url'] == expected['delayUrl']
    assert groups['Choice']['interval'] >= 300
    if expected['proxyOnly']:
        assert data['rules'] == ['IN-NAME,lf-strict,lf-remote', 'MATCH,Catchall']
    else:
        assert 'DOMAIN-SUFFIX,msftconnecttest.com,DIRECT' in data['rules']
        for domain in expected['probeDomains']:
            rule = f'DOMAIN-SUFFIX,{domain},Catchall'
            assert data['rules'].index(rule) < data['rules'].index('DOMAIN-SUFFIX,ip.cn,DIRECT')

    if case['name'] == 'default':
        policy['lf-private-targets']['blocked-domains-file'] = ''
        (output / 'policy.json').write_text(json.dumps(policy))
        (output / 'profile.yaml').write_bytes(worker.render(document, {}, policy,
            probe_domains=expected['probeDomains'], remote_only_catchall=expected['remoteOnlyCatchAll']))
    print(f"{case['name']}: managed source profile passed")
