"""Resolve one declared suffix using the current interface-scoped DNS lease."""

from contextlib import ExitStack
import ipaddress
import json
from pathlib import Path
import socket
import socketserver
import struct
import sys
import threading
import time

import dns.exception
import dns.flags
import dns.message
import dns.name
import dns.opcode
import dns.query
import dns.rcode
import dns.rdataclass
import dns.rdatatype


def boottime():
    return time.clock_gettime(time.CLOCK_BOOTTIME)


def scope_for(settings, name):
    labels = name.canonicalize().labels
    for offset in range(len(labels)):
        suffix = dns.name.Name(labels[offset:]).to_text(omit_final_dot=True)
        if suffix in settings["scopes"]:
            return suffix
    return None


def grant(settings, suffix, root=Path("/run"), sysfs=Path("/sys/class/net"), clock=boottime):
    scope = settings["scopes"][suffix]
    dns_policy = root / "dns-policy"
    proxy_mode = root / "proxy-mode"
    try:
        if (dns_policy / "sleeping").exists() or (root / "netsec/failed").exists():
            return None
        state = json.loads((dns_policy / "state.json").read_text())
        policy = json.loads((proxy_mode / "state.json").read_text())
        lease = state["private_split"]
        context = lease["context"]
        boot = (proxy_mode / "boot-id").read_text().strip()
        epoch = proxy_mode / "authorization-epoch"
        authorization_epoch = epoch.read_text().strip() if epoch.exists() else "0"
        version = policy.get("policy_version", policy.get("version"))
        resolver = str(ipaddress.ip_address(scope["resolver"]))
        now = clock()
        if (state["status"] != "applied" or type(version) is not int or version < 1
                or state["policy_version"] != version or not boot or context["boot"] != boot
                or lease["authorization_epoch"] != authorization_epoch
                or context["uuid"] != scope["profileUuid"] or context["interface"] != settings["wireless"]
                or context["epoch"] != (dns_policy / "split-epoch").read_text().strip()
                or lease["scopes"].get(suffix) != resolver or not 0 < lease["until"] - now <= 120):
            return None
        if policy["mode"] == "proxy":
            if settings.get("proxy_only") or "routing_requested" in policy and (
                    policy.get("routing_applied") != "rules" or policy["routing_requested"] != "rules"
                    or policy.get("routing_phase") != "ready"):
                return None
            if policy.get("authorization_lease_seconds") is not None:
                auth = json.loads((proxy_mode / "authorization.json").read_text())
                if (auth["boot_id"] != boot or auth["policy_version"] != version
                        or auth["authorization_epoch"] != authorization_epoch or not auth["until"] > now):
                    return None
        elif policy["mode"] != "direct":
            return None
        interface = sysfs / context["interface"]
        if ((interface / "carrier").read_text().strip() != "1"
                or (interface / "ifindex").read_text().strip() != str(context["ifindex"])
                or (interface / "carrier_down_count").read_text().strip() != str(context["carrier_down_count"])):
            return None
        return (context, version, authorization_epoch, resolver), lease["until"]
    except (OSError, ValueError, TypeError, KeyError, AttributeError):
        return None


def exchange(query, binding, deadline, clock=boottime):
    interface = binding[0]["interface"].encode() + b"\0"
    address = binding[3]
    family = socket.AF_INET6 if ipaddress.ip_address(address).version == 6 else socket.AF_INET

    def remaining():
        seconds = deadline - clock()
        if seconds <= 0:
            raise TimeoutError("private DNS deadline")
        return seconds

    with socket.socket(family, socket.SOCK_DGRAM) as stream:
        stream.setsockopt(socket.SOL_SOCKET, socket.SO_BINDTODEVICE, interface)
        stream.setblocking(False)
        try:
            return dns.query.udp(query, address, timeout=remaining(), sock=stream, raise_on_truncation=True)
        except dns.message.Truncated:
            pass
    with socket.socket(family, socket.SOCK_STREAM) as stream:
        stream.setsockopt(socket.SOL_SOCKET, socket.SO_BINDTODEVICE, interface)
        stream.settimeout(remaining())
        stream.connect((address, 53))
        stream.setblocking(False)
        return dns.query.tcp(query, address, timeout=remaining(), sock=stream)


def scoped_alias(settings, result, question, suffix):
    """Find the first alias crossing into another declared scope."""
    if result.rcode() != dns.rcode.NOERROR or question.rdtype in (dns.rdatatype.CNAME, dns.rdatatype.ANY):
        return [], None
    records = {record.name: record for record in result.answer
               if record.rdtype == dns.rdatatype.CNAME and len(record) == 1}
    chain, name = [], question.name
    for _ in range(8):
        if name not in records:
            break
        record = records[name]
        chain.append(record)
        name = record[0].target
        target = scope_for(settings, name)
        if target and target != suffix:
            return chain, name
    return [], None


