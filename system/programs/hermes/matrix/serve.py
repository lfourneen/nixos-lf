"""Own one ephemeral Serve session. Do not change saved Serve/Funnel settings."""
import json
import os
from pathlib import Path
import subprocess
import sys

sys.path.insert(0, os.path.dirname(os.path.realpath(__file__)))
from gate import allowed, phone_epoch

SOCKET = "/run/matrix-ingress/tail.sock"


def eligible(status, host, serves, funnels):
    return (not serves and not funnels and status.get("BackendState") == "Running"
            and status["CurrentTailnet"]["MagicDNSEnabled"] is True
            and status["Self"]["DNSName"].rstrip(".") == host
            and host in (status.get("CertDomains") or []))


def main(binary):
    def info(*args):
        return json.loads(subprocess.check_output([binary, *args, "status", "--json"], timeout=5))

    host = (Path(os.environ["CREDENTIALS_DIRECTORY"]) / "domain").read_text().strip()
    if not (Path(SOCKET).is_socket() and eligible(info(), host, info("serve"), info("funnel"))
            and allowed() and phone_epoch()):
        raise SystemExit("Matrix Serve prerequisites not met")
    # A foreground session is removed by tailscaled when this process exits.
    os.execv(binary, [binary, "serve", "--https=443", "unix:" + SOCKET])


if __name__ == "__main__":
    main(sys.argv[1])
