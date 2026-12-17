"""Disposable Conduit + real Hermes gateway. Run only inside a fresh network/mount/PID namespace."""
import asyncio
import base64
import json
import logging
import os
from pathlib import Path
import resource
import socket
import subprocess
import sys
import traceback
from unittest.mock import patch

from aiohttp import ClientSession, UnixConnector, web
from mautrix.crypto.attachments import decrypt_attachment, encrypt_attachment

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "system/programs/hermes/matrix"))
import bootstrap
import bot_profile
import ingress
import seed

ROOT = bootstrap.ROOT
HOME = ROOT / "profile/.hermes"
ingress.BACKEND = f"http://127.0.0.1:{bootstrap.PORT}"


async def profile(phone, headers, bot, endpoint, policy, token):
    picture = base64.b64decode("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII=")
    socket_path = str(ROOT / "profile.sock")
    route = bootstrap.API + "profile/" + policy["bot"]
    for client, url, auth in ((phone, "http://localhost", headers),
                              (bot, endpoint, {"Authorization": "Bearer " + token})):
        async with client.put(url + route + "/displayname", headers=auth, json={"displayname": "denied"}) as r:
            assert r.status == 404
    await bot_profile.update(socket_path, policy["bot"], token, "Test profile", None)
    await bot_profile.update(socket_path, policy["bot"], token, None, picture)
    async with phone.get("http://localhost" + route, headers=headers) as r:
        fields = await r.json()
        assert fields["displayname"] == "Test profile"
        key = fields["avatar_url"][6:]
    member = "rooms/" + policy["room"] + "/state/m.room.member/" + policy["bot"]
    async with phone.get("http://localhost" + bootstrap.API + member, headers=headers) as r:
        state = await r.json()
        assert all(state.get(k) == fields[k] for k in ("displayname", "avatar_url"))
    for method in ("download", "thumbnail"):
        url = "http://localhost/_matrix/client/v1/media/" + method + "/" + key
        async with phone.get(url + "?width=96&height=96&method=crop", headers=headers) as r:
            assert r.status == 200, (method, r.status)
            body = await r.read()
            assert body.startswith(b"\x89PNG") and (method == "thumbnail" or body == picture)
    print("Operator-only profile, phone avatar download and thumbnail passed", flush=True)


async def attachments(phone, headers, bot, endpoint, policy, token):
    # Exercise encrypted attachment bytes in both directions. The phone
    # sends a ciphertext larger than the separate JSON request ceiling.
    owner_base = "http://localhost/_matrix/"
    bot_base = endpoint + "/_matrix/"
    bot_headers = {"Authorization": "Bearer " + token}
    async with phone.get(owner_base + "client/v1/media/config", headers=headers) as r:
        assert (await r.json())["m.upload.size"] == ingress.MEDIA_LIMIT
    for outbound in (False, True):
        sender, receiver = (bot, phone) if outbound else (phone, bot)
        send_url, receive_url = (bot_base, owner_base) if outbound else (owner_base, bot_base)
        send_auth, receive_auth = (bot_headers, headers) if outbound else (headers, bot_headers)
        plain = os.urandom(1024 if outbound else ingress.LIMIT + 512)
        encrypted, info = encrypt_attachment(plain)
        async with sender.post(send_url + "media/v3/upload?filename=private.png",
                               data=encrypted, headers=send_auth) as r:
            assert r.status == 200, r.status
            uri = (await r.json())["content_uri"]
            assert uri.startswith("mxc://" + policy["host"] + "/")
        download = receive_url + "client/v1/media/download/" + uri[6:]
        async with receiver.get(download + "?allow_redirect=true", headers=receive_auth) as r:
            assert r.status == 200 and r.content_type == "application/octet-stream"
            assert "private.png" not in str(r.headers)
            received = await r.read()
            assert decrypt_attachment(received, info.key.key, info.hashes["sha256"], info.iv) == plain
    with patch.object(ingress, "MEDIA_LIMIT", 100):
        async with phone.post(owner_base + "media/v3/upload", data=encrypted, headers=headers) as r:
            assert r.status == 413 and (await r.json())["errcode"] == "M_TOO_LARGE"
    for route in ("client/v1/media/download/remote.test/abc", "client/v1/media/preview_url"):
        async with phone.get(owner_base + route, headers=headers) as r:
            assert r.status == 404
    async with phone.get(download, headers={k: v for k, v in headers.items() if k != "Authorization"}) as r:
        assert r.status == 403


