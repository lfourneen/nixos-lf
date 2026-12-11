"""Create and control protected hotspots on the system's guest interface."""
import argparse
import ctypes as C
from ipaddress import IPv4Address, IPv4Network
from getpass import GetPassWarning, getpass
import json
import os
from pathlib import Path
import pwd
import re
import shutil
import socket
import stat
import subprocess
import sys
import time
from uuid import uuid4
from warnings import catch_warnings, simplefilter

NM = "org.freedesktop.NetworkManager"
NM_PATH = "/org/freedesktop/NetworkManager"
DEVICE_PATH = re.compile(NM_PATH + r"/Devices/[0-9]+")
SETTINGS_PATH = NM_PATH + "/Settings"
HOTSPOT_ORIGIN = "org.freedesktop.NetworkManager.origin"
HOTSPOT_TAG = "system-hotspot"
HOTSPOT_GATEWAY = "hotspot-gateway.service"
SECURITY_MODES = {"wpa2": ("wpa-psk", 1), "mixed": ("wpa-psk", 2), "wpa3": ("sae", 3), "open": None}
CLIENT_CONTROL = Path("/run/hotspot-client-control.sock")
NETWORK_CONFIG = Path("/etc/hotspot/network.json")
SYS_NET = Path("/sys/class/net")
IFNAME = re.compile(r"[a-zA-Z0-9_.-]{1,15}")
TO_DISK = 0x1
BLOCK_AUTOCONNECT = 0x20
NO_REAPPLY = 0x40
SYSTEM_BUS = 1
INTERACTIVE_AUTHORIZATION = 1 << 1


class NetworkError(Exception):
    pass


class HotspotError(Exception):
    pass


class GError(C.Structure):
    _fields_ = [("domain", C.c_uint), ("code", C.c_int), ("message", C.c_char_p)]


