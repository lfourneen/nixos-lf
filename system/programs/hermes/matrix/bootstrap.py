"""Provision an offline, invite-only Conduit store. Only encrypted output leaves the namespace."""
import argparse
import asyncio
import base64
import contextlib
import gzip
import hashlib
import http.client
import json
import logging
import os
from pathlib import Path
import resource
import secrets
import socket
import sqlite3
import subprocess
import sys
import time
from urllib.parse import quote

sys.path.insert(0, str(Path(__file__).resolve().parent))
from phones import identities

ROOT = Path("/dev/shm")
DOMAIN = "matrix.test"
DEVICE = "HERMES01"
# This temporary listener also runs after deployment, when user.slice
# reserves 6167 even in a new network namespace.
PORT = 16168
API = "/_matrix/client/v3/"
OUTPUT = Path("system/secrets/matrix-secrets.yaml")
MODE = Path("/run/proxy-mode/state.json")


def check(ok, message):
    if not ok:
        raise RuntimeError(message)


def request(method, route, body=None, token=None, expected=200):
    headers = {"Content-Type": "application/json"}
    if token:
        headers["Authorization"] = "Bearer " + token
    with contextlib.closing(http.client.HTTPConnection("127.0.0.1", PORT, timeout=15)) as conn:
        conn.request(method, API + route, json.dumps(body) if body is not None else None, headers)
        response = conn.getresponse()
        data = json.loads(response.read())
        check(response.status == expected, "unexpected status")
        return data


@contextlib.contextmanager
def server(binary, registration=None):
    # No password or token in a config file, command line, or application log.
    config = ROOT / "config.toml"
    config.write_text(f'[global]\naddress="127.0.0.1"\nport={PORT}\nserver_name="unconfigured.invalid"\n'
                      'database_path="/dev/shm/db"\ndatabase_backend="sqlite"\n'
                      'allow_federation=false\nallow_registration=false\nallow_room_creation=false\n'
                      'allow_check_for_updates=false\nallow_encryption=true\ntrusted_servers=[]\nlog="off"\n')
    env = {"CONDUIT_CONFIG": str(config), "CONDUIT_SERVER_NAME": DOMAIN, "TOKIO_WORKER_THREADS": "2"}
    if registration:
        env.update(CONDUIT_ALLOW_REGISTRATION="true", CONDUIT_REGISTRATION_TOKEN=registration,
                   CONDUIT_ALLOW_ROOM_CREATION="true")
    with subprocess.Popen([binary], env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL) as proc:
        try:
            for _ in range(120):
                check(proc.poll() is None, "server exited")
                try:
                    request("GET", "login")
                    break
                except ConnectionRefusedError:
                    time.sleep(.1)
            else:
                raise TimeoutError()
            yield
        finally:
            # This is the child we just started, in the private network namespace.
            if proc.poll() is None:
                proc.terminate()
                proc.wait(timeout=20)


async def crypto(bot, password):
    import aiohttp
    from mautrix.api import HTTPAPI
    from mautrix.client import Client
    from mautrix.client.state_store import MemoryStateStore, MemorySyncStore
    from mautrix.crypto import OlmMachine
    from mautrix.crypto.store.asyncpg import PgCryptoStore
    from mautrix.util.async_db import Database
    from plugins.platforms.matrix.adapter_crypto import _CryptoStateStore

    me = bot["user_id"]
    async with aiohttp.ClientSession(trust_env=False) as session:
        api = HTTPAPI(base_url=f"http://127.0.0.1:{PORT}", token=bot["access_token"], client_session=session)
        state = MemoryStateStore()
        client = Client(mxid=me, device_id=DEVICE, api=api, state_store=state, sync_store=MemorySyncStore())
        db = Database.create("sqlite:////dev/shm/crypto.db", upgrade_table=PgCryptoStore.upgrade_table)
        await db.start()
        try:
            # Match the installed Hermes adapter's account and pickle binding.
            store = PgCryptoStore(account_id=me, pickle_key=f"{me}:{DEVICE}", db=db)
            await store.open()
            await store.put_device_id(DEVICE)
            machine = OlmMachine(client, store, _CryptoStateStore(state, set(), client))
            await machine.load()
            await machine.share_keys()
            # Conduit requires interactive password authentication when publishing a master key.
            upload = client.upload_cross_signing_keys

            async def authenticated(keys, auth=None):
                await upload(keys, auth={"type": "m.login.password", "password": password,
                                         "identifier": {"type": "m.id.user", "user": me}})

            client.upload_cross_signing_keys = authenticated
            key = await machine.generate_recovery_key()
            await machine.verify_with_recovery_key(key)
            return key, machine.account.signing_key
        finally:
            await db.stop()