async def redact(phone, path, headers, bot, bot_path, token):
    event = {"algorithm": "m.megolm.v1.aes-sha2", "ciphertext": "fixture"}
    for sender, base, auth, txn in ((phone, path, headers, "own"),
                                    (bot, bot_path, {"Authorization": "Bearer " + token}, "reply")):
        async with sender.put(base + "send/m.room.encrypted/" + txn, headers=auth, json=event) as r:
            event_id = (await r.json())["event_id"]
        async with phone.put(path + f"redact/{event_id}/{txn}-redaction", headers=headers, json={}) as r:
            assert r.status == 200, r.status
        async with phone.get(path + f"event/{event_id}", headers=headers) as r:
            assert "ciphertext" not in (await r.json())["content"]
    async with phone.get(path + "state", headers=headers) as r:
        state = next(e["event_id"] for e in await r.json() if e["type"] == "m.room.encryption")
    async with phone.put(path + f"redact/{state}/txn2", headers=headers, json={}) as r:
        assert r.status == 403


async def run(data, binary, config):
    policy = json.loads(data["matrix_policy"])
    active = True
    runners = []
    statuses = []

    async def observe(req, handler):
        result = await handler(req)
        statuses.append(result.status)
        return result

    async with ClientSession() as client:
        for sock in (None, "test.sock", "profile.sock"):
            app = ingress.application(policy, sock != "test.sock", client, lambda: active,
                                      profile=sock == "profile.sock")
            app.middlewares.append(web.middleware(observe))
            runner = web.AppRunner(app, access_log=None, shutdown_timeout=.3)
            await runner.setup()
            site = (web.TCPSite(runner, "127.0.0.1", 16167) if sock is None else
                    web.UnixSite(runner, str(ROOT / sock)))
            await site.start()
            runners.append(runner)
        endpoint = "http://127.0.0.1:16167"
        async with client.get(endpoint + bootstrap.API + "account/whoami") as r:
            assert r.status == 403
        async with ClientSession(connector=UnixConnector(path=str(ROOT / "test.sock"))) as phone:
            path = "http://localhost" + bootstrap.API
            official, embedded = policy["devices"]
            headers = {"X-Forwarded-For": official["addresses"][0], "Tailscale-User-Login": official["login"],
                       "X-Forwarded-Host": policy["host"], "X-Forwarded-Proto": "https"}
            async with phone.get(path + "login") as r:
                assert r.status == 403
            async with phone.post(path + "login", headers=headers, json={
                "type": "m.login.password", "identifier": {"type": "m.id.user", "user": policy["owner"]},
                "password": data["matrix_owner_password"]}) as r:
                assert r.status == 200
                login = await r.json()
            headers["Authorization"] = "Bearer " + login["access_token"]
            # Keep the same Element session when Android switches VPN clients.
            for ip, expected in (("100.64.1.9", 403), (embedded["addresses"][0], 200),
                                 (official["addresses"][0], 200)):
                headers["X-Forwarded-For"] = ip
                async with phone.get(path + "account/whoami", headers=headers) as r:
                    assert r.status == expected
                    if expected == 200:
                        assert (await r.json())["user_id"] == policy["owner"]
            await profile(phone, headers, client, endpoint, policy, data["matrix_access_token"])
            async with phone.get(path + "joined_rooms", headers=headers) as r:
                assert (await r.json())["joined_rooms"] == [policy["room"]]
            async with phone.get(path + "pushers", headers=headers) as r:
                assert r.status == 200 and (await r.json())["pushers"] == []
            for route in ("publicRooms", "register", "createRoom", "pushers/set"):
                async with phone.post(path + route, headers=headers, json={}) as r:
                    assert r.status == 404
                    assert r.headers["Cache-Control"] == "no-store"
                    assert (await r.json())["errcode"] == "M_UNRECOGNIZED"
            await attachments(phone, headers, client, endpoint, policy, data["matrix_access_token"])
            room = "rooms/" + policy["room"] + "/"
            await redact(phone, path + room, headers, client, endpoint + bootstrap.API + room,
                         data["matrix_access_token"])
            print("Authenticated encrypted media, message redaction and state protection passed", flush=True)
            async with phone.get("http://localhost/_matrix/client/versions", headers=headers) as r:
                assert (await r.json())["unstable_features"]["org.matrix.simplified_msc3575"]
            async with phone.post("http://localhost/_matrix/client/unstable/org.matrix.simplified_msc3575/sync",
                                  json={"conn_id": "offline", "lists": {"main": {
                                      "ranges": [[0, 5]], "timeline_limit": 5,
                                      "required_state": [["m.room.encryption", ""]]}}}, headers=headers) as r:
                if r.status != 200:
                    print("Slide result", r.status, (await r.json()).get("errcode"))
                assert r.status == 200
                assert policy["room"] in (await r.json())["rooms"]
        print("Client login, private room, sliding sync, directory and registration policy passed", flush=True)
        (HOME / "config.yaml").write_bytes(config.read_bytes())
        env = dict(HOME=str(HOME.parent), HERMES_HOME=str(HOME), PATH=os.environ["PATH"],
                   TMPDIR=str(ROOT), XDG_RUNTIME_DIR=str(ROOT), NO_PROXY="127.0.0.1,localhost",
                   MATRIX_HOMESERVER=endpoint, MATRIX_DEVICE_ID=bootstrap.DEVICE,
                   MATRIX_ACCESS_TOKEN=data["matrix_access_token"], MATRIX_E2EE_MODE="required",
                   MATRIX_USER_ID=policy["bot"], MATRIX_RECOVERY_KEY=data["matrix_recovery_key"],
                   MATRIX_ALLOWED_USERS=policy["owner"], MATRIX_ALLOWED_ROOMS=policy["room"],
                   MATRIX_HOME_ROOM=policy["room"], MATRIX_REQUIRE_MENTION="false",
                   MATRIX_REACTIONS="false", MATRIX_AUTO_THREAD="false", DEEPSEEK_API_KEY="offline")
        state = HOME / "gateway_state.json"
        with subprocess.Popen([binary, "gateway"], env=env, stdout=subprocess.DEVNULL,
                              stderr=subprocess.DEVNULL, cwd=HOME.parent) as child:
            try:
                for _ in range(180):
                    if child.poll() is not None:
                        break
                    if state.exists():
                        platforms = json.loads(state.read_bytes()).get("platforms", {})
                        if platforms.get("matrix", {}).get("state") == "connected":
                            break
                    await asyncio.sleep(.25)
                record = json.loads(state.read_bytes()) if state.exists() else {}
                matrix = record.get("platforms", {}).get("matrix", {})
                print("Gateway", record.get("gateway_state"), "Matrix", matrix.get("state"),
                      "HTTP status codes",
                      sorted(set(statuses)), flush=True)
                assert matrix.get("state") == "connected"
                for log in (HOME / "logs").glob("*.log"):
                    assert b"recovery key verification failed" not in log.read_bytes()
                active = False
                async with client.get(endpoint + "/_matrix/client/versions") as r:
                    assert r.status == 503 and (await r.json())["errcode"] == "M_UNKNOWN"
            finally:
                if child.poll() is None:
                    child.terminate()
                    # Keep the event loop running during shutdown. Revoke
                    # outstanding long polls just like the real ingress.
                    for runner in runners:
                        await runner.cleanup()
                    await asyncio.to_thread(child.wait, timeout=75)


