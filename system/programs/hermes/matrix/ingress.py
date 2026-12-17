"""Filter Matrix traffic from the phone, gateway and local profile editor."""
import asyncio
import hashlib
import hmac
import ipaddress
import json
import os
from pathlib import Path
import re
import socket
import sys

from aiohttp import ClientError, ClientSession, ClientTimeout, web
from yarl import URL

sys.path.insert(0, os.path.dirname(os.path.realpath(__file__)))
from gate import allowed, phone_epoch, unique
from phones import identities

BACKEND = "http://127.0.0.1:6167"
TAIL = "/run/matrix-ingress/tail.sock"
PROFILE = "/run/matrix-ingress/profile.sock"
LIMIT = 8 * 1024 * 1024
MEDIA_LIMIT = 20 * 1024 * 1024
NAME_LIMIT = 32


def tail_peer(headers, host, devices):
    # Only tailscaled (root) can reach the Unix socket. Serve overwrites the
    # source address and strips impersonated Tailscale identity headers.
    try:
        def one(name):
            value, = headers.getall(name)
            return value
        login = one("Tailscale-User-Login")
        source = ipaddress.ip_address(one("X-Forwarded-For"))
        return ("Tailscale-Funnel-Request" not in headers
                and one("X-Forwarded-Proto") == "https"
                and one("X-Forwarded-Host").lower() in (host, host + ":443")
                and any(login == owner and source in ips for owner, ips in devices))
    except (KeyError, ValueError, TypeError):
        return False


def media_route(method, path, host):
    if method == "POST" and path == "/_matrix/media/v3/upload":
        return "upload"
    if method == "GET":
        if path == "/_matrix/client/v1/media/config":
            return "config"
        match = re.fullmatch(r"/_matrix/client/v1/media/(download|thumbnail)/" + re.escape(host) +
                             r"/[A-Za-z0-9_-]{1,128}", path)
        if match:
            return match[1]
    return None


def valid_name(name):
    # CJK ideographic spaces are valid between visible characters.
    return (isinstance(name, str) and 0 < len(name) <= NAME_LIMIT and bool(name.strip())
            and name.replace("\u3000", " ").isprintable())


def profile_write(method, path, data, policy):
    if method != "PUT" or not isinstance(data, dict):
        return False
    base = "/_matrix/client/v3/profile/" + policy["bot"] + "/"
    if path == base + "displayname" and set(data) == {"displayname"}:
        return valid_name(data["displayname"])
    if path == base + "avatar_url" and set(data) == {"avatar_url"}:
        return isinstance(data["avatar_url"], str) and bool(re.fullmatch(
            "mxc://" + re.escape(policy["host"]) + r"/[A-Za-z0-9_-]{1,128}", data["avatar_url"]))
    return False


def redaction_target(method, path, room):
    if method == "PUT":
        match = re.fullmatch(r"/_matrix/client/(?:v3|r0)/rooms/" + re.escape(room) +
                             r"/redact/(\$[A-Za-z0-9_-]{1,255})/[^/]+", path)
        if match:
            return match[1]
    return None


def route_allowed(method, path, data, policy, local):
    if any(part in (".", "..") for part in path.split("/")) or any(c in path for c in "%\\?#\x00"):
        return False
    if method == "GET" and path == "/_matrix/client/versions":
        return True
    if media_route(method, path, policy["host"]):
        return True
    if not local and redaction_target(method, path, policy["room"]):
        return True
    if method == "POST" and path == "/_matrix/client/unstable/org.matrix.simplified_msc3575/sync":
        return not local
    match = re.fullmatch(r"/_matrix/client/(?:r0|v3|v4|v5)/(.+)", path)
    if not match:
        return False
    action = match[1]
    me = policy["bot" if local else "owner"]
    # Allow discovery without registering an external push gateway.
    if action == "pushers":
        return not local and method == "GET"
    if action == "login" and not local:
        if method == "GET":
            return True
        ident = data.get("identifier")
        return (method == "POST" and data.get("type") == "m.login.password" and
                isinstance(ident, dict) and ident.get("type") == "m.id.user" and
                ident.get("user") in (me, me[1:].split(":")[0]) and
                "user" not in data and "address" not in data and "medium" not in data)
    if action in ("account/whoami", "capabilities", "joined_rooms", "devices",
                  "keys/changes", "pushrules/", "pushrules", "notifications"):
        return method == "GET"
    if action == "sync":
        return method == "GET" or (method == "POST" and not local)
    if action in ("keys/query", "keys/claim", "keys/upload", "keys/signatures/upload"):
        return method == "POST"
    if not local and action in ("logout", "refresh", "keys/device_signing/upload", "delete_devices"):
        return method == "POST"
    if re.fullmatch(r"devices/[^/]+", action):
        return method == "GET" or (not local and method in ("PUT", "DELETE"))
    if action.startswith("profile/"):
        return method == "GET" and action.split("/")[1] in (policy["owner"], policy["bot"])
    if re.fullmatch(r"sendToDevice/m\.room\.encrypted/[^/]+", action):
        return method == "PUT"
    if not local and re.fullmatch(r"room_keys/(?:version|keys)(?:/[^/]+){0,2}", action):
        return method in ("GET", "POST", "PUT", "DELETE")
    user = "user/" + me + "/"
    if action.startswith(user):
        item = action[len(user):]
        if re.fullmatch(r"filter(?:/[^/]+)?", item):
            return method in ("GET", "POST")
        if item.startswith(("account_data/", "rooms/" + policy["room"] + "/account_data/")):
            return method in ("GET", "PUT")
    room = "rooms/" + policy["room"] + "/"
    if action.startswith(room):
        item = action[len(room):]
        if method == "GET":
            return item.split("/")[0] in {"state", "members", "joined_members", "messages",
                                         "event", "context", "relations", "hierarchy", "threads"}
        if method == "PUT" and re.fullmatch(r"send/m\.room\.encrypted/[^/]+", item):
            return data.get("algorithm") == "m.megolm.v1.aes-sha2" and bool(data.get("ciphertext"))
        if method == "POST":
            return item == "read_markers" or item.startswith("receipt/")
    # No admin, federation, registration, room creation, invites, publication,
    # membership changes, plaintext messages, URL previews or remote media.
    return False