class NetworkManager:
    def __init__(self):
        # libnm already depends on libgio. The Nix nmcli binary can live outside
        # the system's dynamic library search path.
        binary = shutil.which("nmcli")
        if not binary:
            raise NetworkError("NetworkManager client is unavailable.")
        bundled = Path(binary).resolve().parent.parent / "lib/libnm.so.0"
        self.lib = C.CDLL(str(bundled) if bundled.is_file() else "libnm.so.0")
        pointer, string, integer = C.c_void_p, C.c_char_p, C.c_int
        self.bind("g_bus_get_sync", pointer, integer, pointer, pointer)
        self.bind("g_variant_parse", pointer, pointer, string, pointer, pointer, pointer)
        self.bind("g_variant_take_ref", pointer, pointer)
        self.bind("g_variant_print", pointer, pointer, integer)
        self.bind("g_variant_unref", None, pointer)
        self.bind("g_variant_get_child_value", pointer, pointer, C.c_size_t)
        self.bind("g_dbus_connection_call_sync", pointer, pointer, string, string, string, string,
                  pointer, pointer, integer, integer, pointer, pointer)
        self.bind("g_object_unref", None, pointer)
        self.bind("nm_simple_connection_new_from_dbus", pointer, pointer, pointer)
        self.bind("nm_connection_get_uuid", string, pointer)
        self.bind("nm_connection_get_interface_name", string, pointer)
        self.bind("nm_connection_get_setting_by_name", pointer, pointer, string)
        self.bind("nm_connection_get_setting_wireless", pointer, pointer)
        self.bind("nm_connection_get_setting_connection", pointer, pointer)
        self.bind("nm_setting_user_get_data", string, pointer, string)
        self.bind("nm_setting_wireless_get_mode", string, pointer)
        self.bind("nm_setting_wireless_get_ssid", pointer, pointer)
        self.bind("nm_setting_wireless_security_get_key_mgmt", string, pointer)
        self.bind("nm_setting_wireless_security_get_pmf", integer, pointer)
        self.bind("g_bytes_get_data", pointer, pointer, C.POINTER(C.c_size_t))
        self.bind("nm_setting_connection_get_num_permissions", C.c_uint, pointer)
        self.bind("nm_setting_connection_permissions_user_allowed", integer, pointer, string)
        self.bind("g_error_free", None, pointer)
        self.bind("g_free", None, pointer)
        self.bus = self.checked(self.lib.g_bus_get_sync, SYSTEM_BUS, None)

    def bind(self, name, result, *args):
        function = getattr(self.lib, name)
        function.restype = result
        function.argtypes = args

    def checked(self, function, *args):
        error = C.POINTER(GError)()
        answer = function(*args, C.byref(error))
        if not answer:
            if not error:
                raise NetworkError("NetworkManager did not respond.")
            detail = error.contents.message.decode(errors="replace")
            self.lib.g_error_free(error)
            raise NetworkError(detail)
        return answer

    def call(self, path, interface, method, arguments="()", timeout=3000, decode=None):
        # GVariant strings stay in this process and on the system bus.
        params = self.lib.g_variant_take_ref(self.checked(
            self.lib.g_variant_parse, None, arguments.encode(), None, None
        ))
        try:
            reply = self.checked(
                self.lib.g_dbus_connection_call_sync, self.bus, NM.encode(), path.encode(),
                interface.encode(), method.encode(), params, None, INTERACTIVE_AUTHORIZATION, timeout, None
            )
            try:
                if decode is not None:
                    return decode(reply)
                printed = self.lib.g_variant_print(reply, True)
                try:
                    return C.string_at(printed).decode()
                finally:
                    self.lib.g_free(printed)
            finally:
                self.lib.g_variant_unref(reply)
        finally:
            self.lib.g_variant_unref(params)

    def hotspot_profile(self, path, interface, user):
        def decode(reply):
            settings = self.lib.g_variant_get_child_value(reply, 0)
            try:
                return self.checked(self.lib.nm_simple_connection_new_from_dbus, settings)
            finally:
                self.lib.g_variant_unref(settings)

        profile = self.call(path, NM + ".Settings.Connection", "GetSettings", decode=decode)
        try:
            if self.lib.nm_connection_get_interface_name(profile) != interface.encode():
                return None
            wifi = self.lib.nm_connection_get_setting_wireless(profile)
            metadata = self.lib.nm_connection_get_setting_by_name(profile, b"user")
            owner = self.lib.nm_connection_get_setting_connection(profile)
            if not (wifi and metadata and owner and self.lib.nm_setting_wireless_get_mode(wifi) == b"ap"
                    and self.lib.nm_setting_user_get_data(metadata, HOTSPOT_ORIGIN.encode()) == HOTSPOT_TAG.encode()
                    and self.lib.nm_setting_connection_get_num_permissions(owner) == 1
                    and self.lib.nm_setting_connection_permissions_user_allowed(owner, user.encode())):
                return None
            name = self.lib.nm_setting_wireless_get_ssid(wifi)
            if name is None:
                return None
            size = C.c_size_t()
            raw = self.lib.g_bytes_get_data(name, C.byref(size))
            ssid = C.string_at(raw, size.value).decode(errors="replace")
            security = self.lib.nm_connection_get_setting_by_name(profile, b"802-11-wireless-security")
            if security:
                key = self.lib.nm_setting_wireless_security_get_key_mgmt(security)
                pmf = self.lib.nm_setting_wireless_security_get_pmf(security)
                mode = "wpa3" if key == b"sae" else (
                    ("wpa2" if pmf == 1 else "mixed") if key == b"wpa-psk" else "unsupported"
                )
            else:
                mode = "open"
            return {"uuid": self.lib.nm_connection_get_uuid(profile).decode(), "ssid": ssid, "security": mode}
        finally:
            self.lib.g_object_unref(profile)


def quoted(value):
    return json.dumps(value, ensure_ascii=False)


