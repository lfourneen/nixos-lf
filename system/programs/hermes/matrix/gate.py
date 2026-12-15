"""Read the coordinator's root-owned state. Never request a proxy mode change."""
import json
import math
import os
from pathlib import Path
import stat
import subprocess
import sys
import time

BASE = Path("/run/proxy-mode")
PHONE = Path("/var/lib/matrix-gate/phone.json")
REMOTE = "matrix-serve.service"
STACK = ("conduit.service", "matrix-ingress.socket", "matrix-ingress.service",
         "hermes-agent.service")


def unique(pairs):
    data = dict(pairs)
    if len(data) != len(pairs):
        raise ValueError("ambiguous state")
    return data


def read_state(path, uid):
    fd = os.open(path, os.O_RDONLY | os.O_CLOEXEC | os.O_NOFOLLOW | os.O_NONBLOCK)
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode) or st.st_uid != uid or st.st_mode & 0o022 or not 0 < st.st_size <= 16384:
            return None
        raw = os.read(fd, st.st_size + 1)
        if len(raw) != st.st_size:
            return None
        return json.loads(raw.decode("utf-8"), object_pairs_hook=unique)
    finally:
        os.close(fd)


def allowed(root=BASE, uid=0):
    try:
        state = read_state(root / "state.json", uid)
        if not isinstance(state, dict) or state.get("mode") != "proxy":
            return False
        # A stale B file alone must not keep a remote control path open.
        lease = read_state(root / "authorization.json", uid)
        boot = Path("/proc/sys/kernel/random/boot_id").read_text().strip()
        return (isinstance(lease, dict) and lease["boot_id"] == boot
                and all(type(state[k]) is int and type(lease[k]) is int and state[k] == lease[k]
                        for k in ("policy_version", "routing_epoch"))
                and type(lease["until"]) in (int, float) and math.isfinite(lease["until"])
                and lease["until"] > time.clock_gettime(time.CLOCK_BOOTTIME))
    except (OSError, KeyError, ValueError, TypeError, OverflowError, RecursionError):
        return False


def phone_epoch(path=PHONE, uid=0):
    # Zero closes access. A new generation invalidates old long polls even
    # when off and on both happen between two ingress checks.
    try:
        epoch = read_state(path, uid)
        return epoch if type(epoch) is int and epoch > 0 else 0
    except (OSError, ValueError, RecursionError):
        return 0


def reconcile(control, authorize=allowed, phone=phone_epoch):
    # Queue the dependency graph in one transaction. Never block a newer stop
    # on the homeserver becoming ready. The local dashboard is independent.
    if not authorize():
        control("stop", *STACK, REMOTE)
        return
    if phone():
        control("start", *STACK, REMOTE)
    else:
        control("stop", REMOTE)
        control("start", *STACK)
    if not authorize():
        control("stop", *STACK, REMOTE)


if __name__ == "__main__":
    if sys.argv[1:] == ["check"]:
        sys.exit(0 if allowed() else 1)
    if sys.argv[1:] == ["check-phone"]:
        sys.exit(0 if allowed() and phone_epoch() else 1)
    if len(sys.argv) != 3 or sys.argv[1] != "apply":
        sys.exit(2)
    def ready():
        return (allowed() and Path("/var/lib/matrix-conduit/.initialized").is_file()
                and Path("/var/lib/hermes/.hermes/platforms/matrix/.initialized").is_file())

    reconcile(lambda *args: subprocess.run(
        [sys.argv[2], "--no-ask-password", "--no-block", *args], check=True), ready)
