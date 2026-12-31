"""Bounded, offline content checks. Run only as the unprivileged core identity."""
import argparse
import base64
from collections import Counter
import hashlib
import ipaddress
import json
from pathlib import Path
import resource
import re
import sys

import yaml

CATEGORIES = frozenset(('yaml_structure', 'private_server', 'certificate', 'empty_nodes',
    'group_reference', 'hosts_override', 'provider_change', 'rule_provider_change',
    'sensitive_route', 'protected_route', 'route_unknown', 'rule_volume', 'node_volume',
    'host_concentration', 'plaintext_credentials', 'broad_route', 'audit_error'))


class InvalidYaml(ValueError):
    pass


class Loader(yaml.SafeLoader):
    def construct_mapping(self, node, deep=False):
        mapping = {}
        for key_node, value_node in node.value:
            key = self.construct_object(key_node, deep=deep)
            if not isinstance(key, str) or key in mapping:
                raise InvalidYaml('yaml_structure')
            mapping[key] = self.construct_object(value_node, deep=deep)
        return mapping


def load(path):
    data = Path(path).read_bytes()
    if len(data) > 32 * 1024 * 1024:
        raise InvalidYaml('yaml_structure')
    value = yaml.load(data, Loader=Loader)
    if not isinstance(value, dict):
        raise InvalidYaml('yaml_structure')
    # Reject recursive/excessive alias expansion; the core and this worker must
    # not disagree about a cyclic or exponentially expanded YAML structure.
    count = 0
    def walk(item, ancestors=frozenset(), depth=0):
        nonlocal count
        count += 1
        if count > 500000 or depth > 50:
            raise InvalidYaml('yaml_structure')
        if isinstance(item, (dict, list)):
            if id(item) in ancestors:
                raise InvalidYaml('yaml_structure')
            children = item.values() if isinstance(item, dict) else item
            for child in children:
                walk(child, ancestors | {id(item)}, depth + 1)
    walk(value)
    return value


def insecure(value, strict=False):
    if isinstance(value, dict):
        for key, child in value.items():
            if key.casefold().replace('_', '-') == 'skip-cert-verify' and not (
                    child is False or not strict and (type(child) in (int, float) and child == 0 or
                    isinstance(child, str) and child in ('0', 'f', 'F', 'false', 'False', 'FALSE'))):
                return True
            if insecure(child, strict):
                return True
    return isinstance(value, list) and any(insecure(child, strict) for child in value)


NODE_IDENTITY = ('type', 'port', 'servername', 'sni', 'public-key', 'name-cert-verify',
                 'fingerprint', 'ca', 'ca-str', 'certificate')
NODE_AUTHENTICATION = ('password', 'username', 'uuid', 'private-key', 'token', 'auth', 'auth-str',
                       'psk', 'obfs-password', 'short-id')


def canonical_fields(node):
    fields = {}
    for key, value in node.items():
        if not key.isascii():
            raise InvalidYaml('yaml_structure')
        name = key.lower().replace('_', '-')
        if name in fields:
            raise InvalidYaml('yaml_structure')
        fields[name] = value
    return fields


def transport_peer(node):
    """Preview the configured credential checked at the managed leaf dial."""
    try:
        fields = canonical_fields(node)
        kind = node.get('type')
        if (kind not in ('http', 'socks5', 'vless', 'vmess', 'trojan')
                or kind != 'trojan' and fields.get('tls') is not True
                or fields.get('network') not in (None, '', 'tcp') or insecure(node, strict=True)
                or any(fields.get(key) for key in ('dialer-proxy', 'plugin', 'smux', 'shadow-tls-opts',
                                                   'restls-opts', 'jls-opts', 'tlsmirror-opts'))):
            return None
        if reality := fields.get('reality-opts'):
            if kind in ('http', 'socks5') or not isinstance(reality, dict):
                return None
            key = canonical_fields(reality).get('public-key')
            if isinstance(key, str):
                key = key.replace('\r', '').replace('\n', '')
                if re.fullmatch('[a-zA-Z0-9_-]{43}', key):
                    return f'{kind}:reality:{hashlib.sha256(base64.urlsafe_b64decode(key + "=")).hexdigest()}'
            return None
        pin = fields.get('fingerprint')
        if isinstance(pin, str):
            pin = pin.replace(':', '').strip().lower()
            if re.fullmatch('[a-f0-9]{64}', pin):
                return f'{kind}:tls-leaf:{pin}'
        return None
    except InvalidYaml:
        return None