def object_path(value):
    return f"objectpath {quoted(value)}"


def nmcli(*args):
    output = subprocess.run(["nmcli", *args], capture_output=True, text=True, timeout=3,
                            env={**os.environ, "LC_ALL": "C"})
    if output.returncode != 0:
        raise NetworkError("Could not read NetworkManager settings.")
    return output.stdout


def wait_for_connection(bus, active):
    deadline = time.monotonic() + 28
    while time.monotonic() < deadline:
        result = bus.call(active, "org.freedesktop.DBus.Properties", "Get",
                          f'("{NM}.Connection.Active", "State")')
        value = re.fullmatch(r"\(<uint32 ([0-9]+)>,\)", result)
        if not value:
            break
        state = int(value[1])
        if state == 2:
            return
        if state >= 3:
            break
        time.sleep(0.25)
    raise NetworkError("The hotspot did not activate.")


def reply_paths(reply):
    # GVariant prints the type only once for an array of object paths.
    return re.findall(r"'(/[a-zA-Z0-9_/]*)'", reply)


def managed_hotspot():
    try:
        cfg = json.loads(NETWORK_CONFIG.read_text())
        if cfg.get("enabled") is not True:
            return None
        iface, radio = cfg["interface"], cfg["radio"]
        if (not IFNAME.fullmatch(iface) or not IFNAME.fullmatch(radio)
                or iface in (radio, cfg["uplink"], "lo", ".", "..") or radio in ("lo", ".", "..")
                or not Path(cfg["iw"]).is_absolute()):
            return None
        subnet = IPv4Network(cfg["subnet"])
        gateway = IPv4Address(cfg["address"])
        if subnet.prefixlen > 30 or gateway not in subnet or gateway in (subnet.network_address, subnet.broadcast_address):
            return None
        return {**cfg, "prefix": subnet.prefixlen}
    except (OSError, ValueError, KeyError, AttributeError, TypeError):
        return None


def hotspot_settings(cfg, user, ssid, password, uuid, channel=None, security="mixed"):
    data = ", ".join(str(byte) for byte in ssid.encode())
    band = f', "band": <{quoted(channel[0])}>, "channel": <uint32 {channel[1]}>' if channel else ""
    protection = ""
    if security != "open":
        key, pmf = SECURITY_MODES[security]
        protection = f""" "802-11-wireless-security": {{"key-mgmt": <{quoted(key)}>, "psk": <{quoted(password)}>,
            "psk-flags": <uint32 0>, "pmf": <{pmf}>,
            "proto": <["rsn"]>, "pairwise": <["ccmp"]>, "group": <["ccmp"]>}},"""
    return f'''@a{{sa{{sv}}}} {{
        "connection": {{"id": <{quoted(ssid)}>, "type": <"802-11-wireless">, "uuid": <{quoted(uuid)}>,
            "interface-name": <{quoted(cfg["interface"])}>, "autoconnect": <false>,
            "permissions": <@as [{quoted(f"user:{user}:")}]>}},
        "802-11-wireless": {{"ssid": <@ay [{data}]>, "mode": <"ap">,
            "assigned-mac-address": <"preserve">, "ap-isolation": <1>{band}}},
        {protection}
        "ipv4": {{"method": <"manual">, "never-default": <true>, "link-local": <2>,
            "address-data": <@aa{{sv}} [{{"address": <{quoted(cfg["address"])}>,
                "prefix": <uint32 {cfg["prefix"]}>}}]>}},
        "ipv6": {{"method": <"disabled">}},
        "user": {{"data": <@a{{ss}} {{{quoted(HOTSPOT_ORIGIN)}: {quoted(HOTSPOT_TAG)}}}>}}
    }}'''


def validate_hotspot_name(ssid):
    if (not isinstance(ssid, str) or not ssid.strip() or len(ssid.encode()) > 32
            or any(ord(char) < 32 or ord(char) == 127 for char in ssid)):
        raise HotspotError("invalid_name")


