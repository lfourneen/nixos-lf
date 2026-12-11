"""Check hotspot channel selection, profiles and the private request contract."""
import json
from pathlib import Path
import runpy
import sys
import tempfile
from types import SimpleNamespace
from unittest.mock import patch

tool = runpy.run_path(sys.argv[1])
HotspotError = tool["HotspotError"]
channels = (
    "Band 1:\n\t* 2437 MHz [6]\n\t* 2462 MHz [11]\n"
    "Band 2:\n\t* 5260 MHz [52]\n\t  Radar detection\n"
    "\t* 5765 MHz [153]\n\t* 5785 MHz [157]\n\t  No IR\n"
)
choose_channel = tool["hotspot_channel"]
assert choose_channel(channels, "Not connected.\n") == ("bg", 6)
assert choose_channel(channels, "\tfreq: 5765\n") == ("a", 153)
for freq in (5260, 5785, 5975):
    try:
        choose_channel(channels, f"\tfreq: {freq}\n")
    except HotspotError as error:
        assert str(error) == "channel_conflict"
    else:
        raise AssertionError("An associated station must never be moved to another channel")

cfg = {"interface": "ap0", "radio": "wlan0", "address": "10.42.0.1", "prefix": 24}
device = "/org/freedesktop/NetworkManager/Devices/1"
profile_path = "/org/freedesktop/NetworkManager/Settings/2"
first_path = "/org/freedesktop/NetworkManager/Settings/1"
active_path = "/org/freedesktop/NetworkManager/ActiveConnection/3"
assert tool["reply_paths"](f"([objectpath '{first_path}', '{profile_path}'],)") == [first_path, profile_path]
profiles = {profile_path: {"uuid": "ap-profile", "ssid": "Private hotspot"}}
calls = []
active_profile = "/"


def hotspot_call(path, interface, method, arguments="()", **kwargs):
    calls.append((method, path, arguments))
    if method == "ActivateConnection":
        return f"(objectpath '{active_path}',)"
    if '"ActiveConnection"' in arguments:
        return f"(<objectpath '{'/' if active_profile == '/' else active_path}'>,)"
    if '"Connection"' in arguments:
        return f"(<objectpath '{active_profile}'>,)"
    if '"State"' in arguments:
        return "(<uint32 2>,)"
    return "()"


def change_hotspot(action, **values):
    return tool["change_hotspot"](
        SimpleNamespace(call=hotspot_call), cfg, "test-user", profiles, device, {"action": action, **values}
    )


password = 'test "quoted" secret'
helper = tool["change_hotspot"].__globals__
with patch.dict(helper, {"select_hotspot_channel": lambda *args: ("a", 153)}):
    assert change_hotspot("create", ssid="Private hotspot", password=password) == "saved"
assert [call[0] for call in calls] == ["AddConnection2"]
create = calls[0][2]
assert '"interface-name": <"ap0">' in create and '"autoconnect": <false>' in create
assert '"permissions": <@as ["user:test-user:"]>' in create
assert '"mode": <"ap">' in create and '"ap-isolation": <1>' in create
assert '"method": <"manual">' in create and '"ipv6": {"method": <"disabled">}' in create
assert '"channel": <uint32 153>' in create and '"system-hotspot"' in create
assert json.dumps(password) in create and '"key-mgmt": <"wpa-psk">' in create
active_profile = profile_path
calls.clear()
with patch.dict(helper, {"nmcli": lambda *argv: password + "\n", "saved_channel": lambda cfg: None}):
    assert change_hotspot("edit", uuid="ap-profile", ssid="Renamed hotspot", password="") == "saved_restart"
update = calls[-1]
assert update[:2] == ("Update2", profile_path)
assert '"id": <"Renamed hotspot">' in update[2] and json.dumps(password) in update[2]
assert change_hotspot("stop", uuid="ap-profile") == "stopping"
assert calls[-1] == ("DeactivateConnection", tool["NM_PATH"], f'(objectpath "{active_path}",)')
active_profile = "/"
calls.clear()
with patch.dict(helper, {
    "nmcli": lambda *argv: password + "\n",
    "hotspot_readiness": lambda *args: None,
    "select_hotspot_channel": lambda *args: ("a", 153),
}):
    assert change_hotspot("start", uuid="ap-profile") == "started"
