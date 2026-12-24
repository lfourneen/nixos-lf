"""Authenticate passive TCP/UDP listeners; never connect to a redirect port."""

import argparse
from functools import lru_cache
import importlib.util
import ipaddress
import json
import os
import re
import subprocess
import sys
import time


OBSERVATION_ERRORS = (OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError)


class ListenerMismatch(ValueError):
    """An observed socket failed the expected endpoint or owner check."""

    # Only this local classification is suitable for the host journal.
    def __init__(self, message='', diagnosis='core observation'):
        super().__init__(message)
        self.diagnosis = diagnosis


def snapshot(ss, protocols, run=subprocess.run, *, family=None, ports=None, deadline=None):
    # ss -lu includes unconnected ephemeral UDP sockets. Filter at the kernel
    # before the bounded VM snapshot, keeping every owner and bind address on
    # the supervised ports. The independent posture audit requests all ports.
    filters = []
    if ports is not None:
        if not ports or any(type(port) is not int or not 0 < port <= 65535 for port in ports):
            raise ValueError('invalid listener ports')
        filters = ['( ' + ' or '.join(f'sport = :{port}' for port in sorted(ports)) + ' )']
    sockets = []
    for protocol in sorted(protocols):
        timeout = 2 if deadline is None else deadline - time.monotonic()
        if timeout <= 0:
            raise TimeoutError('listener observation deadline exhausted')
        result = run([ss, *([f'-{family}'] if family else []),
                      '-H', '-lne' + ('t' if protocol == 'tcp' else 'u'), *filters],
                     text=True, capture_output=True, timeout=timeout, check=True)
        for line in result.stdout.splitlines():
            fields = line.split()
            if len(fields) < 5:
                raise ValueError('malformed socket observation')
            address, separator, port = fields[3].rpartition(':')
            if not separator or not port.isdigit():
                raise ValueError('malformed listener endpoint')
            address = address.strip('[]')
            try:
                address = str(ipaddress.ip_address(address))
            except ValueError:
                pass  # Keep wildcards visible: they cannot pass as loopback.
            uid = re.search(r'\buid:(\d+)\b', line)
            cgroup = re.search(r'\bcgroup:(\S+)', line)
            inode = re.search(r'\bino:(\d+)\b', line)
            sockets.append({'protocol': protocol, 'address': address, 'port': int(port),
                            # ss -e omits uid:0. Missing extended observations
                            # still fail verification; plain ss output cannot pass.
                            'uid': int(uid[1]) if uid else 0,
                            'cgroup': cgroup[1] if cgroup else None,
                            'extended': inode is not None})
            if family == 6:
                v6only = re.search(r'\bv6only:([01])\b', line)
                sockets[-1]['ipv6_only'] = v6only[1] == '1' if v6only else None
    return sockets


def verify(expected, sockets):
    incomplete = None
    for item in expected:
        found = [s for s in sockets if s['protocol'] == item['protocol']
                 and s['port'] == item['port'] and s['address'] == item['address']
                 and s.get('namespace', False) == item.get('namespace', False)]
        allowed = {e['address'] for e in expected
                   if (e['protocol'], e['port']) == (item['protocol'], item['port'])}
        extra = any(s.get('namespace', False) == item.get('namespace', False)
                    and s['protocol'] == item['protocol'] and s['port'] == item['port']
                    and s['address'] not in allowed for s in sockets)
        endpoint = f"{item['protocol']} {item['address']}:{item['port']}"
        scope = 'core' if item.get('namespace') else 'host'
        if extra or len(found) != 1:
            cause = 'unexpected-address' if extra else 'duplicate' if found else 'missing'
            raise ListenerMismatch(f"{endpoint}: missing or duplicate listener", f'{scope} {cause}')
        sock = found[0]
        if not sock['extended']:
            incomplete = f"{endpoint}: incomplete listener identity observation"
            continue
        uid_ok = sock['uid'] in item['uids']
        if not uid_ok or (sock['cgroup'] is not None and sock['cgroup'] != item['cgroup']):
            cause = 'cgroup' if uid_ok else 'uid'
            raise ListenerMismatch(f"{endpoint}: listener identity mismatch", f'{scope} {cause}')
        if sock['cgroup'] is None:
            incomplete = f"{endpoint}: missing listener cgroup observation"
    if incomplete is not None:
        raise ValueError(incomplete)


@lru_cache(maxsize=1)
def observer_module(path):
    spec = importlib.util.spec_from_file_location('core_network', path)
    observer = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(observer)
    return observer


def namespace_snapshot(settings, deadline=None):
    observer = observer_module(settings['observer_module'])
    endpoint = 'supervisor_observer' if os.geteuid() in settings['supervisor_uids'] else 'observer'
    limits = {} if deadline is None else {'deadline': min(deadline, time.monotonic() + observer.OBSERVATION_TIMEOUT)}
    try:
        sockets = observer.request(settings[endpoint], 'listeners', **limits)['sockets']
    except observer.ObservationMismatch as error:
        diagnosis = {'too many listener observations': 'core count-limit',
                     'invalid listener observation': 'core malformed',
                     'guest kernel check failed': 'core kernel-check'}.get(str(error), 'core observation')
        raise ListenerMismatch(str(error), diagnosis) from error
    if not isinstance(sockets, list) or not all(isinstance(item, dict) for item in sockets):
        raise ValueError('invalid namespace listener observation')
    return sockets


def check(settings, groups, *, deadline=None):
    expected = [item for group in groups for item in settings['groups'][group]]
    host = [item for item in expected if not item.get('namespace')]
    core = [item for item in expected if item.get('namespace')]
    host_error = None
    if host:
        try:
            verify(host, snapshot(settings['ss'], {entry['protocol'] for entry in host},
                                  ports={entry['port'] for entry in host}, deadline=deadline))
        except ListenerMismatch:
            raise
        except OBSERVATION_ERRORS as error:
            host_error = error
    if core:
        verify(core, namespace_snapshot(settings, deadline))
    if host_error is not None:
        raise host_error


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('settings')
    parser.add_argument('groups', nargs='+')
    args = parser.parse_args()
    try:
        with open(args.settings) as stream:
            settings = json.load(stream)
        check(settings, args.groups)
    except ListenerMismatch as error:
        print('listeners: ' + str(error), file=sys.stderr)
        return 1
    except OBSERVATION_ERRORS as error:
        print('listeners: ' + str(error), file=sys.stderr)
        return 2
    return 0


if __name__ == '__main__':
    sys.exit(main())