def main():
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    os.umask(0o077)
    logging.disable(logging.CRITICAL)
    assert os.getpid() == 1 and socket.if_nameindex() == [(1, "lo")]
    subprocess.run(["mount", "-t", "tmpfs", "-o", "size=256m,mode=0700", "tmpfs", str(ROOT)], check=True)
    subprocess.run(["ip", "link", "set", "lo", "up"], check=True)
    os.environ.update(HOME=str(ROOT), HERMES_HOME=str(ROOT / ".hermes"), TMPDIR=str(ROOT))
    os.chdir(ROOT)
    (ROOT / "db").mkdir()
    # Standard base64 key IDs can contain slashes. The entire event type
    # must remain a single encoded segment through the HTTPS filter.
    from mautrix.crypto.ssss.key import Key
    key = Key.generate()
    key.id = "test/with+slash"
    with patch.object(Key, "generate", return_value=key):
        data = bootstrap.provision(sys.argv[1], "owner", {"devices": [
            {"login": "test@example.test", "addresses": ["100.64.1.2"]},
            {"login": "test@example.test", "addresses": ["100.64.1.3"]},
        ]})
    (ROOT / "db").rename(ROOT / "original")
    for key, directory, db in (("matrix_conduit_seed", "db", "conduit.db"),
                               ("matrix_crypto_seed", "profile", ".hermes/platforms/matrix/store/crypto.db")):
        target = ROOT / directory
        target.mkdir()
        with os.fdopen(os.memfd_create("seed"), "wb") as stream:
            stream.write(data[key].encode())
            stream.flush()
            seed.install(target, db, Path("/proc/self/fd") / str(stream.fileno()))
    with bootstrap.server(sys.argv[1]):
        asyncio.run(run(data, sys.argv[2], Path(sys.argv[3])))


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        print(type(exc).__name__, [(f.name, f.lineno) for f in traceback.extract_tb(exc.__traceback__)[-6:]])
        sys.exit(1)