def node_policy(node):
    fields = canonical_fields(node)
    endpoint = fields.get('lf-source-server', fields.get('server'))
    identity = [endpoint, *(fields.get(key) for key in NODE_IDENTITY)]
    authentication = [fields.get(key) for key in NODE_AUTHENTICATION]
    transport = {key: value for key, value in fields.items()
                 if key not in NODE_IDENTITY and key not in NODE_AUTHENTICATION
                 and key not in ('name', 'server', 'lf-source-server')}
    # ParseProxy handles this wrapper with an exact map lookup, outside its
    # case-insensitive adapter decoder.
    if 'smux' not in node:
        transport.pop('smux', None)
    reality = transport.get('reality-opts')
    if isinstance(reality, dict):
        remaining = canonical_fields(reality)
        identity.append(remaining.pop('public-key', None))
        authentication.append(remaining.pop('short-id', None))
        transport['reality-opts'] = remaining
    else:
        identity.append(None)
        authentication.append(None)
    return tuple(json.dumps(value, sort_keys=True, allow_nan=False)
                 for value in (identity, authentication, transport))


def graph(document):
    nodes, groups, providers = document.get('proxies') or [], document.get('proxy-groups') or [], document.get('proxy-providers') or {}
    if not isinstance(nodes, list) or not isinstance(groups, list) or not isinstance(providers, dict):
        raise InvalidYaml('yaml_structure')
    if not all(isinstance(n, dict) and isinstance(n.get('name'), str) for n in nodes + groups):
        raise InvalidYaml('yaml_structure')
    names = [n['name'] for n in nodes + groups]
    if len(names) != len(set(names)) or any(not n for n in names):
        raise InvalidYaml('yaml_structure')
    return {n['name']: n for n in nodes}, {g['name']: g for g in groups}, providers


def references_name(value, names):
    """Reject name-bound grants, dialers and other references outside member lists."""
    if isinstance(value, dict):
        return any(key in names or references_name(item, names) for key, item in value.items())
    if isinstance(value, list):
        return any(references_name(item, names) for item in value)
    return isinstance(value, str) and (value.strip() in names or value.partition('#')[2] in names)


def rename_projection(before, after, catalog=None):
    """Reconstruct the only allowed candidate from the settled document in order."""
    old, groups, providers = graph(before)
    new, _, _ = graph(after)
    renames = {a: b for a, b in zip(old, new, strict=True) if a != b}
    changed = set(renames) | set(renames.values())
    reserved = {'DIRECT', 'COMPATIBLE', 'REJECT', 'REJECT-DROP', 'PASS', 'GLOBAL', 'DNS', 'lf-remote', 'lf-dns'}
    if (not renames or providers or set(renames) & new.keys() or old.keys() & set(renames.values())
            or changed & reserved or any(name != name.strip() for name in changed)):
        raise ValueError('ambiguous rename')
    other = {k: v for k, v in before.items() if k not in ('proxies', 'proxy-groups')}
    if (references_name(other, changed)
            or any(token.strip() in changed for rule in before['rules'] for token in rule.split(','))):
        raise ValueError('name-bound policy')
    leaves = []
    for name, node in old.items():
        if references_name({k: v for k, v in node.items() if k != 'name'}, changed):
            raise ValueError('name-bound node')
        leaves.append(dict(node, name=renames.get(name, name)))
    projected = []
    kinds = {'select': 'Selector', 'url-test': 'URLTest', 'fallback': 'Fallback'}
    for name, group in groups.items():
        members = group['proxies']
        if (not isinstance(members, list) or not members or group['type'] not in kinds
                or any(k in group for k in ('use', 'filter', 'exclude-filter', 'include-all'))
                or references_name({k: v for k, v in group.items() if k != 'proxies'}, changed)):
            raise ValueError('ambiguous group')
        if catalog is not None:
            live = catalog[name]
            if (live['type'] != kinds[group['type']] or live['all'] != members
                    or live['now'] not in members):
                raise ValueError('unconfirmed selection')
        projected.append(dict(group, proxies=[renames.get(item, item) for item in members]))
    return renames, {**other, 'proxies': leaves, 'proxy-groups': projected}


