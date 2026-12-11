"""Render the DHCP range for a dedicated IPv4 guest interface."""
from ipaddress import IPv4Address, IPv4Network
import json
import sys


def settings(config):
    network = IPv4Network(config["subnet"])
    gateway = IPv4Address(config["address"])
    if network.prefixlen > 30 or gateway not in network or gateway in (network.network_address, network.broadcast_address):
        raise ValueError("The hotspot gateway must be a usable IPv4 address in the guest subnet")

    # Use a single continuous pool and keep the gateway outside it.
    start, end = max(
        ((int(network.network_address) + 1, int(gateway) - 1),
         (int(gateway) + 1, int(network.broadcast_address) - 1)),
        key=lambda pair: pair[1] - pair[0],
    )
    end = min(end, start + 63)
    return [
        f'interface={config["interface"]}',
        f"dhcp-range={IPv4Address(start)},{IPv4Address(end)},{network.netmask},4h",
        f"dhcp-option=option:router,{gateway}",
        f"dhcp-option=option:dns-server,{gateway}",
        "dhcp-leasefile=/var/lib/hotspot-gateway/leases",
    ]


if __name__ == "__main__":
    print("\n".join(settings(json.loads(sys.argv[1]))))