def validate_hotspot_password(password, security):
    if security == "open":
        if password not in ("", None):
            raise HotspotError("invalid_password")
        return
    if (not isinstance(password, str) or not
            (re.fullmatch(r"[ -~]{8,63}", password)
             or security in ("wpa2", "mixed") and re.fullmatch(r"[0-9a-fA-F]{64}", password))):
        raise HotspotError("invalid_password")


def saved_password(profile):
    value = nmcli("-e", "no", "-s", "-g", "802-11-wireless-security.psk",
                  "connection", "show", "uuid", profile["uuid"]).rstrip("\n")
    if not value or value == "--":
        raise HotspotError("password_missing")
    return value


def security_mode(request, fallback):
    mode = request.get("security", fallback)
    if not isinstance(mode, str) or mode not in SECURITY_MODES:
        raise HotspotError("security_unsupported")
    return mode


def hotspot_channel(channel_text, station_link):
    current = re.search(r"^\s*freq:\s*(\d+)", station_link, re.MULTILINE)
    if current:
        frequencies = [int(current[1])]
    elif station_link.strip() == "Not connected.":
        frequencies = [2437, 2412, 2462]
    else:
        raise HotspotError("channel_unavailable")

    chunks = re.split(r"(?m)^\s*\*\s+(\d+) MHz \[(\d+)\]", channel_text)
    channels = {int(frequency): (int(number), flags.lower())
                for frequency, number, flags in zip(chunks[1::3], chunks[2::3], chunks[3::3])}
    for freq in frequencies:
        number, flags = channels.get(freq, (0, "disabled"))
        if any(flag in flags for flag in ("disabled", "no ir", "radar detection")):
            continue
        if 2412 <= freq <= 2484:
            return "bg", number
        if 5000 <= freq < 5925:
            return "a", number
    raise HotspotError("channel_conflict" if current else "channel_unavailable")


def select_hotspot_channel(cfg):
    def iw(*args):
        return subprocess.run([cfg["iw"], *args], text=True, capture_output=True, check=True, timeout=3,
                              env={**os.environ, "LC_ALL": "C"}).stdout

    try:
        phy = (SYS_NET / cfg["radio"] / "phy80211").resolve(strict=True).name
        return hotspot_channel(iw("phy", phy, "channels"), iw("dev", cfg["radio"], "link"))
    except (OSError, subprocess.SubprocessError) as error:
        raise HotspotError("channel_unavailable") from error


def hotspot_profiles(bus, cfg, user):
    reply = bus.call(SETTINGS_PATH, NM + ".Settings", "ListConnections")
    profiles = {}
    for path in reply_paths(reply):
        try:
            profile = bus.hotspot_profile(path, cfg["interface"], user)
        except NetworkError:
            # NetworkManager may hide or remove a profile between the two calls.
            continue
        if profile:
            profiles[path] = profile
    return profiles


def get_property(bus, path, interface, key):
    return bus.call(path, "org.freedesktop.DBus.Properties", "Get", f'("{interface}", "{key}")')


def hotspot_device(bus, cfg):
    try:
        radio = (SYS_NET / cfg["radio"] / "phy80211").resolve(strict=True)
        ap = (SYS_NET / cfg["interface"] / "phy80211").resolve(strict=True)
        if ap != radio:
            return None
        device, = reply_paths(bus.call(NM_PATH, NM, "GetDeviceByIpIface", f'({quoted(cfg["interface"])},)'))
        if DEVICE_PATH.fullmatch(device):
            return device
    except (OSError, NetworkError, ValueError):
        pass
    return None


def active_hotspot(bus, device):
    if device is None:
        return "/", "/"
    active, = reply_paths(get_property(bus, device, NM + ".Device", "ActiveConnection"))
    if active == "/":
        return active, "/"
    profile, = reply_paths(get_property(bus, active, NM + ".Connection.Active", "Connection"))
    return active, profile


