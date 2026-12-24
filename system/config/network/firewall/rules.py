"""Compare our nft tables structurally; rule order is part of the policy."""

import argparse
import ipaddress
import json
from pathlib import Path
import re
import sys


TABLES = {"lf_filter", "lf_nat", "lf_mangle", "lf_proxymode_nat"}
DYNAMIC_CHAINS = {"proxymode_drops", "proxymode_tail", "proxymode_forward",
                  "lf_blocked_guard", "lf_guest_guard", "proxymode_tproxy",
                  "lf_host_egress_guard", "lf_host_direct", "lf_tailnet_guard", "lf_strict_reply_guard",
                  "lf_lease_output", "lf_lease_input", "lf_lease_forward", "lf_lease_ingress",
                  "lf_guard_require_output", "lf_guard_require_input", "lf_guard_require_forward",
                  "lf_guard_require_prerouting"}
ROUTING_GUARD_CHAINS = {"lf_routing_clear_input", "lf_routing_require_input",
                        "lf_routing_clear_postrouting", "lf_routing_require_postrouting"}
LEASE_SETS = {"dns_plaintext4": 4, "dns_split4": 4, "dns_split6": 6, "b_authorization": None,
              "source_recovery4": 4, "source_recovery6": 6, "magic_dns_link": None,
              "exit_probe4": 4, "exit_probe6": 6, "recovery_probe4": 4, "recovery_probe6": 6}


def lease_set(obj):
    """Ignore only bounded address leases, never their set/rule definitions."""
    value = dict(obj)
    elements = value.pop("elem", [])
    magic_dns = obj["name"] == "magic_dns_link"
    if magic_dns and len(elements) > 1:
        raise ValueError("multiple private DNS lease interfaces")
    for element in elements:
        data = element.get("elem", {}) if isinstance(element, dict) else {}
        address_value = data.get('val', '')
        # nft may omit an element's timeout when it uses the set default.
        # The complete set definition (including that bounded default) still
        # participates in exact policy comparison.
        timeout, expires = data.get("timeout", obj.get("timeout", 0)), data.get("expires", 0)
        if not (0 < timeout <= (135000 if magic_dns else 120000) and 0 <= expires <= timeout):
            raise ValueError("unbounded authorization lease")
        if magic_dns:
            if not (type(address_value) is int and 0 < address_value <= 2**31 - 1
                    or isinstance(address_value, str) and re.fullmatch(r'[a-zA-Z0-9_.:-]{1,15}', address_value)):
                raise ValueError("invalid private DNS lease interface")
            continue
        if obj['name'] == 'b_authorization':
            if address_value not in ('ipv4', 'ipv6', 2, 10):
                raise ValueError('invalid authorization family')
            continue
        if obj['name'].startswith(('source_recovery', 'exit_probe', 'recovery_probe')):
            parts = address_value.get('concat', []) if isinstance(address_value, dict) else []
            probe = obj['name'].startswith(('exit_probe', 'recovery_probe'))
            maximum = 24000 if obj['name'].startswith('recovery_probe') else 40000 if probe else 60000
            if (len(parts) != 4 or timeout > maximum or not isinstance(parts[0], str)
                    or not re.fullmatch(r'[a-zA-Z0-9_.:-]{1,15}', parts[0])
                    or type(parts[3]) is not int or not 1 <= parts[3] <= 65535):
                raise ValueError('invalid transport lease')
            if probe and parts[2] not in ('tcp', 'udp', 6, 17):
                raise ValueError('invalid exit probe protocol')
            for part in parts[1:2] if probe else parts[1:3]:
                address = ipaddress.ip_address(part)
                if address.version != LEASE_SETS[obj["name"]] or address.is_multicast or address.is_unspecified:
                    raise ValueError('invalid transport lease address')
            continue
        if obj['name'].startswith('dns_split'):
            parts = address_value.get('concat', []) if isinstance(address_value, dict) else []
            if len(parts) != 2 or not isinstance(parts[0], str) or not re.fullmatch(r'[a-zA-Z0-9_.:-]{1,15}', parts[0]):
                raise ValueError('invalid DNS lease interface')
            address_value = parts[1]
        address = ipaddress.ip_address(address_value)
        if address.version != LEASE_SETS[obj["name"]] or address.is_multicast or address.is_unspecified:
            raise ValueError("invalid DNS lease address")
    return value

