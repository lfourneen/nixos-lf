"""Narrow VM relays. No command interpreter or guest-selected host endpoint."""
import json
import selectors
import socket
import struct
import threading


def guest_files(message, now):
    """Rebase CLOCK_BOOTTIME leases without extending a revoked host grant."""
    files = message['files']
    offset = message['now'] - now
    for name in ('proxy-mode/authorization.json', 'netsec-tailnet/domain'):
        if name not in files:
            continue
        record = json.loads(files[name])
        # Refresh over the dedicated link. A stalled host must not leave
        # either desktop or private DNS authority valid in the guest.
        record['until'] = min(now + 1, record['until'] - offset)
        if 'monotonic_seconds' in record:
            record['monotonic_seconds'] -= offset
        files[name] = json.dumps(record)
    return files


def credentials(stream):
    return struct.unpack('3i', stream.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, 12))[1]


def serve(server, handler, limit=128):
    slots = threading.BoundedSemaphore(limit)

    def worker(client):
        try:
            with client:
                client.settimeout(3)
                handler(client)
        except (OSError, ValueError, KeyError, TypeError, RecursionError):
            pass
        finally:
            slots.release()

    while True:
        client, _ = server.accept()
        if slots.acquire(False):
            threading.Thread(target=worker, args=(client,), daemon=True).start()
        else:
            client.close()


def listen(address, port, handler, limit=128):
    server = socket.socket()
    server.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    server.bind((address, port))
    server.listen(64)
    threading.Thread(target=serve, args=(server, handler, limit), daemon=True).start()


def transfer(client, remote):
    with selectors.DefaultSelector() as poll:
        for source, target in ((client, remote), (remote, client)):
            source.settimeout(5)
            poll.register(source, selectors.EVENT_READ, target)
        while poll.get_map():
            events = poll.select(90)
            if not events:
                return
            for key, _ in events:
                data = key.fileobj.recv(65536)
                if data:
                    key.data.sendall(data)
                else:
                    poll.unregister(key.fileobj)
                    key.data.shutdown(socket.SHUT_WR)


def exact(sock, size):
    data = bytearray()
    while len(data) < size:
        part = sock.recv(size - len(data))
        if not part:
            raise ValueError('truncated message')
        data.extend(part)
    return bytes(data)


def packets(stream, local):
    """Preserve record boundaries on the existing SOCK_SEQPACKET loopback broker."""
    with selectors.DefaultSelector() as poll:
        poll.register(stream, selectors.EVENT_READ)
        poll.register(local, selectors.EVENT_READ)
        stream.settimeout(3)
        while events := poll.select(60):
            for key, _ in events:
                if key.fileobj == stream:
                    length, = struct.unpack('!H', exact(stream, 2))
                    if not 1 <= length <= 65506:
                        return
                    local.sendall(exact(stream, length))
                else:
                    message = local.recv(65536)
                    if not message or len(message) > 65506:
                        return
                    stream.sendall(struct.pack('!H', len(message)) + message)
