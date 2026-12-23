"""Read back the actual Nix Firefox package in a fresh, offline test profile.

Automation uses the package-private binary solely to avoid requiring a host
proxy-mode supervisor inside the build sandbox. Production policies, AutoConfig
and font configuration are unchanged. Never attach to a personal browser.
"""
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import importlib.util
import io
import ssl
import select
import json
import os
from pathlib import Path
import shlex
import socket
import struct
import subprocess
import sys
import tempfile
import threading
import zipfile

manifest = json.loads(Path(sys.argv[1]).read_text())
output = Path(sys.argv[2])
package = Path(manifest["package"])
settings = json.loads(Path(manifest["settings"]).read_text())
windows_domains = manifest["windowsUserAgentDomains"]
# Browser preflight must not inherit the root-only controller/snapshot inputs.
# The desktop runs the passive check directly. The supervisor can delegate
# the same listener configuration to its private, root-only observer.
assert settings["healthSettings"] == manifest["desktopHealthSettings"]
root_health = json.loads(Path(manifest["rootHealthSettings"]).read_text())
listener_args = shlex.split(Path(manifest["listenerCheck"]).read_text(), comments=True)
assert manifest["listenerSettings"] in listener_args
if manifest["observerCommand"] is not None:
    observer_settings = Path(shlex.split(manifest["observerCommand"])[-2])
    observer = json.loads(observer_settings.read_text())
    assert observer["listenerSettings"] == manifest["listenerSettings"]
    assert observer["listeners"] in listener_args
    assert root_health["listener_check"] != manifest["listenerCheck"]
else:
    assert root_health["listener_check"] == manifest["listenerCheck"]
assert set(settings["healthSettings"]) == {"rules", "proxy-only", "chain-rules", "chain-proxy-only"}
for mode, path in settings["healthSettings"].items():
    desktop_health = json.loads(Path(path).read_text())
    mode_health = json.loads(Path(manifest["routingHealthSettings"][mode]).read_text())
    assert set(desktop_health) == {"budget_seconds", "listener_check", "expected", "socket"}
    assert desktop_health["socket"] == f'/run/user/{manifest["desktopUid"]}/mihomo/controller.sock'
    assert desktop_health["listener_check"] == manifest["listenerCheck"]
    assert mode_health["listener_check"] == root_health["listener_check"]
    for key in ("expected", "budget_seconds"):
        assert desktop_health[key] == mode_health[key], (mode, key)
isolated_settings = {name: json.loads(Path(path).read_text()) for name, path in manifest["isolatedSettings"].items()}
for isolated in isolated_settings.values():
    assert isolated["healthSettings"] == settings["healthSettings"]
assert settings["hiddenDownloads"] == isolated_settings["identity"]["downloads"]
assert Path(isolated_settings["identity"]["downloads"]).parent == Path(settings["downloads"])
assert isolated_settings["portal"]["downloads"] == settings["downloads"]
assert all("hiddenDownloads" not in isolated for isolated in isolated_settings.values())
assert manifest["prefs"]["browser.download.dir"] == settings["downloads"]
assert root_health["socket"] == "/run/mihomo-core/core/mihomo.sock"
assert root_health["snapshot_required"] is True
assert root_health["digest_file"] == "/run/proxy-mode/config-digest"
assert root_health["authorization_file"] == "/run/proxy-mode/authorized-config"
assert root_health["effective_directory"] == "/run/mihomo-core/effective"
spec = importlib.util.spec_from_file_location("guard", os.environ["FIREFOX_GUARD"])
guard = importlib.util.module_from_spec(spec)
spec.loader.exec_module(guard)

# Check the built policies and desktop entries rather than only Nix input values.
policies = json.loads((package / "lib/firefox/distribution/policies.json").read_text())["policies"]
assert policies == manifest["policies"]
assert policies["Proxy"] == dict(Mode="manual", Locked=True,
    HTTPProxy="127.0.0.1:" + str(manifest["relayPort"]),
    SSLProxy="127.0.0.1:" + str(manifest["relayPort"]),
    UseHTTPProxyForAllProtocols=True,
    Passthrough="" if settings["requireProxy"] else "127.0.0.0/8, ::1")