def snapshot(path):
    with contextlib.closing(sqlite3.connect(path)) as db:
        check(db.execute("pragma wal_checkpoint(truncate)").fetchone()[0] == 0, "busy")
        check(db.execute("pragma integrity_check").fetchone() == ("ok",), "database error")
        check(db.execute("pragma page_count").fetchone()[0] > 1, "empty database")
    return base64.b64encode(gzip.compress(path.read_bytes())).decode("ascii")


def provision(binary, owner, policy):
    registration = secrets.token_hex(32)
    accounts = {}
    passwords = {}
    with server(binary, registration):
        # Only the first real account gets Conduit admin rights. Do not use it for chat.
        for name in ("maintenance", owner, "hermes"):
            passwords[name] = secrets.token_urlsafe(36)
            account = request("POST", "register", {
                "username": name, "password": passwords[name],
                "device_id": DEVICE if name == "hermes" else "SETUP",
                "auth": {"type": "m.login.registration_token", "token": registration}})
            check(account["user_id"] == f"@{name}:{DOMAIN}", "identity mismatch")
            accounts[name] = account
        admin, human, bot = (accounts[k] for k in ("maintenance", owner, "hermes"))
        check(bot["device_id"] == DEVICE, "device mismatch")
        for user, rooms in ((admin, 1), (human, 0), (bot, 0)):
            check(len(request("GET", "joined_rooms", token=user["access_token"])["joined_rooms"]) == rooms,
                  "unexpected administrator or room")
        request("POST", "logout", {}, admin["access_token"])
        room = request("POST", "createRoom", {
            "visibility": "private", "preset": "private_chat",
            "creation_content": {"m.federate": False},
            "initial_state": [{"type": "m.room.guest_access", "state_key": "",
                               "content": {"guest_access": "forbidden"}},
                              {"type": "m.room.history_visibility", "state_key": "",
                               "content": {"history_visibility": "joined"}},
                              {"type": "m.room.encryption", "state_key": "",
                               "content": {"algorithm": "m.megolm.v1.aes-sha2"}}],
        }, human["access_token"])["room_id"]
        path = "rooms/" + quote(room, safe="") + "/"
        for kind, key, value in (("encryption", "algorithm", "m.megolm.v1.aes-sha2"),
                                 ("history_visibility", "history_visibility", "joined"),
                                 ("join_rules", "join_rule", "invite"), ("guest_access", "guest_access", "forbidden")):
            state = request("GET", path + "state/m.room." + kind, token=human["access_token"])
            check(state.get(key) == value, "unexpected room state")
        request("POST", path + "invite", {"user_id": bot["user_id"]}, human["access_token"])
        request("POST", path + "join", {}, bot["access_token"])
        request("POST", "logout", {}, human["access_token"])
    # Check a fresh process against the sealed database before exporting anything.
    with server(binary):
        token = bot["access_token"]
        request("POST", "register", {}, expected=403)
        request("POST", "register?kind=guest", {}, expected=403)
        request("POST", "createRoom", {}, token, expected=403)
        check(request("GET", "joined_rooms", token=token)["joined_rooms"] == [room], "wrong room")
        check(set(request("GET", path + "joined_members", token=token)["joined"]) ==
              {bot["user_id"], human["user_id"]}, "unexpected member")
        recovery, fingerprint = asyncio.run(crypto(bot, passwords["hermes"]))
        kms = request("POST", "keys/query", {"device_keys": {bot["user_id"]: [DEVICE]}}, token)
        identity = kms["device_keys"][bot["user_id"]][DEVICE]
        check(identity["keys"]["ed25519:" + DEVICE] == fingerprint and
              len(identity["signatures"][bot["user_id"]]) >= 2, "device signature missing")
    policy.update(host=DOMAIN, owner=human["user_id"], room=room, bot=bot["user_id"],
                  token_hash=hashlib.sha256(token.encode()).hexdigest())
    return {
        "matrix_domain": DOMAIN, "matrix_room": room, "matrix_owner": human["user_id"],
        "matrix_user_id": bot["user_id"], "matrix_access_token": token,
        "matrix_recovery_key": recovery, "matrix_fingerprint": fingerprint,
        "matrix_owner_password": passwords[owner], "matrix_bot_password": passwords["hermes"],
        "matrix_admin_password": passwords["maintenance"], "matrix_policy": json.dumps(policy),
        "matrix_conduit_seed": snapshot(ROOT / "db/conduit.db"),
        "matrix_crypto_seed": snapshot(ROOT / "crypto.db"),
    }


