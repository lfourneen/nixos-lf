"""Bind each Tailscale login to the addresses of one phone client."""
from ipaddress import ip_address


def address_set(values):
    if not isinstance(values, list) or not values:
        raise ValueError("missing phone addresses")
    if any(not isinstance(value, str) or "%" in value for value in values):
        raise ValueError("invalid phone address")
    addresses = frozenset(map(ip_address, values))
    if len({ip.version for ip in addresses}) != len(values):
        raise ValueError("expected at most one address per family per device")
    return addresses


def identities(policy):
    # Old credentials describe one device directly on the policy.
    if "devices" in policy and ("login" in policy or "addresses" in policy):
        raise ValueError("ambiguous phone policy")
    devices = policy.get("devices", [policy])
    if not isinstance(devices, list) or not devices:
        raise ValueError("no authorized phones")
    result = []
    used = set()
    for device in devices:
        if not isinstance(device, dict):
            raise ValueError("invalid phone entry")
        login = device.get("login")
        if not isinstance(login, str) or not login.strip() or login != login.strip():
            raise ValueError("missing phone login")
        addresses = address_set(device.get("addresses"))
        if used.intersection(addresses):
            raise ValueError("phone address assigned more than once")
        used.update(addresses)
        result.append((login, addresses))
    return result


def matched_phones(status, policy):
    # A sleeping phone can still be valid. Require one unexpired network-map
    # entry for each match, and never combine addresses from different peers.
    users = status.get("User") or {}
    matches = {}
    for peer in (status.get("Peer") or {}).values():
        if peer.get("Expired") or peer.get("Tags"):
            continue
        login = users.get(str(peer.get("UserID")), {}).get("LoginName")
        try:
            key = login, address_set(peer.get("TailscaleIPs"))
        except ValueError:
            continue
        matches[key] = None if key in matches else peer
    return [matches.get(identity) for identity in identities(policy)]