def retains_exits(before, after, catalog=None, *, issues=None):
    """Keep each manual choice and its logical peer across automatic reloads.

    Without a running catalog a saved selector could name any former member.
    Preserve all of them, including the implicit default used on a cache miss.
    """
    old, groups, _ = graph(before)
    new, updated, _ = graph(after)

    def catchall(document):
        kind, name = document['rules'][-1].split(',')
        if kind.strip().upper() != 'MATCH':
            raise ValueError('unknown catch-all')
        return name.strip()

    def retained(name, seen):
        if name in old:
            if name not in new:
                return 'choice-missing'
            if node_policy(old[name])[0] != node_policy(new[name])[0]:
                return 'peer-changed'
            return None
        if name in seen or name not in groups or name not in updated:
            return 'group-unconfirmed'
        a, b = groups[name], updated[name]
        if a['type'] != 'select' or b['type'] != 'select':
            # An explicitly chosen automatic group owns its own switching.
            # Do not allow a refresh to replace it or change its membership.
            if a != b or a['type'] not in ('url-test', 'fallback'):
                return 'group-changed'
            selected = a['proxies']
        else:
            choices, candidates = a['proxies'], b['proxies']
            if not choices or not candidates:
                return 'group-unconfirmed'
            selected = choices
            if catalog is not None:
                live = catalog.get(name) or {}
                if live.get('type') != 'Selector' or live.get('all') != choices or live.get('now') not in choices:
                    return 'selection-unconfirmed'
                if live['now'] not in candidates:
                    return 'choice-missing'
                selected = [live['now']]
            elif set(choices) != set(candidates):
                return 'members-changed'
            elif choices[0] != candidates[0]:
                return 'default-changed'
        for item in selected:
            issue = retained(item, seen | {name})
            if issue:
                return issue
        return None

    # Report both affected roles without exposing any subscription group or leaf.
    match = catchall(before)
    results = {'lf-remote': retained('lf-remote', set()),
               'MATCH': retained(match, set()) if match == catchall(after) else 'group-changed'}
    if issues is not None:
        issues.update({role: code for role, code in results.items() if code})
    return not any(results.values())


def only_node_names(baseline, candidate, before, after, catalog):
    """Check both canonical worker outputs. A failed proof never changes the audit verdict."""
    targets = before['lf-private-targets']
    if (before.get('mode') != 'rule' or targets.get('proxy-only') is not False
            or targets.get('single-egress', False) is not False or not isinstance(catalog, dict)):
        return False
    old_data, new_data = (Path(path).with_name('source-data.json').read_bytes()
                          for path in (baseline, candidate))
    source = json.loads(old_data)
    changes, expected_source = rename_projection(source, json.loads(new_data))
    rendered_changes, expected = rename_projection(before, after, catalog)
    if changes != rendered_changes:
        return False
    # Exact serialization also distinguishes booleans from integers and rejects
    # duplicate JSON keys, extra YAML directives and unaccounted-for edits.
    for document, data in ((source, old_data), (expected_source, new_data)):
        if json.dumps(document, sort_keys=True, ensure_ascii=False, allow_nan=False).encode() != data:
            return False
    return all(yaml.safe_dump(document, allow_unicode=True, sort_keys=True).encode() == Path(path).read_bytes()
               for document, path in ((before, baseline), (expected, candidate)))


