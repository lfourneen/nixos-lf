"""Keep a single SOCKS UDP association across three destination policies."""
import json
from pathlib import Path
import select
import socket
import struct
import subprocess
import sys
import tempfile
import time


def check(core, fallback, address):
    with tempfile.TemporaryDirectory() as folder:
        local = '127.0.0.1'
        v6 = ':' in address
        family = socket.AF_INET6 if v6 else socket.AF_INET
        target_header = (b'\x04' if v6 else b'\x01') + socket.inet_pton(family, address)
        targets = []
        for _ in range(3):
            sock = socket.socket(family, socket.SOCK_DGRAM)
            sock.bind((address, 0))
            targets.append(sock)
        with socket.socket() as reservation:
            reservation.bind((local, 0))
            port = reservation.getsockname()[1]
        destinations = [s.getsockname()[1] for s in targets]
        rules = ['IN-NAME,lf-identity,lf-identity-remote', 'IN-NAME,lf-strict,lf-remote',
                 f'DST-PORT,{destinations[0]},DIRECT', f'DST-PORT,{destinations[1]},REJECT',
                 f'DST-PORT,{destinations[2]},lf-remote']
        if fallback:
            rules.append('MATCH,DIRECT')
        cfg = {'mode': 'rule', 'socks-port': port, 'log-level': 'silent', 'ipv6': True,
               'lf-private-targets': {'chain': True, 'prefixes': ['127.0.0.0/8'],
                                      'local-target-cidrs': ['127.0.0.1/32'], 'identity-dnssec': '127.0.0.1:1064'},
               'rules': rules, 'proxies': [{'name': 'lf-exit', 'type': 'ss', 'server': '1.1.1.1',
                                             'port': 18080, 'cipher': 'aes-128-gcm', 'password': 'fixture', 'udp': False}],
               'proxy-groups': [dict(name=name, type='select', proxies=['lf-exit'])
                                for name in ('lf-remote', 'lf-identity-remote')]}
        config = Path(folder, 'config.json')
        config.write_text(json.dumps(cfg))
        with subprocess.Popen([core, '-d', folder, '-f', config], env={'HOME': folder, 'SKIP_SYSTEM_IPV6_CHECK': '1'}) as process:
            try:
                for _ in range(40):
                    try:
                        control = socket.create_connection((local, port), 1)
                        break
                    except OSError:
                        time.sleep(.05)
                else:
                    raise AssertionError('SOCKS listener unavailable')
                with control, socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sender:
                    control.sendall(b'\x05\x01\x00')
                    assert control.recv(2) == b'\x05\x00'
                    control.sendall(b'\x05\x03\x00\x01' + bytes(6))
                    reply = control.recv(32)
                    assert reply[:2] == b'\x05\x00'
                    relay = (local, struct.unpack('!H', reply[-2:])[0])
                    def datagram(index, value):
                        return b'\0\0\0' + target_header + struct.pack('!H', destinations[index]) + value
                    # SOCKS TCP can accept before its UDP listener starts. Wait
                    # for an independent positive control on the same socket.
                    for _ in range(20):
                        sender.sendto(datagram(0, b'ready'), relay)
                        if select.select(targets, [], [], .15)[0]:
                            assert targets[0].recv(40) == b'ready'
                            break
                    else:
                        raise AssertionError('UDP listener not ready')
                    for index in (0, 1, 2, 0):
                        payload = datagram(index, b'fixture')
                        sender.sendto(payload, relay)
                        readable = select.select(targets, [], [], 1 if index == 0 else .35)[0]
                        if index == 0:
                            assert readable == [targets[0]] and targets[0].recv(40) == b'fixture', 'DIRECT failed'
                        else:
                            assert not readable, 'UDP escaped through DIRECT'
            finally:
                process.terminate()
                process.wait(timeout=5)
                for target in targets:
                    target.close()


if __name__ == '__main__':
    for fallback in (True, False):
        # The managed guard always refuses ::/96. Use the VM's local IPv6
        # test address for the positive control, never relax that guard.
        check(sys.argv[1], fallback, sys.argv[2] if len(sys.argv) > 2 else '127.0.0.1')
