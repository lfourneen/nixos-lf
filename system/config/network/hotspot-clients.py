"""Apply access restrictions and disconnect stations on the dedicated guest AP."""
import argparse
import fcntl
import json
import os
from pathlib import Path
import pwd
import re
import socket
import struct
import subprocess
import tempfile

TABLE = "lf_hotspot_clients"
STATE = Path("/var/lib/hotspot-client-control")
MAX_REQUEST = 16384
DEFAULT = {
    "allow_only": False, "allowed": [], "denied": [],
    "max_clients": 0, "upload_mbps": 0, "download_mbps": 0,
}


class ControlError(Exception):
    pass


def mac_address(value):
    if (not isinstance(value, str) or not re.fullmatch(r"(?:[0-9a-fA-F]{2}:){5}[0-9a-fA-F]{2}", value)
            or int(value[:2], 16) & 1 or value == "00:00:00:00:00:00"):
        raise ControlError("invalid_client_policy")
    return value.lower()


def validate_policy(data):
    if not isinstance(data, dict) or set(data) != set(DEFAULT) or type(data["allow_only"]) is not bool:
        raise ControlError("invalid_client_policy")
    policy = dict(data)
    for key in ("allowed", "denied"):
        if not isinstance(data[key], list) or len(data[key]) > 128:
            raise ControlError("invalid_client_policy")
        policy[key] = sorted({mac_address(mac) for mac in data[key]})
    for key, ceiling in (("max_clients", 64), ("upload_mbps", 10000), ("download_mbps", 10000)):
        value = data[key]
        if type(value) not in (int, float) or not 0 <= value <= ceiling or value != int(value):
            raise ControlError("invalid_client_policy")
        policy[key] = int(value)
    return policy


def render_rules(interface, policy):
    if not re.fullmatch(r"[a-zA-Z0-9_][a-zA-Z0-9_.-]{0,14}", interface):
        raise ControlError("client_control_unavailable")
    policy = validate_policy(policy)
    reset = f"destroy table netdev {TABLE}\n"
    if policy == DEFAULT:
        return reset

    sets, ingress, egress = [], [], []
    unicast = "ether daddr & 01:00:00:00:00:00 == 00:00:00:00:00:00"
    if policy["denied"]:
        sets.append("set denied { type ether_addr; elements = { " + ", ".join(policy["denied"]) + " }; }")
        ingress.append("ether saddr @denied drop")
        egress.append("ether daddr @denied drop")
    if policy["allow_only"]:
        members = " elements = { " + ", ".join(policy["allowed"]) + " };" if policy["allowed"] else ""
        sets.append("set allowed { type ether_addr;" + members + " }")
        ingress.append("ether saddr != @allowed drop")
        egress.append(f"{unicast} ether daddr != @allowed drop")

    if policy["max_clients"]:
        maximum = policy["max_clients"]
        sets.append(f"set admitted {{ type ether_addr; flags dynamic,timeout; size {maximum}; timeout 90s; }}")
        # A full set leaves new sources absent. Check membership after the
        # update so the configured number is an actual forwarding limit.
        ingress.extend(("update @admitted { ether saddr }", "ether saddr != @admitted drop"))
        egress.append(f"{unicast} ether daddr != @admitted drop")
        egress.append(f"{unicast} ether daddr @admitted update @admitted {{ ether daddr }}")

    for chain, key in ((ingress, "upload_mbps"), (egress, "download_mbps")):
        if policy[key]:
            rate = policy[key] * 125000
            chain.append(f"ether type {{ ip, ip6 }} limit rate over {rate} bytes/second burst {rate // 10} bytes counter drop")

    def hook(name, rules):
        body = "\n  ".join(rules)
        return (f'chain {name}_restrict {{\n'
                f'  type filter hook {name} device "{interface}" priority 0; policy accept;\n'
                f'  {body}\n }}\n')

    return reset + f"table netdev {TABLE} {{\n " + "\n ".join(sets) + "\n " + \
        hook("ingress", ingress) + " " + hook("egress", egress) + "}\n"