def hotspot_readiness(bus, device):
    if get_property(bus, NM_PATH, NM, "WirelessEnabled") != "(<true>,)":
        return "radio_off"
    if device is None:
        return "adapter_unavailable"
    # NM_DEVICE_STATE_DISCONNECTED is the first state available for activation.
    state = re.fullmatch(r"\(<uint32 ([0-9]+)>,\)", get_property(bus, device, NM + ".Device", "State"))
    if state is None or int(state[1]) < 30:
        return "adapter_unavailable"
    if subprocess.run(["systemctl", "is-active", "--quiet", HOTSPOT_GATEWAY],
                      capture_output=True, timeout=3).returncode != 0:
        return "gateway_unavailable"
    return None


def saved_channel(cfg):
    # Store the current compatible channel for native NetworkManager clients.
    # Saving a profile remains possible while the radio is unavailable.
    try:
        return select_hotspot_channel(cfg)
    except HotspotError:
        return None


def update_hotspot(bus, cfg, user, path, profile, ssid, password, channel=None, security=None):
    validate_hotspot_name(ssid)
    previous = profile.get("security", "mixed")
    security = security_mode({}, security or previous)
    if security == "open":
        password = ""
    elif password == "":
        if previous not in SECURITY_MODES or previous == "open":
            raise HotspotError("password_missing")
        password = saved_password(profile)
    validate_hotspot_password(password, security)
    settings = hotspot_settings(cfg, user, ssid, password, profile["uuid"], channel, security)
    flags = TO_DISK | BLOCK_AUTOCONNECT | NO_REAPPLY
    bus.call(path, NM + ".Settings.Connection", "Update2", f"({settings}, uint32 {flags}, @a{{sv}} {{}})", timeout=11000)


def change_hotspot(bus, cfg, user, profiles, device, request):
    action = request.get("action")
    if action == "create":
        ssid, password = request.get("ssid"), request.get("password")
        validate_hotspot_name(ssid)
        security = security_mode(request, "mixed")
        validate_hotspot_password(password, security)
        settings = hotspot_settings(cfg, user, ssid, password, str(uuid4()), saved_channel(cfg), security)
        flags = TO_DISK | BLOCK_AUTOCONNECT
        bus.call(SETTINGS_PATH, NM + ".Settings", "AddConnection2",
                 f"({settings}, uint32 {flags}, @a{{sv}} {{}})", timeout=11000)
        return "saved"

    path = next((path for path, profile in profiles.items() if profile["uuid"] == request.get("uuid")), None)
    if path is None:
        raise HotspotError("profile_unavailable")

    active, current = active_hotspot(bus, device)
    if action == "edit":
        security = security_mode(request, profiles[path].get("security", "mixed"))
        update_hotspot(bus, cfg, user, path, profiles[path], request.get("ssid"), request.get("password"),
                       saved_channel(cfg), security)
        return "saved_restart" if current == path else "saved"
    if action == "stop":
        if current != path:
            raise HotspotError("profile_unavailable")
        bus.call(NM_PATH, NM, "DeactivateConnection", f"({object_path(active)},)", timeout=11000)
        return "stopping"
    if action != "start":
        raise HotspotError("operation_failed")
    if active != "/":
        raise HotspotError("adapter_in_use")
    reason = hotspot_readiness(bus, device)
    if reason:
        raise HotspotError(reason)
    channel = select_hotspot_channel(cfg)
    update_hotspot(bus, cfg, user, path, profiles[path], profiles[path]["ssid"], "", channel)
    if active_hotspot(bus, device)[0] != "/":
        raise HotspotError("adapter_in_use")
    response = bus.call(NM_PATH, NM, "ActivateConnection",
                        f'({object_path(path)}, {object_path(device)}, objectpath "/")', timeout=11000)
    activation, = reply_paths(response)
    try:
        wait_for_connection(bus, activation)
    except NetworkError as error:
        try:
            bus.call(NM_PATH, NM, "DeactivateConnection", f"({object_path(activation)},)")
        except NetworkError:
            pass
        raise HotspotError("start_failed") from error
    return "started"