assert policies["DNSOverHTTPS"] == {"Enabled": False, "Locked": True}
assert policies["HttpsOnlyMode"] == "force_enabled"
u_block_id = "uBlock0@raymondhill.net"
blocked_extensions = {"*": {"installation_mode": "blocked"}}
u_block = {
    "installation_mode": "force_installed",
    "install_url": "https://addons.mozilla.org/firefox/downloads/latest/uBlock0@raymondhill.net/latest.xpi",
}
for name, expected in {
    "identity": {**blocked_extensions, u_block_id: u_block},
    "portal": blocked_extensions,
}.items():
    isolated = Path(manifest["isolatedBrowsers"][name])
    document = json.loads((isolated / "lib/firefox/distribution/policies.json").read_text())
    assert document["policies"]["ExtensionSettings"] == expected, name
    assert document["policies"]["Proxy"]["Passthrough"] == "", name
    autoconfig = (isolated / "lib/firefox/mozilla.cfg").read_text()
    assert document["policies"]["HttpsOnlyMode"] == ("disallowed" if name == "portal" else "force_enabled")
    for pref in ("dom.security.https_only_mode", "dom.security.https_only_mode_pbm"):
        assert f'lockPref("{pref}", {json.dumps(name != "portal")});' in autoconfig, name
    assert f'lockPref("browser.download.dir", {json.dumps(isolated_settings[name]["downloads"])});' in autoconfig
    assert 'lockPref("network.http.referer.XOriginPolicy", 2);' in autoconfig, name
    assert 'lockPref("network.http.referer.XOriginTrimmingPolicy", 2);' in autoconfig, name
    assert "general.useragent.override" not in autoconfig, name
    assert "privacy.resistFingerprinting.exemptedDomains" not in autoconfig, name
identity_config = (Path(manifest["isolatedBrowsers"]["identity"])
                   / "lib/firefox/mozilla.cfg").read_text()
for setting in (
    'lockPref("privacy.resistFingerprinting", true);',
    'lockPref("privacy.resistFingerprinting.letterboxing", true);',
    'lockPref("webgl.disabled", true);',
    'lockPref("media.peerconnection.enabled", false);',
    'lockPref("layout.css.font-visibility.standard", 1);',
    'lockPref("network.cookie.cookieBehavior", 5);',
    'lockPref("browser.contentblocking.category", "strict");',
    'lockPref("privacy.fingerprintingProtection", true);',
):
    assert setting in identity_config, setting
daily_values = {
    "dom.security.https_only_mode": True,
    "dom.security.https_only_mode_pbm": True,
    "privacy.resistFingerprinting": bool(windows_domains),
    "privacy.fingerprintingProtection": bool(windows_domains),
    "webgl.disabled": bool(windows_domains),
    "media.peerconnection.enabled": not windows_domains,
    "layout.css.font-visibility.standard": 1 if windows_domains else 3,
    "network.cookie.cookieBehavior": 5 if windows_domains else 4,
    "browser.contentblocking.category": "strict" if windows_domains else "standard",
}
for name, value in daily_values.items():
    assert manifest["prefs"][name] == value, (name, manifest["prefs"][name])
assert not any((p if isinstance(p, str) else p.get("appId")) in
               {"app.zen_browser.zen", "com.google.Chrome"} for p in manifest["flatpaks"])
for desktop in [manifest["desktop"], *manifest["aliases"]]:
    content = Path(desktop).read_text()
    commands = [line for line in content.splitlines() if line.startswith("Exec=")]
    assert commands and all(line.startswith("Exec=" + str(package) + "/bin/firefox ") for line in commands)
    assert "flatpak run" not in content and "--ProfileManager" not in content