def answer(settings, request, authorize=grant, forward=exchange, clock=boottime,
           *, seen=frozenset(), deadline=None):
    reply = dns.message.make_response(request, recursion_available=True)
    if (request.opcode() != dns.opcode.QUERY or len(request.question) != 1
            or request.answer or request.authority or request.additional):
        reply.set_rcode(dns.rcode.FORMERR)
        return reply
    question = request.question[0]
    if len(seen) >= 8 or question.name in seen:
        reply.set_rcode(dns.rcode.SERVFAIL)
        return reply
    suffix = scope_for(settings, question.name)
    lease = None
    if suffix and question.rdclass == dns.rdataclass.IN and (
            question.rdtype not in (dns.rdatatype.AXFR, dns.rdatatype.IXFR)):
        lease = authorize(settings, suffix)
    if lease is None:
        reply.set_rcode(dns.rcode.REFUSED)
        return reply
    binding, until = lease
    deadline = min(until, clock() + 3 if deadline is None else deadline)
    if clock() >= deadline:
        reply.set_rcode(dns.rcode.SERVFAIL)
        return reply
    query = dns.message.make_query(question.name, question.rdtype, question.rdclass, payload=1232)
    try:
        result = forward(query, binding, deadline)
    except (OSError, dns.exception.DNSException):
        reply.set_rcode(dns.rcode.SERVFAIL)
        return reply
    chain, target = scoped_alias(settings, result, question, suffix)
    if target is not None:
        next_query = dns.message.make_query(target, question.rdtype, question.rdclass, payload=1232)
        followed = answer(settings, next_query, authorize, forward, clock,
                          seen=seen | {question.name}, deadline=deadline)
        if followed.rcode() != dns.rcode.NOERROR:
            reply.set_rcode(followed.rcode())
            return reply
        # Only the matching target's verified upstream can supply its answer.
        result.answer = chain
        result.authority = []
        result.additional = []
    current = authorize(settings, suffix)
    if current is None or current[0] != binding or clock() >= until:
        reply.set_rcode(dns.rcode.REFUSED)
        return reply
    reply.set_rcode(result.rcode())
    for output, records in zip(reply.sections[1:], result.sections[1:]):
        for record in records:
            # Return the alias itself, but never accept a terminal answer for
            # another declared scope from this scope's upstream. A resolver
            # following that alias must obtain its own lease.
            if scope_for(settings, record.name) in (None, suffix):
                record.ttl = 0
                output.append(record)
    if target is not None:
        for output, records in zip(reply.sections[1:], followed.sections[1:]):
            output.extend(records)
    return reply


def serve(settings):
    slots = threading.BoundedSemaphore(32)

    def respond(packet, limit):
        request = dns.message.from_wire(packet)
        if request.flags & dns.flags.QR:
            return b""
        return answer(settings, request).to_wire(
            max_size=limit or max(512, min(request.payload, 1232)), prefer_truncation=True)

    class Bounded(socketserver.ThreadingMixIn):
        daemon_threads = True

        def process_request(self, request, address):
            if slots.acquire(blocking=False):
                super().process_request(request, address)
            else:
                self.shutdown_request(request)

        def process_request_thread(self, request, address):
            try:
                super().process_request_thread(request, address)
            finally:
                slots.release()

    class Tcp(Bounded, socketserver.TCPServer):
        allow_reuse_address = True

    class Udp(Bounded, socketserver.UDPServer):
        max_packet_size = 4096

    class Unix(Bounded, socketserver.UnixStreamServer):
        pass

    class Stream(socketserver.BaseRequestHandler):
        def handle(self):
            stream = self.request
            deadline = time.monotonic() + 3

            def receive(size):
                data = bytearray()
                while len(data) < size:
                    stream.settimeout(max(.001, deadline - time.monotonic()))
                    part = stream.recv(size - len(data))
                    if not part or time.monotonic() >= deadline:
                        raise OSError("DNS stream ended")
                    data.extend(part)
                return bytes(data)

            try:
                if stream.family == socket.AF_UNIX:
                    _, uid, _ = struct.unpack("3i", stream.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, 12))
                    if uid not in (0, settings["core_uid"]):
                        return
                size, = struct.unpack("!H", receive(2))
                if 12 <= size <= 4096:
                    reply = respond(receive(size), 65535)
                    if reply:
                        stream.sendall(struct.pack("!H", len(reply)) + reply)
            except (OSError, dns.exception.DNSException):
                pass

    class Datagram(socketserver.BaseRequestHandler):
        def handle(self):
            packet, stream = self.request
            try:
                reply = respond(packet, 0)
                if reply:
                    stream.sendto(reply, self.client_address)
            except (OSError, dns.exception.DNSException):
                pass

    address = ("127.0.0.1", settings["port"])
    path = Path("/run/dns-private-split/resolver.sock")
    path.unlink(missing_ok=True)
    with ExitStack() as stack:
        servers = (stack.enter_context(Tcp(address, Stream)), stack.enter_context(Udp(address, Datagram)),
                   stack.enter_context(Unix(str(path), Stream)))
        path.chmod(0o660)
        for server in servers:
            threading.Thread(target=server.serve_forever, daemon=True).start()
        threading.Event().wait()


if __name__ == "__main__":
    serve(json.loads(Path(sys.argv[1]).read_text()))