def take_request(path):
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd) as stream:
        info = os.fstat(stream.fileno())
        if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077:
            raise NetworkError("Could not read a private network request.")
        os.unlink(path)
        return json.load(stream)


MESSAGES = {
    "adapter_in_use": "The hotspot interface is already in use.",
    "adapter_unavailable": "The dedicated hotspot interface is unavailable.",
    "backend_missing": "Enable the system's managed hotspot configuration.",
    "channel_conflict": "The current Wi-Fi channel cannot host this hotspot. Use a permitted non-DFS 2.4 or 5 GHz channel.",
    "channel_unavailable": "A permitted hotspot channel could not be selected.",
    "gateway_unavailable": "The hotspot DHCP/DNS gateway is unavailable.",
    "invalid_name": "Enter a network name of 1–32 bytes without control characters.",
    "invalid_password": "Use 8–63 printable ASCII characters. WPA2 also accepts a 64-digit hex key.",
    "security_unsupported": "This NetworkManager hotspot does not support that security mode.",
    "client_control_unavailable": "Hotspot client controls are unavailable.",
    "invalid_client_policy": "Check the MAC entries, device limit and bandwidth limits.",
    "station_unavailable": "The device is no longer associated.",
    "disconnect_failed": "The Wi-Fi adapter could not disconnect the device.",
    "client_policy_saved": "Hotspot client access policy applied.",
    "station_disconnected": "The hotspot disconnected the device.",
    "not_authorized": "This session does not have NetworkManager permission for that hotspot action.",
    "operation_failed": "NetworkManager could not complete the hotspot operation.",
    "password_missing": "Edit the hotspot and set a new password.",
    "password_terminal": "A terminal is required to enter a hotspot password.",
    "profile_ambiguous": "Multiple hotspots have that name. Use a UUID from hotspotctl status.",
    "profile_unavailable": "The requested hotspot profile is unavailable.",
    "radio_off": "Turn on the Wi-Fi radio before starting the hotspot.",
    "saved": "Hotspot settings saved.",
    "saved_restart": "Settings saved. Stop and start this hotspot to apply them.",
    "start_failed": "The hotspot did not activate. Check adapter support and the hotspot service.",
    "started": "Hotspot started.",
    "stopping": "Hotspot stop requested.",
}


def connected_clients(cfg):
    def read(*argv):
        return subprocess.run(argv, check=True, timeout=3, capture_output=True, text=True,
                              env={**os.environ, "LC_ALL": "C"}).stdout

    try:
        stations = read(cfg["iw"], "dev", cfg["interface"], "station", "dump")
    except (OSError, subprocess.SubprocessError):
        return None

    addresses = {}
    try:
        for entry in json.loads(read("ip", "-j", "neigh", "show", "dev", cfg["interface"])):
            if entry.get("lladdr") and not {"FAILED", "INCOMPLETE"}.intersection(entry.get("state", [])):
                addresses.setdefault(entry["lladdr"].lower(), []).append(entry["dst"])
    except (OSError, subprocess.SubprocessError, ValueError, KeyError):
        pass

    rows = []
    parts = re.split(r"(?m)^Station ([a-fA-F0-9:]{17})[ \t].*\n", stations)
    for mac, details in zip(parts[1::2], parts[2::2]):
        if re.search(r"(?m)^\s*(authorized|associated):\s*no\b", details):
            continue
        mac = mac.lower()
        signal = re.search(r"(?m)^\s*signal:\s*(-?\d+)", details)
        uptime = re.search(r"(?m)^\s*connected time:\s*(\d+)", details)
        rows.append({"mac": mac, "addresses": sorted(set(addresses.get(mac, []))),
                     "signal": int(signal[1]) if signal else None,
                     "connected_seconds": int(uptime[1]) if uptime else None})
    return sorted(rows, key=lambda client: client["mac"])


