"""Hold a request open until the guest operator closes phone access."""
from pathlib import Path
import socket
import sys

suffix = sys.argv[1] if len(sys.argv) > 1 else ""

with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as client:
    client.settimeout(15)
    client.connect("/run/matrix-ingress/tail.sock")
    client.sendall(b"POST /_matrix/media/v3/upload HTTP/1.1\r\nHost: localhost\r\n"
                   b"X-Forwarded-Host: matrix.test\r\nX-Forwarded-Proto: https\r\n"
                   b"Tailscale-User-Login: owner@example.test\r\nX-Forwarded-For: 100.64.1.%s\r\n"
                   b"Authorization: Bearer fixture\r\nContent-Length: 1024\r\n"
                   b"Expect: 100-continue\r\n\r\n" % (suffix or "2").encode())
    assert client.recv(1024).startswith(b"HTTP/1.1 100")
    client.sendall(b"partial")
    Path("/tmp/connected" + suffix).touch()
    assert client.recv(1) == b""
    Path("/tmp/disconnected" + suffix).touch()