# `nft -e` echoes the applied object with the protocol as its number, while
# `nft -j list ruleset` prints the name. Canonicalise both to the number so the
# build-time expected JSON compares equal to the live snapshot.
PROTO_NUMBERS = {
    "ip": 0, "icmp": 1, "igmp": 2, "ipip": 4, "tcp": 6, "egp": 8, "udp": 17,
    "ipv6": 41, "ipv6-route": 43, "ipv6-frag": 44, "gre": 47, "esp": 50,
    "ah": 51, "icmpv6": 58, "ipv6-icmp": 58, "ipv6-nonxt": 59, "ipv6-opts": 60,
    "ospf": 89, "pim": 103, "vrrp": 112, "sctp": 132, "udplite": 136,
}


def canonical_proto(value):
    if isinstance(value, str):
        return PROTO_NUMBERS.get(value.lower(), value)
    if isinstance(value, dict) and set(value) == {"set"} and isinstance(value["set"], list):
        return {"set": sorted((canonical_proto(x) for x in value["set"]),
                              key=lambda x: json.dumps(x, sort_keys=True))}
    return value


def is_protocol_field(left):
    if isinstance(left, dict):
        meta = left.get("meta")
        if isinstance(meta, dict) and meta.get("key") == "l4proto":
            return True
        ct = left.get("ct")
        if isinstance(ct, dict) and ct.get("key") == "protocol":
            return True
        payload = left.get("payload")
        if isinstance(payload, dict) and payload.get("field") == "protocol":
            return True
    return False


def normalize(value):
    if isinstance(value, list):
        return [normalize(item) for item in value]
    if not isinstance(value, dict):
        return value
    if set(value) == {"match"} and isinstance(value["match"], dict):
        match = value["match"]
        left = normalize(match.get("left"))
        right = normalize(match.get("right"))
        if is_protocol_field(left):
            right = canonical_proto(right)
        return {"match": {"op": match.get("op"), "left": left, "right": right}}
    result = {}
    for key, item in value.items():
        if key in {"handle", "index", "position"}:
            continue
        if key == "counter":
            result[key] = None
        elif key == "set" and isinstance(item, list):
            result[key] = sorted((normalize(x) for x in item), key=lambda x: json.dumps(x, sort_keys=True))
        else:
            result[key] = normalize(item)
    return result


def routing_guard_entry(kind, obj):
    return (kind in {"chain", "rule"} and obj.get("family") == "inet"
            and obj.get("table") == "lf_policy_guard"
            and obj.get("name" if kind == "chain" else "chain") in ROUTING_GUARD_CHAINS)


def policy(document):
    tables = {}
    for entry in document["nftables"]:
        if len(entry) != 1:
            raise ValueError("invalid nft entry")
        kind, obj = next(iter(entry.items()))
        if kind == "metainfo":
            continue
        # The runtime routing checker owns the hook definitions and rules for these chains.
        if routing_guard_entry(kind, obj):
            continue
        table = obj.get("name") if kind == "table" else obj.get("table")
        key = f'{obj["family"]} {table}'
        if key not in {"arp lf_arp", "inet lf_policy_guard"} and table not in TABLES:
            continue
        bucket = tables.setdefault(key, {"objects": {}, "rules": {}})
        if kind == "rule":
            bucket["rules"].setdefault(obj["chain"], []).append(normalize(obj))
        else:
            if kind == "set":
                # `count` is the live element count, not part of the set definition.
                obj = {field: item for field, item in obj.items() if field != "count"}
            if kind == "set" and key == "inet lf_filter" and obj.get("name") in LEASE_SETS:
                obj = lease_set(obj)
            if kind == "set" and key == "arp lf_arp" and obj.get("name") in {
                    "observe", "enforce", "gateways", "bindings"}:
                # The ARP reconciler checks the current link-scoped elements.
                obj = {k: v for k, v in obj.items() if k != "elem"}
            bucket["objects"][kind + ":" + obj.get("name", "")] = normalize(obj)
    if "inet lf_filter" not in tables:
        raise ValueError("inet lf_filter is missing")
    return tables