referer = "network.http.referer.XOriginPolicy"
trimming = "network.http.referer.XOriginTrimmingPolicy"
assert manifest["prefs"][referer] == (0 if manifest["expectVideoCompat"] else 2)
assert manifest["prefs"][trimming] == 2
for name in ("text/html", "x-scheme-handler/http", "x-scheme-handler/https"):
    assert manifest["mime"][name] == ["firefox.desktop"]
archive_bytes = (package / "lib/firefox/browser/omni.ja").read_bytes()
# Firefox's optimized ZIP places the central directory first. Append a standard
# directory/end record for Python's ZIP reader; local-file offsets stay intact.
end = bytearray(archive_bytes[archive_bytes.rfind(b"PK\x05\x06"):])
size, offset = struct.unpack_from("<II", end, 12)
struct.pack_into("<I", end, 16, len(archive_bytes))
with zipfile.ZipFile(io.BytesIO(archive_bytes + archive_bytes[offset:offset + size] + end)) as archive:
    schema = json.loads(archive.read("modules/policies/policies-schema.json"))
    # Updating Firefox must not silently drop a top-level policy.
    assert policies.keys() <= schema["properties"].keys(), policies.keys() - schema["properties"].keys()
guard.verify_fonts(settings)

PAGE = r"""<!doctype html><meta charset=utf-8><title>Offline privacy fixture</title>
<img src="https://media.example.invalid/pixel.png" alt="">
<script>
const c=document.createElement('canvas');c.width=64;c.height=64;
const ctx=c.getContext('2d');ctx.fillStyle='rgb(17,83,149)';ctx.fillRect(0,0,64,64);
const data=ctx.getImageData(0,0,64,64).data, expected=[17,83,149,255];
window.result=JSON.stringify({changed:data.reduce((n,b,i)=>n+(b!==expected[i%4]),0),
 timezone:Intl.DateTimeFormat().resolvedOptions().timeZone,
 userAgent:navigator.userAgent, platform:navigator.platform,
 oscpu:navigator.oscpu, appVersion:navigator.appVersion,
 webRTC:typeof RTCPeerConnection,
 webgl:!!document.createElement('canvas').getContext('webgl'),
 webgpu:!!navigator.gpu, language:navigator.language, cpu:navigator.hardwareConcurrency});
</script>"""
requests = []
referers = {}
user_agents = {}


class Origin(BaseHTTPRequestHandler):
    def do_GET(self):
        url = "https://" + self.headers["Host"] + self.path
        requests.append(url)
        referers[url] = self.headers.get("Referer")
        user_agents[url] = self.headers.get("User-Agent")
        body = PAGE.encode()
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        pass


origin = ThreadingHTTPServer(('127.0.0.1', 0), Origin)
context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
context.load_cert_chain(Path(manifest['tlsDirectory']) / 'trusted.pem', Path(manifest['tlsDirectory']) / 'trusted.key')
origin.socket = context.wrap_socket(origin.socket, server_side=True)
threading.Thread(target=origin.serve_forever, daemon=True).start()

class Proxy(BaseHTTPRequestHandler):
    def do_CONNECT(self):
        if self.path not in fixture_targets:
            self.send_error(502)
            return
        with socket.create_connection(origin.server_address, timeout=5) as peer:
            self.send_response(200)
            self.end_headers()
            while True:
                ready, _, _ = select.select([self.connection, peer], [], [], 10)
                if not ready:
                    return
                for source in ready:
                    data = source.recv(65536)
                    if not data:
                        return
                    (peer if source is self.connection else self.connection).sendall(data)
    def do_GET(self):
        requests.append('PLAINTEXT:' + self.path)
        self.send_error(502)
    def log_message(self, *args):
        pass


spec = importlib.util.spec_from_file_location("driver", manifest["driver"])
driver = importlib.util.module_from_spec(spec)
spec.loader.exec_module(driver)
Marionette = driver.Marionette