def route(document, host, suffix=False):
    """Conservative proof for one exact domain, not a general Mihomo evaluator."""
    nodes, groups, providers = graph(document)
    def leaf(name, seen=frozenset()):
        if (name in nodes or name in groups) and name in ('DIRECT', 'COMPATIBLE', 'REJECT', 'REJECT-DROP', 'PASS', 'GLOBAL'):
            return 'unknown'
        if name in ('DIRECT', 'COMPATIBLE'):
            return 'direct'
        if name in ('REJECT', 'REJECT-DROP'):
            return 'reject'
        if name in seen:
            return 'unknown'
        if name in nodes:
            kind = nodes[name].get('type')
            if not isinstance(kind, str) or not kind:
                return 'unknown'
            kind = kind.lower()
            return ('direct' if kind in ('direct', 'compatible') else 'reject' if kind == 'reject'
                    else 'unknown' if kind in ('pass', 'dns', 'rematch') else 'proxy')
        group = groups.get(name)
        if not group or any(group.get(key) for key in ('use', 'include-all', 'include-all-proxies',
                                                       'include-all-providers', 'filter', 'exclude-filter')):
            return 'unknown'
        values = {leaf(n, seen | {name}) for n in group.get('proxies', [])}
        return values.pop() if len(values) == 1 else 'unknown'
    mode = document.get('mode', 'rule')
    if mode == 'direct':
        return 'direct'
    if mode != 'rule':
        return 'unknown'
    outcomes = set()
    def proven(policy):
        outcomes.add(leaf(policy))
        return next(iter(outcomes)) if len(outcomes) == 1 else 'unknown'
    for rule in document.get('rules') or []:
        if not isinstance(rule, str):
            return 'unknown'
        parts = [s.strip() for s in rule.split(',')]
        kind = parts[0].upper()
        if kind == 'IN-NAME' and len(parts) == 3 and (parts[1] == 'lf-strict'
                or parts[1] == 'lf-identity' and document.get('lf-private-targets', {}).get('chain') is True):
            continue
        if kind in ('MATCH', 'FINAL') and len(parts) == 2:
            return proven(parts[1])
        if kind not in ('DOMAIN', 'DOMAIN-SUFFIX', 'DOMAIN-KEYWORD') or len(parts) != 3:
            return 'unknown'
        pattern = parts[1].lower().rstrip('.')
        if not pattern:
            return 'unknown'
        if suffix:
            # Overapproximate every subdomain, rather than inferring a suffix
            # guarantee from its apex and a few sample names. Mixed outcomes
            # conservatively remain unknown, including intersecting keywords.
            if kind == 'DOMAIN':
                overlaps = pattern == host or pattern.endswith('.' + host)
                covers = False
            elif kind == 'DOMAIN-SUFFIX':
                covers = host == pattern or host.endswith('.' + pattern)
                overlaps = covers or pattern.endswith('.' + host)
            else:
                overlaps, covers = True, pattern in host
            if overlaps:
                outcomes.add(leaf(parts[2]))
            if covers:
                return next(iter(outcomes)) if len(outcomes) == 1 else 'unknown'
            continue
        match = (host == pattern if kind == 'DOMAIN' else
                 host == pattern or host.endswith('.' + pattern) if kind == 'DOMAIN-SUFFIX' else pattern in host)
        if match:
            return leaf(parts[2])
    return 'unknown'