def static_policy(document):
    """Ignore mode rules, while still checking their chain/hook declarations."""
    return static_view(policy(document))


def static_view(tables):
    return {key: {"objects": table["objects"],
                  "rules": {name: body for name, body in table["rules"].items() if name not in DYNAMIC_CHAINS}}
            for key, table in tables.items() if key.split(" ", 1)[1] != "lf_proxymode_nat"}


def mode_view(tables):
    result = {}
    for key, table in tables.items():
        if key.split(" ", 1)[1] == "lf_proxymode_nat":
            result[key] = table
            continue
        active = {name: body for name, body in table["rules"].items() if name in DYNAMIC_CHAINS}
        if active:
            result[key] = {"rules": active}
    return result


def reject_bootstrap(actual):
    if any(e.get("table", {}).get("name") == "lf_bootstrap" for e in actual["nftables"]):
        raise ValueError("bootstrap policy still active beside the full policy")


def compare(expected, actual, static=False):
    extract = static_policy if static else policy
    exp, live = extract(expected), extract(actual)
    reject_bootstrap(actual)
    if exp.keys() != live.keys():
        raise ValueError(f"table mismatch: expected {sorted(exp)}, found {sorted(live)}")
    for table in exp:
        for kind in ("objects", "rules"):
            if exp[table][kind] != live[table][kind]:
                wanted, found = exp[table][kind], live[table][kind]
                for name in sorted(wanted.keys() | found.keys()):
                    if wanted.get(name) == found.get(name):
                        continue
                    left, right = wanted.get(name), found.get(name)
                    location = str(name)
                    if kind == 'rules':
                        left, right = left or [], right or []
                        for index in range(max(len(left), len(right))):
                            a = left[index] if index < len(left) else None
                            b = right[index] if index < len(right) else None
                            if a != b:
                                location += f' rule[{index}]'
                                left, right = a, b
                                break
                    encode = lambda value: json.dumps(value, sort_keys=True, separators=(',', ':'))[:2048]
                    raise ValueError(f"{table}: {kind} differ at {location}; "
                                     f"expected={encode(left)} actual={encode(right)}")


def install_markers(tables, redirect_port):
    host = tables["inet lf_filter"]["rules"]
    for name, statement in (("lf_blocked_guard", "drop"), ("proxymode_drops", "counter"),
                            ("proxymode_forward", "counter")):
        if any(statement in expr for rule in host.get(name, []) for expr in rule["expr"]):
            return True
    for family in ("ip", "ip6"):
        redirects = tables.get(f"{family} lf_proxymode_nat", {}).get("rules", {})
        if any(isinstance(expr.get("redirect"), dict) and expr["redirect"].get("port") == redirect_port
               for chain in redirects.values() for rule in chain for expr in rule["expr"]):
            return True
    return False


def prepare_window(directory):
    expected = {}
    for mode in ("direct", "proxy", "blocked"):
        view = policy(json.loads((directory / f"{mode}.json").read_text()))
        static = static_view(view)
        expected.setdefault("static", static)
        expected[mode] = {"rules": mode_view(view)}
        if static != expected["static"]:
            expected[mode]["static"] = static
    return expected


def window_matches(expected, actual, redirect_port):
    reject_bootstrap(actual)
    live = policy(actual)
    static, dynamic = static_view(live), mode_view(live)
    static_matches = expected["static"] == static
    matches = [mode for mode in ("direct", "proxy", "blocked") if expected[mode]["rules"] == dynamic
               and (expected[mode]["static"] == static if "static" in expected[mode] else static_matches)]
    if static_matches:
        matches.append("static")
    if install_markers(live, redirect_port):
        matches.append("active")
    return matches