def matrix_error(status):
    # Element's SDK distinguishes missing optional APIs by their errcode.
    # Never echo the request URI, transaction, credentials or exception text.
    code, message = {
        400: ("M_BAD_JSON", "Invalid request"),
        403: ("M_FORBIDDEN", "Access denied"),
        404: ("M_UNRECOGNIZED", "Unrecognized request"),
        405: ("M_UNRECOGNIZED", "Unrecognized method"),
        413: ("M_TOO_LARGE", "Request too large"),
    }.get(status, ("M_UNKNOWN", "Service unavailable"))
    return web.json_response({"errcode": code, "error": message}, status=status,
                             headers={"Cache-Control": "no-store"})


@web.middleware
async def matrix_errors(req, handler):
    try:
        return await handler(req)
    except web.HTTPException as exc:
        return matrix_error(exc.status)
    except (ClientError, TimeoutError):
        return matrix_error(502)


async def media_bytes(message):
    if (message.content_length or 0) > MEDIA_LIMIT:
        raise web.HTTPRequestEntityTooLarge(max_size=MEDIA_LIMIT, actual_size=message.content_length)
    data = bytearray()
    async for chunk in message.content.iter_chunked(65536):
        data.extend(chunk)
        if len(data) > MEDIA_LIMIT:
            raise web.HTTPRequestEntityTooLarge(max_size=MEDIA_LIMIT, actual_size=len(data))
    return data


async def check_redaction(client, policy, headers, event_id):
    # A room admin can also redact state. Limit this path to chat events
    # in this room, including the bot's replies. Never redact room policy.
    url = URL(BACKEND) / "_matrix/client/v3/rooms" / policy["room"] / "event" / event_id
    async with client.get(url, headers=headers, allow_redirects=False) as resp:
        if resp.status != 200 or resp.content_type != "application/json":
            raise web.HTTPForbidden()
        event = await resp.json()
    if (event.get("type") != "m.room.encrypted" or "state_key" in event
            or event.get("room_id") != policy["room"] or event.get("event_id") != event_id
            or event.get("sender") not in (policy["owner"], policy["bot"])):
        raise web.HTTPForbidden()