mutations = [call for call in calls if call[0] != "Get"]
assert [call[0] for call in mutations] == ["Update2", "ActivateConnection"]
assert '"channel": <uint32 153>' in mutations[0][2]
assert mutations[1][2] == f'(objectpath "{profile_path}", objectpath "{device}", objectpath "/")'
active_profile = "/org/freedesktop/NetworkManager/Settings/4"
for action, expected in (("start", "adapter_in_use"), ("stop", "profile_unavailable")):
    calls.clear()
    try:
        change_hotspot(action, uuid="ap-profile")
    except HotspotError as error:
        assert str(error) == expected
    else:
        raise AssertionError("An unrelated active profile must be left alone")
    assert all(call[0] == "Get" for call in calls)

with tempfile.TemporaryDirectory() as directory:
    request = Path(directory) / "request.json"
    data = {"action": "create", "ssid": "Test", "password": password}
    request.write_text(json.dumps(data))
    request.chmod(0o644)
    try:
        tool["take_request"](request)
    except tool["NetworkError"]:
        pass
    else:
        raise AssertionError("A credential request must be private")
    request.chmod(0o600)
    assert tool["take_request"](request) == data and not request.exists()
dhcp_settings = runpy.run_path(sys.argv[2])["settings"]
settings = dhcp_settings({"address": "10.42.0.1", "subnet": "10.42.0.0/24", "interface": "ap0"})
assert settings[0] == "interface=ap0"
assert settings[1] == "dhcp-range=10.42.0.2,10.42.0.65,255.255.255.0,4h"
narrow = dhcp_settings({"address": "172.16.42.2", "subnet": "172.16.42.0/30", "interface": "ap0"})
assert narrow[1] == "dhcp-range=172.16.42.1,172.16.42.1,255.255.255.252,4h"
for mode, key, pmf in (("wpa2", "wpa-psk", 1), ("mixed", "wpa-psk", 2), ("wpa3", "sae", 3)):
    settings = tool["hotspot_settings"](cfg, "test-user", "Test AP", password, "uuid", security=mode)
    assert f'"key-mgmt": <"{key}">' in settings and f'"pmf": <{pmf}>' in settings
open_settings = tool["hotspot_settings"](cfg, "test-user", "Open AP", "", "uuid", security="open")
assert '"802-11-wireless-security"' not in open_settings
assert '"ap-isolation": <1>' in open_settings
try:
    tool["validate_hotspot_password"]("a" * 64, "wpa3")
except HotspotError:
    pass
else:
    raise AssertionError("WPA3 requires a passphrase instead of a raw PSK")

station_text = """Station 02:01:02:03:04:05 (on ap0)
    signal: -52 dBm
    authorized: yes
    connected time: 42 seconds
Station 02:01:02:03:04:06 (on ap0)
    authorized: no
"""
neighbor_text = '[{"dst":"10.42.0.4","lladdr":"02:01:02:03:04:05","state":["REACHABLE"]}]'
with patch("subprocess.run", side_effect=[SimpleNamespace(stdout=station_text), SimpleNamespace(stdout=neighbor_text)]):
    clients = tool["connected_clients"]({**cfg, "iw": "/iw"})
assert clients == [{"mac": "02:01:02:03:04:05", "addresses": ["10.42.0.4"], "signal": -52, "connected_seconds": 42}]

controls = runpy.run_path(sys.argv[3])
validate = controls["validate_policy"]
policy = {**controls["DEFAULT"], "max_clients": 3.0, "allowed": ["02:AA:00:00:00:01"], "allow_only": True}
accepted = validate(policy)
assert accepted["max_clients"] == 3 and type(accepted["max_clients"]) is int
assert accepted["allowed"] == ["02:aa:00:00:00:01"]
rule_text = controls["render_rules"]("ap0", accepted)
assert 'device "ap0"' in rule_text and "size 3" in rule_text and "ether saddr != @allowed drop" in rule_text
for invalid in ({**policy, "allowed": ["02:00:00:00:00:01; drop"]}, {**policy, "max_clients": 2.5}):
    try:
        validate(invalid)
    except controls["ControlError"]:
        pass
    else:
        raise AssertionError("The controller must reject invalid MACs and limits")

print("Hotspot security modes, credentials, client observations and policy validation verified.")