def unwrap(document):
    """Turn `nft -e -j` (echo of applied commands) into `list ruleset` shape.

    `-e` wraps each applied object as {"add": {"rule": {...}}}; the live dump
    emits the bare {"rule": {...}}. Unwrapping makes the build-time expected
    JSON comparable with the runtime `nft -j list ruleset` output. Applying
    operations are echoed, but `flush` is not; see fold_mode for chains a mode
    fragment empties after the static rules were echoed.
    """
    result = []
    for entry in document.get("nftables", []):
        if len(entry) == 1:
            operation, inner = next(iter(entry.items()))
            if operation in {"add", "insert", "replace"} \
                    and isinstance(inner, dict) and len(inner) == 1:
                key, value = next(iter(inner.items()))
                result.append({key: value})
                continue
        result.append(entry)
    return {"nftables": result}


def chain_flushes(fragment):
    """Chains a mode fragment empties after the static rules were echoed."""
    targets, seen = [], set()
    for line in Path(fragment).read_text().splitlines():
        parts = line.split()
        if len(parts) == 5 and parts[0] == "flush" and parts[1] == "chain":
            key = (parts[2], parts[3], parts[4])
            if key in seen:
                raise ValueError("repeated chain flush")
            seen.add(key)
            targets.append(key)
    return targets


def fold_mode(static, mode, fragment, output):
    """Fold the mode fragment's chain flushes into the echoed expected rules.

    `nft -e -j` echoes rules that were added, not rules later removed by a
    `flush chain`, so an echo still contains static rules that the live kernel
    dropped. Remove exactly those leading rules for every flushed chain; any
    later rules in that chain are the fragment's own additions.
    """
    base = unwrap(static)["nftables"]
    live = unwrap(mode)["nftables"]
    static_rules = {}
    for entry in base:
        rule = entry.get("rule")
        if isinstance(rule, dict):
            key = (rule.get("family"), rule.get("table"), rule.get("chain"))
            static_rules.setdefault(key, []).append(rule)
    positions = {}
    for index, entry in enumerate(live):
        rule = entry.get("rule")
        if isinstance(rule, dict):
            key = (rule.get("family"), rule.get("table"), rule.get("chain"))
            positions.setdefault(key, []).append(index)
    dropped = set()
    for key in chain_flushes(fragment):
        prefix = static_rules.get(key, [])
        found = [live[index]["rule"] for index in positions.get(key, [])[:len(prefix)]]
        if found != prefix:
            raise ValueError("echo does not start with the static rules")
        dropped.update(positions.get(key, [])[:len(prefix)])
    with open(output, "w") as stream:
        json.dump({"nftables": [entry for index, entry in enumerate(live) if index not in dropped]},
                  stream, sort_keys=True, separators=(",", ":"))


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("command", choices=("compare", "compare-static", "address", "unwrap", "expected",
                                            "prepare-window", "window"))
    parser.add_argument("arguments", nargs="+")
    args = parser.parse_args()
    try:
        if args.command in {"compare", "compare-static"}:
            with open(args.arguments[0]) as stream:
                expected = json.load(stream)
            with open(args.arguments[1]) as stream:
                actual = json.load(stream)
            compare(expected, actual, static=args.command == "compare-static")
        elif args.command == "unwrap":
            with open(args.arguments[0]) as stream:
                document = json.load(stream)
            with open(args.arguments[1], "w") as stream:
                json.dump(unwrap(document), stream, sort_keys=True, separators=(",", ":"))
        elif args.command == "expected":
            with open(args.arguments[0]) as stream:
                static = json.load(stream)
            with open(args.arguments[1]) as stream:
                mode = json.load(stream)
            fold_mode(static, mode, args.arguments[2], args.arguments[3])
        elif args.command == "prepare-window":
            directory = Path(args.arguments[0])
            (directory / "window.json").write_text(json.dumps(prepare_window(directory), separators=(",", ":")))
        elif args.command == "window":
            with open(args.arguments[0]) as stream:
                expected = json.load(stream)
            with open(args.arguments[1]) as stream:
                actual = json.load(stream)
            print(" ".join(window_matches(expected, actual, int(args.arguments[2]))))
        else:
            network = ipaddress.ip_network(args.arguments[0], strict=False)
            for line in sys.stdin:
                try:
                    address = ipaddress.ip_address(line.strip())
                except ValueError:
                    continue
                if address in network:
                    print(address)
                    return 0
            return 1
    except (ValueError, KeyError, TypeError, OSError) as error:
        print(f"netsec: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