def application(policy, local, client, authorize=allowed, *, profile=False):
    devices = identities(policy) if not local else ()

    async def forward(req):
        if not authorize():
            raise web.HTTPServiceUnavailable()
        if not local and not tail_peer(req.headers, policy["host"], devices):
            raise web.HTTPForbidden()
        if req.path == "/.well-known/matrix/client" and req.method == "GET" and not local:
            return web.json_response({"m.homeserver": {"base_url": "https://" + policy["host"]}})
        if ("access_token" in req.query or "user_id" in req.query or req.rel_url.is_absolute()
                or len(req.headers.getall("Authorization", [])) > 1 or "Content-Encoding" in req.headers):
            raise web.HTTPForbidden()
        auth = req.headers.get("Authorization", "")
        if local and req.path != "/_matrix/client/versions":
            if not auth.startswith("Bearer ") or not hmac.compare_digest(
                    hashlib.sha256(auth[7:].encode()).hexdigest(), policy["token_hash"]):
                raise web.HTTPForbidden()
        media = media_route(req.method, req.path, policy["host"])
        target = redaction_target(req.method, req.path, policy["room"])
        if (media or target) and not auth.startswith("Bearer "):
            raise web.HTTPForbidden()
        if media == "upload":
            raw, data = await media_bytes(req), {}
        else:
            raw = await req.read()
            try:
                data = json.loads(raw) if raw else {}
            except (ValueError, RecursionError):
                raise web.HTTPBadRequest() from None
        if profile:
            # Separate private socket. Even a gateway with a valid bot token
            # cannot change account identity over the chat listener.
            read_back = req.method == "GET" and req.path == "/_matrix/client/v3/profile/" + policy["bot"]
            if not local or not (read_back or media == "upload" or profile_write(req.method, req.path, data, policy)):
                raise web.HTTPForbidden()
        elif not isinstance(data, dict) or not route_allowed(req.method, req.path, data, policy, local):
            raise web.HTTPNotFound()
        # Build a new request. Neither the upstream address nor forwarding
        # headers can be chosen by the caller. Never follow redirects with auth.
        headers = {"Content-Type": "application/octet-stream" if media == "upload" else "application/json"}
        if profile and media == "upload":
            headers["Content-Type"] = "image/png"
        if auth:
            headers["Authorization"] = auth
        if not authorize():
            raise web.HTTPServiceUnavailable()
        # Check policy on the decoded path, forward the original segments.
        # A secret-storage key ID is base64 and may contain %2F. Rebuilding
        # from req.path turns it into a separator and Conduit returns 404.
        raw_path = req.rel_url.raw_path
        if "%2f" in raw_path.lower():
            prefix, _, name = raw_path.rpartition("/")
            if not prefix.endswith("/account_data") or "%2f" in prefix.lower() or not name:
                raise web.HTTPNotFound()
        url = URL(BACKEND).with_path(raw_path, encoded=True)
        if target:
            await check_redaction(client, policy, headers, target)
            raw = b"{}"  # Discard plaintext reasons and any alternate target.
            if not authorize():
                raise web.HTTPServiceUnavailable()
        elif media == "download":
            url = url.with_query(allow_remote="false", allow_redirect="false")
        elif media == "thumbnail":
            # The profile editor supplies a normalized, bounded PNG. Do not
            # forward arbitrary dimensions or let Conduit contact peers.
            url = url.with_query(width="256", height="256", method="scale", allow_remote="false",
                                 allow_redirect="false")
        elif not media and not profile:
            url = url.with_query(req.query)
        # Drop upload filenames. The encrypted room event carries the name
        # and MIME type. Only the authenticated local media API is reachable.
        async with client.request(req.method, url, data=raw, headers=headers,
                                  allow_redirects=False) as resp:
            if 300 <= resp.status < 400:
                raise web.HTTPBadGateway()
            download = media in ("download", "thumbnail") and resp.status == 200
            body = await media_bytes(resp) if download else await resp.read()
            if not authorize():
                raise web.HTTPServiceUnavailable()
            if resp.status >= 400 and resp.content_type != "application/json":
                return matrix_error(resp.status)
            response_headers = {"Cache-Control": "no-store"}
            content_type = "application/json"
            if download:
                response_headers.update({"X-Content-Type-Options": "nosniff", "Content-Disposition": "attachment"})
                content_type = resp.content_type if resp.content_type in ("image/png", "image/jpeg") else "application/octet-stream"
            return web.Response(status=resp.status, body=body, headers=response_headers, content_type=content_type)

    app = web.Application(client_max_size=LIMIT, middlewares=[matrix_errors])
    app.router.add_route("*", "/{rest:.*}", forward)
    return app


async def serve():
    if not allowed() or os.environ.get("LISTEN_PID") != str(os.getpid()) or os.environ.get("LISTEN_FDS") != "1":
        raise SystemExit(1)
    policy = json.loads((Path(os.environ["CREDENTIALS_DIRECTORY"]) / "policy").read_bytes(),
                        object_pairs_hook=unique)
    sock = socket.socket(fileno=3)
    if sock.getsockname() != ("127.0.0.1", 6167):
        raise SystemExit(1)
    async with ClientSession(timeout=ClientTimeout(total=90), trust_env=False) as client:
        for _ in range(100):
            if not allowed():
                return
            try:
                async with client.get(BACKEND + "/_matrix/client/versions", allow_redirects=False) as r:
                    if r.status == 200:
                        break
            except ClientError:
                pass
            await asyncio.sleep(.1)
        else:
            raise SystemExit(1)
        epoch = phone_epoch()

        def phone_allowed():
            return epoch and epoch == phone_epoch() and allowed()

        for path in (None, TAIL, PROFILE):
            app = application(policy, path != TAIL, client, phone_allowed if path == TAIL else allowed,
                              profile=path == PROFILE)
            runner = web.AppRunner(app, access_log=None, handler_cancellation=path == TAIL)
            await runner.setup()
            site = web.SockSite(runner, sock) if path is None else web.UnixSite(runner, path)
            await site.start()
            if path == TAIL:
                phone = runner.server
        with socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM) as notify:
            notify.connect(os.environ["NOTIFY_SOCKET"].replace("@", "\0", 1))
            notify.sendall(b"READY=1")
        # Cancel in-flight /sync requests as well as refusing new requests.
        while allowed():
            await asyncio.sleep(.25)
            current = phone_epoch()
            if current != epoch:
                for connection in phone.connections:
                    connection.force_close()
                epoch = current


if __name__ == "__main__":
    asyncio.run(serve())