def client_control(request):
    payload = json.dumps(request).encode()
    if len(payload) > 16384:
        raise HotspotError("invalid_client_policy")
    try:
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as channel:
            channel.settimeout(8)
            channel.connect(str(CLIENT_CONTROL))
            channel.sendall(payload)
            channel.shutdown(socket.SHUT_WR)
            with channel.makefile("rb") as response:
                result = json.loads(response.read(16385))
    except (OSError, ValueError) as error:
        raise HotspotError("client_control_unavailable") from error
    if not isinstance(result, dict) or result.get("error") not in (None, *MESSAGES):
        raise HotspotError("client_control_unavailable")
    return result


def show_status(bus, cfg, device, profiles):
    active, current = active_hotspot(bus, device)
    try:
        control = client_control({"action": "status"}) if CLIENT_CONTROL.exists() else {}
    except HotspotError:
        control = {}
    return {
        "configured": True,
        "security_modes": list(SECURITY_MODES),
        "can_read_password": True,
        "clients": connected_clients(cfg) if current in profiles else [],
        "client_policy": control.get("policy"),
        "profiles": sorted(profiles.values(), key=lambda profile: (profile["ssid"].casefold(), profile["uuid"])),
        "active": profiles.get(current, {}).get("uuid"),
        "reason": "adapter_in_use" if active != "/" and current not in profiles else hotspot_readiness(bus, device),
    }


def resolve_profile(profiles, target):
    matches = [profile for profile in profiles.values() if profile["uuid"] == target]
    if not matches:
        matches = [profile for profile in profiles.values() if profile["ssid"] == target]
    if len(matches) > 1:
        raise HotspotError("profile_ambiguous")
    if not matches:
        raise HotspotError("profile_unavailable")
    return matches[0]


def prompt_password(keep=False):
    try:
        # Require a terminal in interactive mode so a password cannot be echoed
        # by getpass's stdin fallback.
        with catch_warnings():
            simplefilter("error", GetPassWarning)
            prompt = "Wi-Fi password (Enter keeps the saved password) " if keep else "Wi-Fi password "
            return getpass(prompt)
    except (OSError, EOFError, GetPassWarning) as error:
        raise HotspotError("password_terminal") from error


def interactive_request(args, bus, device, profiles):
    action = args.action
    if action == "create":
        validate_hotspot_name(args.ssid)
        return {"action": action, "ssid": args.ssid, "security": args.security,
                "password": "" if args.security == "open" else prompt_password()}
    if action == "stop" and args.profile is None:
        _, path = active_hotspot(bus, device)
        profile = profiles.get(path)
        if profile is None:
            raise HotspotError("profile_unavailable")
    else:
        profile = resolve_profile(profiles, args.profile)
    request = {"action": action, "uuid": profile["uuid"]}
    if action == "edit":
        ssid = args.ssid if args.ssid is not None else profile["ssid"]
        validate_hotspot_name(ssid)
        security = args.security or profile["security"]
        security_mode({}, security)
        keep = profile["security"] not in ("open", "unsupported")
        request.update(ssid=ssid, security=security,
                       password="" if security == "open" else prompt_password(keep=keep))
    return request