def isolated(args):
    global DOMAIN
    check(os.stat("/proc/self/ns/net").st_ino != args.network, "network namespace missing")
    check(socket.if_nameindex() == [(1, "lo")], "expected a fresh network namespace")
    subprocess.run(["mount", "-t", "tmpfs", "-o", "size=128m,mode=0700,nosuid,nodev", "tmpfs", str(ROOT)],
                   check=True)
    subprocess.run(["ip", "link", "set", "lo", "up"], check=True)
    os.environ.update(HOME=str(ROOT), HERMES_HOME=str(ROOT / ".hermes"), TMPDIR=str(ROOT))
    os.chdir(ROOT)
    (ROOT / "db").mkdir()
    policy = json.load(sys.stdin)
    DOMAIN = policy["host"]
    logging.disable(logging.CRITICAL)
    data = provision(args.conduit, args.owner, policy)
    sys.stdout.write(json.dumps(data))


def phone_devices(status, names):
    suffix = "." + status["CurrentTailnet"]["MagicDNSSuffix"] + "."
    peers = [p for p in status["Peer"].values() if p["OS"] == "android"
             and not p.get("Expired") and not p.get("Tags")
             and p["UserID"] == status["Self"]["UserID"] and p["DNSName"].endswith(suffix)]
    if names:
        selected = []
        for name in names:
            matches = [p for p in peers if p["DNSName"] == name + suffix]
            check(len(matches) == 1, "phone must match a unique personal Android device")
            selected.extend(matches)
    else:
        check(len(peers) == 1, "specify --phone for each authorized Android device")
        selected = peers
    devices = [{"login": status["User"][str(p["UserID"])]["LoginName"], "addresses": p["TailscaleIPs"]}
               for p in selected]
    identities({"devices": devices})
    return devices


def main():
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    os.umask(0o077)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--conduit", required=True)
    parser.add_argument("--owner", default="lfour")
    parser.add_argument("--create", action="store_true")
    parser.add_argument("--phone", action="append", help="short MagicDNS name to authorize, repeat per device")
    parser.add_argument("--network", type=int, help=argparse.SUPPRESS)
    args = parser.parse_args()
    if args.network is not None:
        isolated(args)
        return
    import re
    check(re.fullmatch("[a-z][a-z0-9_-]*", args.owner) and args.owner not in
          {"maintenance", "hermes", "conduit"}, "invalid owner")
    policy = {"host": DOMAIN}
    if args.create:
        check(not OUTPUT.exists() and json.loads(MODE.read_bytes())["mode"] == "proxy", "already exists or not B")
        status = json.loads(subprocess.check_output(["tailscale", "status", "--json"]))
        host = status["Self"]["DNSName"].rstrip(".")
        check(host in (status["CertDomains"] or []) and status["CurrentTailnet"]["MagicDNSEnabled"],
              "HTTPS or MagicDNS unavailable")
        policy = {"host": host, "devices": phone_devices(status, args.phone)}
    child = subprocess.run(["unshare", "--user", "--map-root-user", "--net", "--mount",
                            "--propagation", "private", "--", sys.executable, "-IB", __file__,
                            "--network", str(os.stat("/proc/self/ns/net").st_ino),
                            "--conduit", args.conduit, "--owner", args.owner],
                           input=json.dumps(policy).encode(), stdout=subprocess.PIPE)
    check(child.returncode == 0, "isolated provisioning failed")
    data = json.loads(child.stdout)
    print("Private room, bot membership, closed registration, non-admin bot, recovery and signatures verified.")
    print("Compressed seed sizes (base64)", len(data["matrix_conduit_seed"]), len(data["matrix_crypto_seed"]))
    if args.create:
        encrypted = subprocess.check_output(["sops", "encrypt", "--filename-override", str(OUTPUT),
                                             "--input-type", "json", "--output-type", "yaml"], input=child.stdout)
        verified = subprocess.check_output(["sops", "decrypt", "--filename-override", str(OUTPUT),
                                            "--input-type", "yaml", "--output-type", "json"], input=encrypted)
        check(data == json.loads(verified), "SOPS validation failed")
        with OUTPUT.open("xb") as dest:
            dest.write(encrypted)
        print("Verified SOPS round trip and saved ciphertext only.")


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        # No traceback values, URLs, response bodies or credentials in diagnostics.
        import traceback
        print("Provisioning stopped", type(exc).__name__,
              [(f.name, f.lineno) for f in traceback.extract_tb(exc.__traceback__)[-7:]], file=sys.stderr)
        sys.exit(1)
