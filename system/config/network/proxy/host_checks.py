"""Read-only host observations. Each connection carries exactly one check."""

import importlib.util
import json
import os
from pathlib import Path
from queue import Queue
import socket
import struct
import subprocess
import sys
from threading import Thread
import time


def load_module(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def checks(settings):
    tun = load_module('tun', settings['tun'])
    listeners = load_module('listeners', settings['listeners'])
    routes = json.loads(Path(settings['tunSettings']).read_text())
    endpoints = json.loads(Path(settings['listenerSettings']).read_text())

    def inspect(operation):
        try:
            if operation == b'T':
                tun.check(routes)
            else:
                groups = {b'L': ['core'], b'D': ['core', 'real-dns']}[operation]
                listeners.check(endpoints, groups, deadline=time.monotonic() + 4)
        except listeners.ListenerMismatch as error:
            print(f'listener mismatch: {error.diagnosis}', file=sys.stderr)
            return 1
        except tun.TunMismatch:
            return 1
        except (OSError, ValueError, TypeError, KeyError, subprocess.SubprocessError):
            return 2
        return 0
    return inspect


def serve_one(stream, inspect):
    # The client uses a new connection and random challenge even when the
    # previous operation timed out. A late reply dies with its connection.
    credentials = struct.Struct('iII')
    try:
        stream.settimeout(0.25)
        _, uid, _ = credentials.unpack(stream.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, credentials.size))
        if uid != 0:
            return
        request = stream.recv(18)
        if len(request) != 17 or request[:1] not in (b'T', b'L', b'D'):
            return
        status = inspect(request[:1])
        stream.send(request + bytes([status]))
    except OSError:
        pass  # The client may already have cancelled or reached its deadline.


def serve(path, inspect):
    failures = Queue()
    with socket.socket(socket.AF_UNIX, socket.SOCK_SEQPACKET) as server:
        Path(path).unlink(missing_ok=True)
        server.bind(path)
        os.chmod(path, 0o600)
        server.listen(2)

        def worker():
            try:
                while True:
                    stream, _ = server.accept()
                    with stream:
                        serve_one(stream, inspect)
            except Exception as error:
                failures.put(error)

        for _ in range(2):
            Thread(target=worker, daemon=True).start()
        raise failures.get()


if __name__ == '__main__':
    serve(sys.argv[2], checks(json.loads(Path(sys.argv[1]).read_text())))