fixture_targets = {name + ":443" for name in ["privacy-fixture.invalid", "media.example.invalid", *windows_domains]}
server = ThreadingHTTPServer(("127.0.0.1", manifest["relayPort"]), Proxy)
threading.Thread(target=server.serve_forever, daemon=True).start()
record = dict(package=str(package), headless=True, echHandshakeTested=False)
with tempfile.TemporaryDirectory() as work:
    profile = Path(work) / "profile"
    profile.mkdir(mode=0o700)
    subprocess.run([manifest['certutil'], '-N', '--empty-password', '-d', 'sql:' + str(profile)], check=True)
    subprocess.run([manifest['certutil'], '-A', '-n', 'fixture', '-t', 'C,,', '-d', 'sql:' + str(profile),
                    '-i', str(Path(manifest['tlsDirectory']) / 'ca.pem')], check=True)
    # Home Manager pins MOZ_APP_DATA to the real home. Relocate only that
    # directory in a temporary copy of the library wrapper; the executed Nix
    # runtime and all policies/AutoConfig remain the production artifacts.
    launcher = driver.isolated_launcher(package, settings, work)
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    # Hostile user.js values must not defeat package locks, even in a new profile.
    user = {
        "marionette.port": port, "marionette.prefs.recommended": False,
        "remote.prefs.recommended": False, "browser.startup.homepage": "about:blank",
        "privacy.resistFingerprinting": True, "network.trr.mode": 3,
        "network.proxy.type": 0, "network.proxy.http_port": 9,
        "media.peerconnection.enabled": False, "webgl.disabled": True,
    }
    (profile / "user.js").write_text("\n".join(
        "user_pref(" + json.dumps(k) + ", " + json.dumps(v) + ");" for k, v in user.items()))
    client = None
    with (output / "firefox.log").open("w") as log:
        browser = subprocess.Popen([
            str(launcher), "--headless", "--no-remote", "--profile", str(profile),
            "--marionette", "--remote-allow-system-access", "about:blank"],
            env={**guard.environment(settings), "MOZ_REMOTE_ALLOW_SYSTEM_ACCESS": "1"},
            stdout=log, stderr=log)
        try:
            client = Marionette(browser, port)
            client.call("WebDriver:NewSession", {"capabilities": {"alwaysMatch": {"acceptInsecureCerts": False}}})
            client.call("Marionette:SetContext", {"value": "chrome"})
            expected = dict(manifest["prefs"], **{
                "network.proxy.type": 1, "network.proxy.http": "127.0.0.1",
                "network.proxy.http_port": manifest["relayPort"],
                "network.proxy.ssl": "127.0.0.1", "network.proxy.ssl_port": manifest["relayPort"],
            })
            record["preferences"] = client.execute("""
const prefs={};
for(const name of """ + json.dumps(list(expected)) + """) {
 const t=Services.prefs.getPrefType(name);
 const value=t===128?Services.prefs.getBoolPref(name):t===64?Services.prefs.getIntPref(name):
             t===32?Services.prefs.getStringPref(name):null;
 prefs[name]={value,locked:Services.prefs.prefIsLocked(name)};
}
return prefs;
""")
            for name, value in expected.items():
                assert record["preferences"][name] == {"value": value, "locked": True}, name
            guard.verify_running_generation(profile, package / "bin/.firefox-unchecked")
            record["activePolicies"] = client.execute("return Object.keys(Services.policies.getActivePolicies());")
            assert set(policies) <= set(record["activePolicies"]), set(policies) - set(record["activePolicies"])
            client.call("Marionette:SetContext", {"value": "content"})
            page = "https://privacy-fixture.invalid/watch?video=fixture"
            client.call("WebDriver:Navigate", {"url": page})
            record["web"] = client.execute("return JSON.parse(window.result);")
            if windows_domains:
                assert record["web"]["changed"] > 0, record["web"]
                assert record["web"]["webRTC"] == "undefined"
                assert record["preferences"]["webgl.disabled"] == {"value": True, "locked": True}
            else:
                assert record["web"]["changed"] == 0, record["web"]
                assert record["web"]["webRTC"] == "function"
                assert record["preferences"]["webgl.disabled"] == {"value": False, "locked": True}
            assert not record["web"]["webgpu"]
            assert page in requests, requests
            assert record["web"]["userAgent"] == user_agents[page]
            assert "Linux" in record["web"]["userAgent"] and record["web"]["platform"] == "Linux x86_64"
            media = "https://media.example.invalid/pixel.png"
            assert media in referers, referers
            expect = "https://privacy-fixture.invalid/" if manifest["expectVideoCompat"] else None
            assert referers[media] == expect, referers
            if windows_domains:
                for domain in windows_domains:
                    url = f"https://{domain}/ua"
                    client.call("WebDriver:Navigate", {"url": url})
                    actual = client.execute("return JSON.parse(window.result);")
                    assert actual["userAgent"] == user_agents[url] == expected["general.useragent.override"]
                    assert actual["platform"] == "Win32"
                    assert actual["oscpu"] == "Windows NT 10.0; Win64; x64"
                    assert actual["appVersion"] == "5.0 (Windows)"
                    record["windowsUa"] = actual
                url = "https://privacy-fixture.invalid/return"
                client.call("WebDriver:Navigate", {"url": url})
                actual = client.execute("return JSON.parse(window.result);")
                assert actual["userAgent"] == user_agents[url] == record["web"]["userAgent"]
                assert actual["platform"] == "Linux x86_64"
                assert actual["changed"] > 0
            assert not any(url.startswith('PLAINTEXT:') for url in requests), requests
            # The daily profile upgrades HTTP; portal access has its own entry.
            client.call("WebDriver:Navigate", {"url": "http://privacy-fixture.invalid/"})
            assert not any(url.startswith('PLAINTEXT:') for url in requests), requests
            # A failed relay blocks remote browsing. Only the daily host-network
            # profile can still load its literal loopback recovery page.
            server.shutdown()
            server.server_close()
            try:
                client.call("WebDriver:Navigate", {"url": "https://privacy-fixture.invalid/must-use-relay"})
                raise RuntimeError("remote navigation succeeded without a relay")
            except AssertionError as error:
                assert "proxyConnectFailure" in str(error), str(error)
            direct_hits = []
            class Direct(BaseHTTPRequestHandler):
                def do_GET(self):
                    direct_hits.append(self.path)
                    self.send_response(200)
                    self.send_header("Content-Length", "0")
                    self.end_headers()
            direct = ThreadingHTTPServer(("127.0.0.1", 0), Direct)
            threading.Thread(target=direct.serve_forever, daemon=True).start()
            try:
                local_url = "http://127.0.0.1:" + str(direct.server_port) + "/recovery"
                if settings["requireProxy"]:
                    try:
                        client.call("WebDriver:Navigate", {"url": local_url})
                        raise RuntimeError("strict browser connected directly")
                    except AssertionError as error:
                        assert "proxyConnectFailure" in str(error), str(error)
                    assert not direct_hits, direct_hits
                else:
                    client.call("WebDriver:Navigate", {"url": local_url})
                    assert "/recovery" in direct_hits, direct_hits
                record["failClosed"] = True
            finally:
                direct.shutdown()
                direct.server_close()
            record["ok"] = True
        finally:
            if client:
                client.socket.close()
            if browser.poll() is None:
                browser.terminate()
                try:
                    browser.wait(timeout=8)
                except subprocess.TimeoutExpired:
                    browser.kill()
                    browser.wait(timeout=3)
            server.server_close()
            (output / "runtime.json").write_text(json.dumps(record, indent=2) + "\n")
            if not record.get("ok"):
                log.flush()
                print((output / "firefox.log").read_text()[-6000:], flush=True)
print("Native Firefox policy locks, privacy APIs, fonts and relay path passed")