def check_interface(args):
    # The AP interface unit records the identity of the link it created.
    path = Path("/sys/class/net") / args.interface / "ifindex"
    if not path.is_file() or path.read_text() != Path(args.ifindex_file).read_text():
        raise ControlError("client_control_unavailable")


def apply_rules(args, policy):
    check_interface(args)
    subprocess.run([args.nft, "-f", "-"], input=render_rules(args.interface, policy),
                   text=True, capture_output=True, check=True, timeout=2)


def read_policy():
    try:
        return validate_policy(json.loads((STATE / "policy.json").read_text()))
    except FileNotFoundError:
        return dict(DEFAULT)


def save_policy(args, policy, previous):
    with tempfile.NamedTemporaryFile(mode="w", dir=STATE, prefix="pending-", delete=False) as stream:
        temporary = Path(stream.name)
        json.dump(policy, stream)
    try:
        apply_rules(args, policy)
        try:
            temporary.replace(STATE / "policy.json")
        except OSError:
            apply_rules(args, previous)
            raise
    finally:
        temporary.unlink(missing_ok=True)


def disconnect(args, mac):
    mac = mac_address(mac)
    check_interface(args)
    info = subprocess.run([args.iw, "dev", args.interface, "info"], capture_output=True, text=True, timeout=2)
    if info.returncode or not re.search(r"(?m)^\s*type\s+AP\s*$", info.stdout):
        raise ControlError("station_unavailable")
    command = [args.iw, "dev", args.interface, "station"]
    result = subprocess.run([*command, "get", mac], capture_output=True, timeout=2)
    if result.returncode:
        raise ControlError("station_unavailable")
    result = subprocess.run([*command, "del", mac, "subtype", "12", "reason-code", "3"],
                            capture_output=True, timeout=2)
    if result.returncode:
        raise ControlError("disconnect_failed")


def handle(args, request):
    if not isinstance(request, dict):
        raise ControlError("invalid_client_policy")
    with (STATE / "lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        policy = read_policy()
        action = request.get("action")
        if action == "status":
            return {"policy": policy}
        if action == "client_policy":
            edited = validate_policy(request.get("policy"))
            save_policy(args, edited, policy)
            return {"notice": "client_policy_saved", "policy": edited}
        if action == "disconnect":
            disconnect(args, request.get("mac"))
            return {"notice": "station_disconnected"}
    raise ControlError("invalid_client_policy")


def serve(args):
    if os.environ.get("LISTEN_PID") != str(os.getpid()) or os.environ.get("LISTEN_FDS") != "1":
        raise ControlError("client_control_unavailable")
    with socket.socket(fileno=3) as listener:
        channel, _ = listener.accept()
        with channel:
            channel.settimeout(2)
            uid = struct.unpack("3i", channel.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, 12))[1]
            if uid not in (0, pwd.getpwnam(args.operator).pw_uid):
                return
            try:
                with channel.makefile("rb") as stream:
                    data = stream.read(MAX_REQUEST + 1)
                if len(data) > MAX_REQUEST:
                    raise ControlError("invalid_client_policy")
                answer = handle(args, json.loads(data))
            except ControlError as error:
                answer = {"error": str(error)}
            except (OSError, ValueError, subprocess.SubprocessError):
                answer = {"error": "client_control_unavailable"}
            channel.sendall(json.dumps(answer).encode())


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--interface", required=True)
    parser.add_argument("--ifindex-file", required=True)
    parser.add_argument("--nft", required=True)
    parser.add_argument("--iw", required=True)
    parser.add_argument("--operator", required=True)
    parser.add_argument("--restore", action="store_true")
    args = parser.parse_args()
    if args.restore:
        with (STATE / "lock").open("a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            apply_rules(args, read_policy())
    else:
        serve(args)


if __name__ == "__main__":
    main()
