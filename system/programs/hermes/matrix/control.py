"""Local operator controls. Never print login names, addresses or daemon errors."""
import fcntl
import json
import os
from pathlib import Path
import subprocess
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.realpath(__file__)))
from gate import PHONE, REMOTE, allowed, phone_epoch
from serve import SOCKET


def snapshot(binary, *args):
    try:
        raw = subprocess.check_output([binary, *args, "status", "--json"],
                                      stderr=subprocess.DEVNULL, timeout=5)
        data = json.loads(raw)
        if isinstance(data, dict):
            return data
    except (OSError, ValueError, subprocess.SubprocessError):
        pass
    return None


def coordinated(status):
    return bool(status and status.get("BackendState") == "Running"
                and (status.get("Self") or {}).get("Online") is True)


def matched_phone(status, policy):
    peers = (status.get("Peer") or {}).values()
    users = status.get("User") or {}
    matches = [peer for peer in peers
               if not peer.get("Expired")
               and users.get(str(peer.get("UserID")), {}).get("LoginName") == policy["login"]
               and set(peer.get("TailscaleIPs") or []) == set(policy["addresses"])]
    return matches[0] if len(matches) == 1 else None


def routes(config, host):
    configs = [config, *(config.get("Foreground") or {}).values()]
    https = any((item.get("TCP") or {}).get("443", {}).get("HTTPS") is True
                and (item.get("Web") or {}).get(host + ":443", {}).get("Handlers", {})
                .get("/", {}).get("Proxy") == "unix:" + SOCKET for item in configs)
    funnel = any(any((item.get("AllowFunnel") or {}).values()) for item in configs)
    return https, funnel


def report(systemctl, tailscale, policy):
    print("Proxy B lease", "valid" if allowed() else "unavailable")
    print("Phone access", "enabled" if phone_epoch() else "closed")
    for unit in ("hermes-agent.service", "matrix-ingress.service", REMOTE):
        active = subprocess.run([systemctl, "is-active", "--quiet", unit], timeout=5)
        print(unit, "active" if active.returncode == 0 else "unavailable")
    status = snapshot(tailscale)
    print("Coordination", "online" if coordinated(status) else "unconfirmed (cached rules may apply)")
    if status is not None:
        print("Tailscale warnings", len(status.get("Health") or []))
    if policy is None:
        return
    phone = matched_phone(status or {}, policy)
    if phone:
        print("Matched phone", "online" if phone.get("Online") else "offline",
              "active" if phone.get("Active") else "idle")
    else:
        print("Phone identity and addresses unconfirmed")
    config = snapshot(tailscale, "serve")
    if config is None:
        print("HTTPS and Funnel unknown")
    else:
        https, funnel = routes(config, policy["host"])
        print("Matrix HTTPS", "configured" if https else "absent")
        print("Funnel", "enabled" if funnel else "off")


def change(systemctl, tailscale, policy_path, enable):
    # Serialize operator changes. A close must work without the tailnet,
    # proxy lease, SOPS credentials or a responsive tailscaled.
    lock = os.open(PHONE.with_suffix(".lock"), os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
    try:
        fcntl.flock(lock, fcntl.LOCK_EX)
        if enable:
            status = snapshot(tailscale)
            if not coordinated(status) or not matched_phone(status, json.loads(policy_path.read_bytes())):
                sys.exit("Check coordination and the configured phone with matrix-doctor.")
            if not allowed():
                sys.exit("A valid mode B lease is required.")
        if not enable or not phone_epoch():
            pending = PHONE.with_suffix(".new")
            fd = os.open(pending, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | os.O_NOFOLLOW, 0o644)
            with os.fdopen(fd, "w") as stream:
                os.fchmod(fd, 0o644)
                stream.write(str(time.time_ns() if enable else 0) + "\n")
                stream.flush()
                os.fsync(fd)
            pending.replace(PHONE)
            directory = os.open(PHONE.parent, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
            try:
                os.fsync(directory)
            finally:
                os.close(directory)
        args = ["start", "matrix-mode-gate.service"] if enable else ["stop", REMOTE]
        subprocess.run([systemctl, "--no-ask-password", *args], check=True, timeout=15)
        print("Phone access enabled. Check matrix-doctor for readiness." if enable else "Phone access closed.")
    finally:
        os.close(lock)


def main():
    if len(sys.argv) != 5 or sys.argv[4] not in ("status", "doctor", "on", "off"):
        sys.exit("Usage: hermes-matrix status|doctor|off|on")
    systemctl, tailscale, path, action = sys.argv[1:]
    if action != "status" and os.geteuid() != 0:
        sys.exit("Run this command as root.")
    if action in ("on", "off"):
        change(systemctl, tailscale, Path(path), action == "on")
    else:
        report(systemctl, tailscale, json.loads(Path(path).read_bytes()) if action == "doctor" else None)


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError):
        sys.exit("Matrix control failed. Check hermes-matrix status.")
