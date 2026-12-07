"""Check named marks and chain reachability in the generated firewall modes."""

from collections import defaultdict
import importlib.util
import json
import os
from pathlib import Path
import re
import subprocess
import sys
from unittest.mock import patch


FAMILY = re.compile(r"\b0x4c46[0-9a-f]{4}\b", re.IGNORECASE)


def mark_values(value):
    if isinstance(value, dict):
        for item in value.values():
            yield from mark_values(item)
    elif isinstance(value, list):
        for item in value:
            yield from mark_values(item)
    elif isinstance(value, str):
        yield from (int(mark, 16) for mark in FAMILY.findall(value))
    elif type(value) is int and 0x4c460000 <= value <= 0x4c46ffff:
        yield value


def jump_targets(value):
    if isinstance(value, dict):
        for key, item in value.items():
            if key in ("jump", "goto"):
                yield item["target"]
            else:
                yield from jump_targets(item)
    elif isinstance(value, list):
        for item in value:
            yield from jump_targets(item)


def reached_chains(entries):
    chains = {}
    rules = defaultdict(list)
    for entry in entries:
        if chain := entry.get("chain"):
            chains[chain["family"], chain["table"], chain["name"]] = chain
        if rule := entry.get("rule"):
            rules[rule["family"], rule["table"], rule["chain"]].append(rule["expr"])

    pending = [key for key, chain in chains.items() if "hook" in chain]
    reached = set()
    while pending:
        key = pending.pop()
        if key in reached:
            continue
        reached.add(key)
        pending.extend((*key[:2], target) for target in jump_targets(rules.get(key, [])))
    assert rules.keys() <= reached, f"Nonempty chains with no path from a hook: {sorted(rules.keys() - reached)}"
    return len(chains), sum(map(len, rules.values()))


def check_marks(rules, named, scope):
    unknown = set(mark_values(rules)) - named
    assert not unknown, f"{scope}: unregistered firewall marks {sorted(map(hex, unknown))}"


def load_module(path):
    spec = importlib.util.spec_from_file_location(path.stem, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def main(source, registry, expected, settings_path, namespace, nft, lkl):
    registry = json.loads(registry.read_text())
    named = {int(mark, 16) for mark in registry.values()}
    recovery = int(registry["sourceRecoveryConnmark"], 16)

    for path in source.rglob("*"):
        if path.suffix in (".nix", ".py", ".sh", ".nft") and path != source / "firewall/marks.nix":
            assert not FAMILY.search(path.read_text()), f"{path}: use a named firewall mark"

    for mode in ("direct", "proxy", "blocked"):
        entries = json.loads((expected / f"{mode}.json").read_text())["nftables"]
        check_marks(entries, named, mode)
        chain_count, rule_count = reached_chains(entries)
        print(f"{mode}: checked {chain_count} chains and {rule_count} rules")
        chains = {rule["chain"] for entry in entries if (rule := entry.get("rule"))
                  and recovery in mark_values(rule["expr"])}
        required = {"lf_source_recovery_output", "lf_source_recovery_grant", "lf_source_recovery_input",
                    "lf_dns_egress_guard"}
        if mode == "blocked":
            required.add("lf_blocked_guard")
        elif mode == "proxy":
            required.add("lf_lease_output")
        assert chains == required, f"{mode}: recovery mark appears in {sorted(chains)}, expected {sorted(required)}"

    routing = load_module(source / "proxy/routing.py")
    normalizer = load_module(source / "firewall/rules.py")

    def compile_rules(text):
        rendered = subprocess.run([nft, "-e", "-j", "-f", "-"], input=text, text=True,
                                  stdout=subprocess.PIPE, env=os.environ | {"LD_PRELOAD": str(lkl)},
                                  timeout=15, check=True)
        return normalizer.unwrap(json.loads(rendered.stdout))["nftables"]

    ns_entries = compile_rules(namespace.read_text())
    check_marks(ns_entries, named, "core network namespace")
    reached_chains(ns_entries)

    settings = json.loads(settings_path.read_text())
    with patch.object(routing, "binding", side_effect=FileNotFoundError):
        blocked = routing.firewall(settings, "blocked")
    with patch.object(routing, "binding", return_value={"routing_requested": "proxy-only", "routing_phase": "preparing"}):
        strict = routing.firewall(settings, "proxy")
    for scope, rules in (("blocked runtime routing", blocked), ("strict runtime routing", strict)):
        entries = compile_rules(rules)
        check_marks(entries, named, scope)
        reached_chains(entries)
        match = (f'meta mark {registry["sourceRecoveryConnmark"]} ct mark {registry["sourceRecoveryConnmark"]}'
                 f' {routing.PROVE_ALLOW}')
        assert rules.count(match) == 2, f"{scope}: missing source recovery ingress or egress rule"
        guards = [chain for entry in entries if (chain := entry.get("chain")) and chain["table"] == "lf_policy_guard"]
        assert {chain["name"] for chain in guards} == {
            "lf_routing_clear_input", "lf_routing_require_input",
            "lf_routing_clear_postrouting", "lf_routing_require_postrouting",
        }
    with patch.object(routing, "binding", return_value={"routing_requested": "rules"}):
        compatibility = routing.firewall(settings, "proxy")
    for rules in (routing.firewall(settings, "direct"), compatibility):
        assert reached_chains(compile_rules(rules)) == (0, 0)


if __name__ == "__main__":
    main(*map(Path, sys.argv[1:]))
