"""Shared, bounded kernel observations for the supervisor and verifier."""

import json
import importlib.util
from concurrent.futures import ThreadPoolExecutor
from functools import lru_cache
import os
import shlex
import subprocess
import sys
import time


IPV6_PROBES = ("2606:4700:4700::1111", "2001:4860:4860::8888", "2400:3200::1")
OBSERVATION_ERRORS = (OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError)


class TunMismatch(ValueError):
    """The kernel reported an absent or incorrect TUN path."""


def check(settings, run=subprocess.run, *, deadline=None):
    deadline = time.monotonic() + 2 if deadline is None else deadline
    if settings.get('observer'):
        # Both kernel views are required, but neither depends on the other.
        # Serial netns + host observations left the final host route queries
        # almost no time within the shared two-second budget.
        with ThreadPoolExecutor(max_workers=1) as worker:
            remote = worker.submit(namespace_check, settings, deadline)
            local_error = None
            try:
                local_check(settings, run, deadline)
            except TunMismatch:
                raise
            except OBSERVATION_ERRORS as error:
                local_error = error
            remote.result(timeout=max(0, deadline - time.monotonic()))
            if local_error is not None:
                raise local_error
    else:
        local_check(settings, run, deadline)


@lru_cache(maxsize=1)
def observer_module(path):
    spec = importlib.util.spec_from_file_location('core_network', path)
    observer = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(observer)
    return observer


def namespace_check(settings, deadline):
    observer = observer_module(settings['observer_module'])
    try:
        observer.request(settings['observer'], 'tun', deadline=deadline)
    except observer.ObservationMismatch as error:
        raise TunMismatch(str(error)) from error


def local_check(settings, run, deadline):
    device, table = settings["device"], str(settings["table"])

    def observe(family, commands):
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise ValueError("TUN observation deadline exhausted")
        # ip emits one JSON array per batch command. Keep every result and
        # reject incomplete output; batching only removes process startup cost.
        try:
            output = run([settings["ip"], "-j", f"-{family}", "-batch", "-"],
                         input="\n".join(shlex.join(command) for command in commands) + "\n",
                         capture_output=True, text=True, timeout=remaining, check=True,
                         env=dict(os.environ, LC_ALL="C")).stdout
        except subprocess.CalledProcessError as error:
            # ip exits early for missing devices and failed routing lookups.
            # Other errors, including failed dumps, only mean no usable evidence.
            detail = (error.stderr or "").splitlines()
            if f'Device "{device}" does not exist.' in detail:
                raise TunMismatch("TUN device is absent") from error
            if any("FIB table does not exist" in line for line in detail):
                raise TunMismatch(f"IPv{family} TUN table is absent") from error
            if "RTNETLINK answers: Network is unreachable" in detail:
                raise TunMismatch(f"IPv{family} route is unreachable") from error
            raise
        decoder, values = json.JSONDecoder(), []
        while output.strip():
            value, end = decoder.raw_decode(output.lstrip())
            if not isinstance(value, list) or not all(isinstance(item, dict) for item in value):
                raise ValueError("invalid kernel TUN observation")
            values.append(value)
            output = output.lstrip()[end:]
        if len(values) != len(commands):
            raise ValueError("incomplete kernel TUN observation")
        return values

    for family in (4, 6) if settings["ipv6"] else (4,):
        commands = [["link", "show", "dev", device]] if family == 4 else []
        commands += [["rule", "show"], ["route", "show", "table", table]]
        probes = [(destination, str(uid)) for destination in IPV6_PROBES for uid in settings["uids"]]
        if family == 6:
            # Query actual unmarked root/desktop selection, not just table
            # existence. These lookups send no packets and perform no DNS.
            commands += [["route", "get", destination, "uid", uid, "mark", "0"]
                         for destination, uid in probes]
        values = observe(family, commands)
        if family == 4:
            links = values.pop(0)
            if len(links) != 1 or links[0]["ifname"] != device:
                raise TunMismatch("TUN device is absent or down")
            flags = links[0]["flags"]
            if not isinstance(flags, list):
                raise ValueError("invalid kernel link flags")
            if "UP" not in flags:
                raise TunMismatch("TUN device is absent or down")
        rules, routes, *selections = values
        if not any(str(rule.get("table")) == table for rule in rules):
            raise TunMismatch(f"IPv{family} TUN policy rule missing")
        if not any(route.get("dev") == device for route in routes):
            raise TunMismatch(f"IPv{family} TUN route missing")
        for (destination, uid), selection in zip(probes, selections):
            if len(selection) != 1 or selection[0].get("dev") != device:
                raise TunMismatch(f"IPv6 {destination} uid {uid} is not captured by {device}")


def main():
    try:
        with open(sys.argv[1]) as stream:
            check(json.load(stream))
    except TunMismatch as error:
        print("tun: " + str(error), file=sys.stderr)
        return 1
    except OBSERVATION_ERRORS as error:
        print("tun: " + str(error), file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