def parse_args():
    parser = argparse.ArgumentParser(description="Manage protected Wi-Fi access points through NetworkManager.")
    parser.add_argument("--json", action="store_true", help="print machine-readable results")
    commands = parser.add_subparsers(dest="action", required=True)
    commands.add_parser("status", help="list saved hotspots and system readiness")
    create = commands.add_parser("create", help="save a new hotspot")
    create.add_argument("ssid")
    create.add_argument("--security", choices=SECURITY_MODES, default="mixed")
    edit = commands.add_parser("edit", help="edit the name and password of a saved hotspot")
    edit.add_argument("profile", help="hotspot name or UUID")
    edit.add_argument("--ssid", help="new network name")
    edit.add_argument("--security", choices=SECURITY_MODES)
    secret = commands.add_parser("secret", help="read one saved hotspot password")
    secret.add_argument("profile", help="hotspot name or UUID")
    commands.add_parser("clients", help="show associated hotspot devices")
    policy = commands.add_parser("client-policy", help="read or apply a hotspot access policy")
    policy.add_argument("file", nargs="?", help="JSON policy file")
    kick = commands.add_parser("disconnect", help="disconnect an associated hotspot device")
    kick.add_argument("mac")
    start = commands.add_parser("start", help="start a saved hotspot on a compatible channel")
    start.add_argument("profile", help="hotspot name or UUID")
    stop = commands.add_parser("stop", help="stop the active hotspot")
    stop.add_argument("profile", nargs="?", help="hotspot name or UUID")
    apply = commands.add_parser("apply", help="apply a private JSON request and remove the request file")
    apply.add_argument("file")
    return parser.parse_args()


def run(args):
    try:
        request = take_request(args.file) if args.action == "apply" else None
        cfg = managed_hotspot()
        if cfg is None:
            raise HotspotError("backend_missing")
        bus = NetworkManager()
        user = pwd.getpwuid(os.getuid()).pw_name
        profiles = hotspot_profiles(bus, cfg, user)
        device = hotspot_device(bus, cfg)
        if args.action == "status":
            return {"state": show_status(bus, cfg, device, profiles)}
        if args.action == "clients":
            _, current = active_hotspot(bus, device)
            return {"clients": connected_clients(cfg) if current in profiles else []}
        if args.action == "secret":
            profile = resolve_profile(profiles, args.profile)
            if profile["security"] in ("open", "unsupported"):
                raise HotspotError("password_missing")
            return {"password": saved_password(profile)}
        if args.action == "client-policy":
            if not args.file:
                return client_control({"action": "status"})
            with open(args.file, "rb") as stream:
                policy = json.loads(stream.read(16385))
            return client_control({"action": "client_policy", "policy": policy})
        if args.action == "disconnect":
            return client_control({"action": "disconnect", "mac": args.mac})
        if isinstance(request, dict) and request.get("action") in ("client_policy", "disconnect"):
            return client_control(request)
        if args.action != "apply":
            request = interactive_request(args, bus, device, profiles)
        if not isinstance(request, dict):
            raise HotspotError("operation_failed")
        return {"notice": change_hotspot(bus, cfg, user, profiles, device, request)}
    except HotspotError as error:
        return {"error": str(error)}
    except NetworkError as error:
        # Driver or auth diagnostics can contain data from the submitted profile.
        if "PermissionDenied" in str(error) or "NotAuthorized" in str(error):
            return {"error": "not_authorized"}
        return {"error": "operation_failed"}
    except (OSError, ValueError, KeyError, AttributeError, TypeError, subprocess.SubprocessError):
        return {"error": "operation_failed"}


def main():
    args = parse_args()
    result = run(args)
    if args.json:
        print(json.dumps(result))
    elif "error" in result:
        print(MESSAGES[result["error"]], file=sys.stderr)
        return 1
    elif "notice" in result:
        print(MESSAGES[result["notice"]])
    elif "password" in result:
        print(result["password"])
    elif "clients" in result or "policy" in result:
        print(json.dumps(result, indent=2))
    else:
        status = result["state"]
        if status["reason"]:
            print(MESSAGES[status["reason"]])
        for profile in status["profiles"]:
            state = "on" if profile["uuid"] == status["active"] else "off"
            print(f"{state}\t{profile['uuid']}\t{profile['security']}\t{profile['ssid']}")
        if not status["profiles"]:
            print("Create a saved hotspot with hotspotctl create SSID.")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        sys.exit(130)
