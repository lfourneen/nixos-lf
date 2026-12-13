"""Update only the deployed bot's Matrix profile through the private local socket."""
import argparse
import asyncio
import os
from pathlib import Path
import pwd
import stat
import subprocess
import sys
import unicodedata

from aiohttp import ClientError, ClientSession, ClientTimeout, UnixConnector
from yarl import URL

sys.path.insert(0, os.path.dirname(os.path.realpath(__file__)))
from gate import allowed
from ingress import MEDIA_LIMIT, NAME_LIMIT, PROFILE, valid_name

MAX_PIXELS = 36_000_000
MAX_EDGE = 512
# The unprivileged decoder reports only fixed exit codes or a normalized PNG.
TOO_LARGE = 10
TOO_MANY_PIXELS = 11


def display_name(value):
    value = unicodedata.normalize("NFC", value)
    if len(value) > NAME_LIMIT:
        raise ValueError(f"The display name has {len(value)} characters. The limit is {NAME_LIMIT}.")
    if not valid_name(value):
        raise ValueError("Enter a nonempty display name with printable characters. CJK is supported.")
    return value


def read_option(value, validate, label, option):
    while value is not None:
        try:
            return validate(value)
        except ValueError as exc:
            if not sys.stdin.isatty():
                raise SystemExit(f"{exc} Correct {option} and try again.") from None
            print(exc, file=sys.stderr)
        try:
            value = input(f"Enter a new {label} or press Enter to cancel > ")
        except (EOFError, KeyboardInterrupt):
            value = ""
        if not value:
            raise SystemExit("Cancelled. The profile is unchanged.")
    return None


def normalize(path):
    """Decode only as the invoking desktop user, without any bot credentials."""
    if os.geteuid() == 0:
        raise ValueError("Refusing to decode a picture as root")
    from PIL import Image, ImageOps

    fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK | os.O_NOCTTY)
    with os.fdopen(fd, "rb") as stream:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or not info.st_size:
            raise ValueError("Unsupported image size")
        if info.st_size > MEDIA_LIMIT:
            raise SystemExit(TOO_LARGE)
        try:
            image = Image.open(stream, formats=("PNG", "JPEG", "WEBP"))
        except Image.DecompressionBombError:
            raise SystemExit(TOO_MANY_PIXELS) from None
        with image as picture:
            if picture.width * picture.height > MAX_PIXELS:
                raise SystemExit(TOO_MANY_PIXELS)
            if getattr(picture, "is_animated", False):
                raise ValueError("Animated images are unsupported")
            picture.thumbnail((MAX_EDGE, MAX_EDGE), Image.Resampling.LANCZOS)
            pixels = ImageOps.exif_transpose(picture).convert("RGBA")
            pixels.info.clear()
            pixels.save(sys.stdout.buffer, "PNG")


def prepare_avatar(path):
    uid = int(os.environ.get("SUDO_UID", "0"))
    if uid <= 0:
        raise SystemExit("Run sudo hermes-matrix-profile from your desktop account.")
    caller = pwd.getpwuid(uid)
    if path.startswith("~/"):
        path = str(Path(caller.pw_dir) / path[2:])
    result = subprocess.run(
        [sys.executable, "-IB", os.path.realpath(__file__), "--normalize", path],
        user=uid, group=caller.pw_gid, extra_groups=[], stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=20)
    if result.returncode == TOO_LARGE:
        raise ValueError(f"The picture exceeds the {MEDIA_LIMIT // 1024**2} MiB file size limit.")
    if result.returncode == TOO_MANY_PIXELS:
        raise ValueError(f"The picture exceeds the {MAX_PIXELS // 1_000_000} megapixel limit.")
    if result.returncode or not result.stdout.startswith(b"\x89PNG\r\n\x1a\n"):
        raise ValueError("Cannot read this picture. Choose a local static PNG, JPEG or WebP file.")
    return result.stdout


async def update(socket_path, bot, token, name, avatar):
    base = URL("http://localhost/_matrix")
    profile = base / "client/v3/profile" / bot
    async with ClientSession(connector=UnixConnector(path=socket_path), trust_env=False,
                             timeout=ClientTimeout(total=20),
                             headers={"Authorization": "Bearer " + token}) as client:
        async def request(method, url, **kwargs):
            async with client.request(method, url, allow_redirects=False, **kwargs) as response:
                if response.status != 200:
                    raise SystemExit(f"Matrix rejected the request (HTTP {response.status}). Check the current profile.")
                return await response.json()

        changes = {}
        if name is not None:
            changes["displayname"] = name
        if avatar is not None:
            upload = await request("POST", base / "media/v3/upload", data=avatar)
            changes["avatar_url"] = upload["content_uri"]
        for field, value in changes.items():
            await request("PUT", profile / field, json={field: value})
        current = await request("GET", profile)
        if any(current.get(k) != v for k, v in changes.items()):
            raise SystemExit("Matrix did not confirm all changes. Check the current profile.")


def main():
    parser = argparse.ArgumentParser(prog="hermes-matrix-profile", description="Update the Hermes Matrix profile in mode B.")
    parser.add_argument("--name", help=f"Display name, up to {NAME_LIMIT} Unicode characters, including CJK")
    parser.add_argument("--picture", "--avatar", help=(
        f"Local static PNG, JPEG or WebP, up to {MEDIA_LIMIT // 1024**2} MiB and "
        f"{MAX_PIXELS // 1_000_000} megapixels. The longest side is saved at up to {MAX_EDGE} pixels."))
    args = parser.parse_args()
    if args.picture is None and args.name is None:
        parser.error("provide --name, --picture or both")
    if os.geteuid() != 0:
        raise SystemExit("Run sudo hermes-matrix-profile from your desktop account.")
    if not allowed() or not Path(PROFILE).is_socket():
        raise SystemExit("Wait for mode B and the Matrix ingress to be ready.")
    name = read_option(args.name, display_name, "display name", "--name")
    try:
        avatar = read_option(args.picture, prepare_avatar, "picture path", "--picture")
    except (OSError, KeyError, subprocess.SubprocessError):
        raise SystemExit("Cannot process the picture. Check the local account and image decoder.") from None
    try:
        bot = Path("/run/secrets/matrix_user_id").read_text().strip()
        token = Path("/run/secrets/matrix_access_token").read_text().strip()
        asyncio.run(update(PROFILE, bot, token, name, avatar))
    except (ClientError, OSError, KeyError, ValueError):
        raise SystemExit("Profile update failed. Check the Matrix ingress and credentials.") from None
    print("Matrix confirmed the profile update. Open the room in Element X to sync.")


if __name__ == "__main__":
    if sys.argv[1:2] == ["--normalize"] and len(sys.argv) == 3 and os.geteuid() != 0:
        normalize(sys.argv[2])
    else:
        main()