def audit(candidate, baseline=None, settings=None):
    settings = settings or {}
    deny, warn, unknown = Counter(), Counter(), Counter()
    changed_nodes = set()
    try:
        nodes, groups, providers = graph(candidate)
        old_nodes, _, _ = graph(baseline) if baseline is not None else ({}, {}, {})
        allowed = [ipaddress.ip_network(n) for n in settings.get('allowed_server_cidrs', [])]
        strict = settings.get('strict_semantics')
        previous = {name: node_policy(node) for name, node in old_nodes.items()} if strict else {}
        previous_variants = set(previous.values())
        changes = ('node_identity', 'node_authentication', 'node_transport')
        for node in nodes.values():
            if strict:
                if node.get('type') in ('http', 'socks5') and not node.get('tls') and (node.get('username') or node.get('password')):
                    deny['plaintext_credentials'] += 1
                current = node_policy(node)
                if node['name'] in previous:
                    categories = [category for category, old, new in
                                  zip(changes, previous[node['name']], current) if old != new]
                elif baseline is not None and current not in previous_variants:
                    # A new alias with identical permissions is harmless.
                    # A different leaf has no name-bound authorization baseline.
                    categories = changes
                else:
                    categories = ()
                if categories:
                    deny.update(categories)
                    changed_nodes.add(node['name'])
            server = node.get('server')
            if isinstance(server, str):
                try:
                    ip = ipaddress.ip_address(server.strip('[]'))
                except ValueError:
                    ip = None
                if ip is not None and (ip.is_multicast or (
                        not ip.is_global and not any(ip in net for net in allowed))):
                    deny['private_server'] += 1
            if insecure(node):
                deny['certificate'] += 1
        if not nodes and not providers:
            deny['empty_nodes'] += 1
        known = set(nodes) | set(groups) | {'DIRECT', 'COMPATIBLE', 'REJECT', 'REJECT-DROP', 'PASS', 'GLOBAL'}
        for group in groups.values():
            refs, uses = group.get('proxies') or [], group.get('use') or []
            if not isinstance(refs, list) or not isinstance(uses, list) or not all(isinstance(v, str) for v in refs + uses):
                raise InvalidYaml('yaml_structure')
            if not refs and not uses and not any(group.get(k) for k in ('include-all', 'include-all-proxies', 'include-all-providers')):
                deny['empty_nodes'] += 1
            if any(n not in known for n in refs) or any(n not in providers for n in uses):
                deny['group_reference'] += 1
        # Root's managed parser remains responsible for provider payloads and
        # paths. Source trust permits an initial provider; later changes require
        # the settled configuration to agree, rather than trusting the candidate.
        for field, category in (('hosts', 'hosts_override'), ('proxy-providers', 'provider_change'), ('rule-providers', 'rule_provider_change')):
            before = (baseline or {}).get(field) or {}
            after = candidate.get(field) or {}
            if not isinstance(after, dict):
                raise InvalidYaml('yaml_structure')
            if field == 'hosts':
                # A subscription, including a previously imported snapshot,
                # cannot grant itself permission to override local resolution.
                allowed = settings.get('allowed_hosts', {})
                if not isinstance(allowed, dict) or any(
                        key not in allowed or allowed[key] != value
                        for key, value in after.items()):
                    deny[category] += 1
            elif baseline is not None:
                if before != after:
                    deny[category] += 1
            elif field == 'rule-providers' or settings.get('subscription_trust', 'source') == 'fixed':
                if after:
                    deny[category] += 1
        sensitive = [domain.lower().rstrip('.') for domain in settings.get('sensitive_domains', [])]
        declarations = settings.get('protected_routes', {})
        protected = {domain.lower().rstrip('.'): route for domain, route in declarations.items()}
        if len(protected) != len(declarations) or any(not domain or outcome not in ('proxy', 'direct', 'reject')
                                                     for domain, outcome in protected.items()):
            raise InvalidYaml('yaml_structure')
        # Include explicitly mentioned subdomains, so an override below a
        # user-listed sensitive suffix cannot be hidden by testing only its apex.
        uncertain = set()
        for domain, expected in protected.items():
            outcome = route(candidate, domain)
            if outcome == 'unknown':
                uncertain.add(domain)
            elif outcome != expected:
                deny['protected_route'] += 1
        targets = set(sensitive)
        for document in (candidate, baseline or {}):
            for rule in document.get('rules') or []:
                parts = [part.strip() for part in rule.split(',')] if isinstance(rule, str) else []
                if len(parts) >= 3 and parts[0].upper() in ('DOMAIN', 'DOMAIN-SUFFIX'):
                    domain = parts[1].lower().rstrip('.')
                    if any(domain == d or domain.endswith('.' + d) for d in sensitive):
                        targets.add(domain)
                elif len(parts) >= 3 and parts[0].upper() == 'DOMAIN-KEYWORD':
                    keyword = parts[1].lower().strip('.')
                    for domain in sensitive:
                        if keyword and keyword not in domain:
                            targets.add(keyword + '.' + domain)
        for domain in targets:
            after = route(candidate, domain)
            before = route(baseline, domain) if baseline is not None else None
            if after == 'unknown' or (baseline is not None and before == 'unknown'):
                uncertain.add(domain)
            elif baseline is not None and before != after and (settings.get('strict_semantics') or before == 'direct'):
                deny['sensitive_route'] += 1
        for domain in sensitive:
            if domain not in uncertain and (route(candidate, domain, suffix=True) == 'unknown' or (
                    baseline is not None and route(baseline, domain, suffix=True) == 'unknown')):
                uncertain.add(domain)
        if uncertain:
            unknown['route_unknown'] += len(uncertain)
        rules = candidate.get('rules') or []
        if not isinstance(rules, list) or not all(isinstance(v, str) for v in rules):
            raise InvalidYaml('yaml_structure')
        if len(nodes) > 1 and len({n.get('server') for n in nodes.values()}) == 1:
            warn['host_concentration'] += 1
        if baseline is not None:
            before_rules = baseline.get('rules') or []
            if len(before_rules) and abs(len(rules) - len(before_rules)) * 2 >= len(before_rules):
                warn['rule_volume'] += 1
            if len(old_nodes) and len(nodes) * 2 <= len(old_nodes):
                warn['node_volume'] += 1
            old_values = {json.dumps(n, sort_keys=True) for n in old_nodes.values()}
            for n in nodes.values():
                if n.get('type') in ('http', 'socks5') and not n.get('tls') and (n.get('username') or n.get('password')) and json.dumps(n, sort_keys=True) not in old_values:
                    warn['plaintext_credentials'] += 1
            old_rules = set(before_rules)
            for rule in rules:
                parts = rule.split(',')
                if rule not in old_rules and len(parts) >= 3 and parts[0].upper() in ('GEOSITE', 'GEOIP') and parts[2] not in ('DIRECT', 'REJECT', 'REJECT-DROP'):
                    warn['broad_route'] += 1
    except (ValueError, TypeError, KeyError, RecursionError):
        deny['yaml_structure'] += 1
    return dict(verdict='deny' if deny else 'unknown' if unknown else 'warn' if warn else 'pass',
                deny=dict(deny), warn=dict(warn), unknown=dict(unknown), changed_nodes=len(changed_nodes))


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('settings')
    parser.add_argument('candidate')
    parser.add_argument('--baseline')
    parser.add_argument('--compare-names', action='store_true')
    parser.add_argument('--retain-defaults', action='store_true')
    args = parser.parse_args()
    resource.setrlimit(resource.RLIMIT_AS, (512 * 1024 * 1024,) * 2)
    resource.setrlimit(resource.RLIMIT_CPU, (5, 5))
    try:
        candidate = load(args.candidate)
        baseline = load(args.baseline) if args.baseline else None
        result = audit(candidate, baseline, json.loads(Path(args.settings).read_text()))
        if (args.compare_names or args.retain_defaults) and baseline is not None:
            try:
                catalog = json.load(sys.stdin)['proxies'] if args.compare_names else None
                issues = {}
                result['exits_preserved'] = retains_exits(baseline, candidate, catalog, issues=issues)
                if issues:
                    result['selection_issues'] = issues
                if args.compare_names and result['verdict'] in ('pass', 'warn'):
                    result['names_only'] = only_node_names(args.baseline, args.candidate, baseline, candidate, catalog)
            except (OSError, ValueError, IndexError, KeyError, TypeError, AttributeError, yaml.YAMLError, RecursionError):
                result['names_only'] = False
    except (OSError, ValueError, yaml.YAMLError, RecursionError, MemoryError):
        result = dict(verdict='deny', deny={'yaml_structure': 1}, warn={}, unknown={})
    print(json.dumps(result, separators=(',', ':')))


if __name__ == '__main__':
    main()
