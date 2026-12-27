"""Match the complete iproute2 JSON records for managed policy rules."""

import ipaddress


def normalize(rule):
    value = dict(rule)
    # Attachment can change after the owning interface is deleted.
    value.pop('iif_detached', None)
    value.pop('oif_detached', None)
    # ip -N emits FR_ACT_UNREACHABLE as 7.
    if str(value.get('action')) == '7':
        value['action'] = 'unreachable'
    if 'table' in value:
        value['table'] = {'main': '254', 'local': '255', 'default': '253'}.get(
            str(value['table']), str(value['table']))
        value.setdefault('action', 'lookup')
    if 'protocol' in value:
        value['protocol'] = str(value['protocol'])
        if value['protocol'] == '0':
            del value['protocol']
    if 'ipproto' in value:
        protocol = str(value['ipproto'])
        # ip -N -j can render ICMP selectors as ipproto-<number>.
        value['ipproto'] = {
            'icmp': '1', 'ipproto-1': '1',
            'ipv6-icmp': '58', 'icmpv6': '58', 'ipproto-58': '58',
        }.get(protocol, protocol)
    if 'fwmark' in value:
        value['fwmark'] = int(str(value['fwmark']), 0)
        if 'fwmask' in value and int(str(value['fwmask']), 0) == 0xffffffff:
            del value['fwmask']
    return value


def expected(priority, arguments):
    record = {'priority': priority, 'src': 'all'}
    tokens = iter(arguments)
    for key in tokens:
        if key == 'unreachable':
            record['action'] = key
            continue
        value = str(next(tokens))
        if key == 'uidrange':
            record['uid_start'], record['uid_end'] = map(int, value.split('-'))
        elif key == 'to':
            network = ipaddress.ip_network(value, strict=False)
            record['dst'] = str(network.network_address)
            if network.prefixlen != network.max_prefixlen:
                record['dstlen'] = network.prefixlen
        else:
            field = 'table' if key == 'lookup' else key
            record[field] = value
    return normalize(record)


def rule_deletions(family, wanted, existing):
    """Count exact managed rules, rejecting ambiguous kernel deletions."""
    matches = existing.count(wanted)
    if not matches:
        return 0
    # The delete command cannot filter on the absence of extra selectors.
    # Refuse deletion if a same-priority rule might also match it.
    selectors = {key: value for key, value in wanted.items() if (key, value) != ('src', 'all')}
    for other in existing:
        if other == wanted or other['priority'] != wanted['priority']:
            continue
        if all(other.get(key) == value for key, value in selectors.items()):
            raise ValueError(f"IPv{family} ambiguous policy rule at priority {wanted['priority']}")
    return matches
