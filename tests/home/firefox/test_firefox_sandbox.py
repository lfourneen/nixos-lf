"""Exercise the production namespace/portal policy with a real Wayland Firefox."""
from contextlib import contextmanager
import hashlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import importlib.util
import json
import os
from pathlib import Path
import socket
from socketserver import BaseRequestHandler, UnixStreamServer
import subprocess
import sys
import threading
import time


def module(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    value = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(value)
    return value


manifest = json.loads(Path("/etc/firefox-sandbox-test.json").read_text())
settings = json.loads(Path(manifest["settings"]).read_text())
identity_settings = json.loads(Path(manifest["identitySettings"]).read_text())


def publish(mode, variant=None):
    root = Path('/run')
    policy = root / 'proxy-mode'
    policy.mkdir(exist_ok=True)
    boot = '01234567-89ab-cdef-0123-456789abcdef'
    (policy / 'boot-id').write_text(boot)
    previous = policy / 'state.json'
    version = (json.loads(previous.read_text())['policy_version'] if previous.exists() else 0) + 1
    phase = 'proxy' if mode in ('rules', 'proxy-only') else 'direct' if mode == 'auto' else mode
    if mode == 'auto':
        (policy / 'intent').unlink(missing_ok=True)
    else:
        (policy / 'intent').write_text('direct' if phase == 'direct' else 'proxy')
    now = time.clock_gettime(time.CLOCK_BOOTTIME)
    common = dict(policy_version=version, mode=phase, monotonic_seconds=now)
    state = dict(common)
    records = {'proxy-mode/heartbeat.json': dict(common, monotonic_seconds=now - 1000 if variant == 'stale' else now),
               'netsec/state.json': dict(result='ok', version=version, boot_id=boot, monotonic_seconds=now),
               'dns-upstream/state.json': dict(common, mode='proxy' if phase == 'proxy' else 'offline'),
               'dns-policy/state.json': dict(common, status='applied'),
               'gost-relay/state.json': common}
    if phase == 'proxy':
        (policy / 'core-seen').touch()
        path = Path(manifest['routingPolicies'][mode])
        digest = hashlib.sha256(path.read_bytes()).hexdigest()
        active = policy / 'routing-active'
        active.mkdir(exist_ok=True)
        (active / 'policy.json').unlink(missing_ok=True)
        (active / 'policy.json').symlink_to(path)
        routing = dict(isolation_backend='microvm', routing_requested=mode, routing_applied=mode, routing_epoch=version,
                       routing_policy_digest=digest, routing_phase='ready',
                       egress_epoch=version, egress_requested='c' * 64 if mode == 'proxy-only' else None)
        state.update(routing, routing_schema=1, authorization_lease_seconds=60)
        records['proxy-mode/routing.json'] = dict(routing, schema=1, boot_id=boot)
        records['proxy-mode/authorization.json'] = dict(routing, boot_id=boot, policy_version=version, until=now + 60)
        expected = json.loads(Path(settings['healthSettings'][mode]).read_text())['expected']
        assert expected['managed-policy'] == digest
        records['firefox-controller.json'] = dict(expected, mode='rule',
            **{'managed-policy': '0' * 64 if variant == 'wrong' else digest})
    records['proxy-mode/state.json'] = state
    for path, content in records.items():
        destination = root / path
        destination.parent.mkdir(exist_ok=True)
        pending = destination.with_suffix('.new')
        pending.write_text(json.dumps(content))
        pending.replace(destination)


def serve():
    class Controller(BaseHTTPRequestHandler):
        def log_message(self, *_):
            pass

        def do_GET(self):
            if self.path != '/configs':
                self.send_error(404)
                return
            body = Path('/run/firefox-controller.json').read_bytes()
            self.send_response(200)
            self.send_header('Content-Length', str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    class Origin(BaseHTTPRequestHandler):
        def do_GET(self):
            query = '/eportal/index.jsp?userip=100.64.0.2&url=http://192.168.1.1/'
            if self.path == '/':
                self.send_response(302)
                self.send_header('Location', 'http://1.0.0.1' + query)
                self.end_headers()
                return
            if self.path == '/script':
                self.send_response(200)
                self.send_header('Content-Type', 'text/html')
                self.end_headers()
                self.wfile.write(f'<script>location.replace("http://8.8.4.4{query}")</script>'.encode())
                return
            if self.path != '/hello':
                self.send_error(404)
                return
            body = b'Portal download fixture\n'
            self.send_response(200)
            self.send_header('Content-Length', str(len(body)))
            self.send_header('Content-Type', 'application/octet-stream')
            self.send_header('Content-Disposition', 'attachment; filename="portal-fixture.txt"')
            self.end_headers()
            self.wfile.write(body)
            Path('/run/firefox-portal-visited').touch()

    class Login(BaseHTTPRequestHandler):
        def do_GET(self):
            entry = '/portal/entry/pc/authenticate;flowParams=undefined;from='
            if self.path == '/eportal/index.jsp?userip=100.64.0.2&url=http://192.168.1.1/':
                self.send_response(302)
                self.send_header('Location', entry)
            elif self.path == entry:
                self.send_response(200)
                self.send_header('Content-Type', 'text/html')
                self.end_headers()
                self.wfile.write(b'<title>Portal</title><script>fetch("/loaded")</script>')
                return
            elif self.path == '/loaded':
                Path('/run/firefox-portal-loaded-' + self.server.server_address[0]).touch()
                self.send_response(204)
            else:
                self.send_error(404)
                return
            self.end_headers()

    class StrictEndpoint(BaseRequestHandler):
        def handle(self):
            pass

    desktop = json.loads(Path(settings['healthSettings']['rules']).read_text())
    assert settings['proxySocket'] != identity_settings['proxySocket']
    for name, handler in ((desktop['socket'], Controller), (settings['proxySocket'], StrictEndpoint),
                          (identity_settings['proxySocket'], StrictEndpoint)):
        path = Path(name)
        path.parent.mkdir(exist_ok=True)
        server = UnixStreamServer(name, handler)
        os.chmod(path, 0o600)
        os.chown(path, manifest['uid'], 0)
        threading.Thread(target=server.serve_forever, daemon=True).start()
    for ip in ('1.0.0.1', '8.8.4.4'):
        server = ThreadingHTTPServer((ip, 80), Login)
        threading.Thread(target=server.serve_forever, daemon=True).start()
    ThreadingHTTPServer(('192.168.1.1', 80), Origin).serve_forever()


if sys.argv[1:] == ['serve']:
    serve()
    raise SystemExit(0)
if sys.argv[1:2] == ['publish']:
    publish(*sys.argv[2:])
    raise SystemExit(0)
if sys.argv[1:2] == ['remote-name']:
    if sys.argv[2] == 'identity':
        settings = identity_settings
    print(module("sandbox", settings["sandboxModule"]).remote_name(settings))
    raise SystemExit(0)

sandbox = module("sandbox", settings["sandboxModule"])
guard = module("guard", manifest["guard"])
assert settings['requireProxy'] is False
# The production daily configuration passes A preflight with the strict Unix
# endpoint absent; the subsequent real Wayland launch exercises its mounts.
without_relay = dict(settings, proxySocket="/run/fixture-absent.sock")
assert not Path(without_relay['proxySocket']).exists()
assert guard.prepare(without_relay, manifest['package'] + '/bin/.firefox-unchecked',
    check=lambda **_: {'mode': 'direct', 'ready': False, 'policy_version': 1}, check_only=True) == []
sandbox.prerequisites(without_relay)
try:
    guard.prepare(dict(settings, requireProxy=True), manifest['package'] + '/bin/.firefox-unchecked',
        check=lambda **_: {'mode': 'direct', 'ready': False, 'policy_version': 1}, check_only=True)
except ValueError as error:
    assert 'healthy proxy Mode B' in str(error)
else:
    raise AssertionError('identity requirements admitted Mode A')
binary = manifest["package"] + "/bin/.firefox-unchecked"
profile = Path(settings["profile"])
profile.mkdir(parents=True, exist_ok=True)

if sys.argv[1:] and sys.argv[1] == "run":
    raise SystemExit(sandbox.run(settings, binary, sys.argv[2:]))

driver = module("driver", manifest["driver"])
tls = module("tls", manifest["tlsModule"]).start(manifest["tlsDirectory"])
private = Path.home() / "private"
private.mkdir(exist_ok=True)
(private / "secret.txt").write_text("must remain private")
identity_downloads = Path(identity_settings["downloads"])
identity_downloads.mkdir(parents=True, exist_ok=True)
(identity_downloads / "old-download.txt").write_text("existing identity download")
(identity_downloads / "other-download.txt").write_text("ungranted identity download")
host_socket = socket.socket(socket.AF_UNIX)
host_socket.bind("\0firefox-host-secret")
host_socket.listen()
with socket.socket(socket.AF_UNIX) as unconfined:
    unconfined.connect("\0firefox-host-secret")
os.environ.update(MOZ_DISABLE_CONTENT_SANDBOX="1", MOZ_REMOTE_ALLOW_SYSTEM_ACCESS="1",
                  SSH_AUTH_SOCK=str(Path(settings["runtime"]) / "agent.sock"), FONTCONFIG_FILE="/personal/fonts.conf")

# Run a parent-process payload through the actual sandbox, not a Gecko content
# sandbox. It must have no host files, raw desktop bus or abstract sockets.
probe = r'''
import ctypes, errno, json, os, pathlib, socket, subprocess
m = MANIFEST
home = pathlib.Path.home()
assert not (home / 'private/secret.txt').exists()
assert not (home / '.ssh').exists()
assert not pathlib.Path('/run/dbus/system_bus_socket').exists()
assert not pathlib.Path('/dev/input').exists()
assert not pathlib.Path('/dev/video0').exists()
assert not pathlib.Path('/dev/nvidia-modeset').exists()
assert not pathlib.Path('/sys/bus/pci').exists()
assert not pathlib.Path(os.environ['XDG_RUNTIME_DIR'], 'firefox-managed').exists()
assert not pathlib.Path(os.environ['XDG_RUNTIME_DIR'], 'doc/by-app').exists()
bundle = pathlib.Path('/etc/ssl/certs/ca-certificates.crt')
assert bundle.is_file() and not bundle.is_symlink()
assert 'BEGIN CERTIFICATE' in bundle.read_text()
assert not pathlib.Path('/etc/static').exists()
assert 'LD_PRELOAD' not in os.environ and 'SSH_AUTH_SOCK' not in os.environ
assert 'MOZ_DISABLE_CONTENT_SANDBOX' not in os.environ
assert 'MOZ_REMOTE_ALLOW_SYSTEM_ACCESS' not in os.environ
assert len(list(pathlib.Path('/proc').glob('[0-9]*'))) < 10
# This x86_64 test attempts KEYCTL_GET_KEYRING_ID on the inherited session
# keyring. A same-UID parent can normally obtain/create it; the sandbox cannot.
libc = ctypes.CDLL(None, use_errno=True)
assert libc.syscall(250, 0, -3, 1) == -1 and ctypes.get_errno() == errno.EPERM
s = socket.socket(socket.AF_UNIX)
try:
    s.connect('\0firefox-host-secret')
except PermissionError:
    pass
else:
    raise AssertionError('host abstract Unix socket was reachable')
result = subprocess.run([m['gdbus'], 'call', '--session', '--dest', 'org.freedesktop.systemd1',
    '--object-path', '/org/freedesktop/systemd1', '--method', 'org.freedesktop.systemd1.Manager.ListUnits'],
    capture_output=True, text=True)
assert result.returncode, result.stdout
assert 'AccessDenied' in result.stderr or 'ServiceUnknown' in result.stderr, result.stderr
assert subprocess.run([m['pactl'], 'info'], capture_output=True).returncode == 0
(home / 'Downloads/allowed.txt').write_text('download')
masked = home / 'Downloads/identity'
assert list(masked.iterdir()) == []
for operation in (lambda: (masked / 'old-download.txt').write_text('overwrite'),
                  lambda: masked.rename(masked.with_name('moved-identity'))):
    try:
        operation()
    except OSError as error:
        assert error.errno in (errno.EROFS, errno.EBUSY, errno.EACCES, errno.EPERM), error
    else:
        raise AssertionError('the daily browser could modify the identity mount')
(home / 'Downloads/identity-link').symlink_to(masked / 'old-download.txt')
assert not (home / 'Downloads/identity-link').exists()
(home / 'Downloads/secret-link').symlink_to(home / 'private/secret.txt')
assert not (home / 'Downloads/secret-link').exists()
(home / '.cache/allowed.txt').write_text('cache')
print('Parent filesystem, devices, bus, abstract sockets and audio verified', flush=True)
'''.replace("MANIFEST", repr(manifest))
(profile / "probe.py").write_text(probe)
subprocess.run([manifest["gdbus"], "call", "--session", "--dest", "org.freedesktop.systemd1",
    "--object-path", "/org/freedesktop/systemd1", "--method", "org.freedesktop.systemd1.Manager.ListUnits"],
    check=True, capture_output=True)
assert sandbox.run(settings, binary, [manifest["python"], "-I", str(profile / "probe.py")]) == 0
assert Path(settings["downloads"], "allowed.txt").read_text() == "download"
assert Path(settings["cache"], "allowed.txt").read_text() == "cache"

with socket.socket() as listener:
    listener.bind(("127.0.0.1", 0))
    port = listener.getsockname()[1]
(profile / "user.js").write_text('\n'.join(
    "user_pref(" + json.dumps(k) + ", " + json.dumps(v) + ");" for k, v in {
        "marionette.port": port, "marionette.prefs.recommended": False,
        "remote.prefs.recommended": False, "browser.startup.homepage": "about:blank",
    }.items()))
command = [manifest["python"], __file__, "run", manifest["env"],
           "MOZ_REMOTE_ALLOW_SYSTEM_ACCESS=1", binary, "--profile", str(profile),
           "--marionette", "--remote-allow-system-access", "about:blank"]
process = subprocess.Popen(command)
client = None
try:
    client = driver.Marionette(process, port)
    client.call("WebDriver:NewSession", {"capabilities": {"alwaysMatch": {"acceptInsecureCerts": False}}})
    client.call("WebDriver:SetTimeouts", {"pageLoad": 15000})
    client.call("WebDriver:Navigate", {"url": "https://trusted.sandbox.fixture.test/"})
    assert client.execute("return document.body.innerText;") == "Firefox system trust fixture"
    for host in ("untrusted.sandbox.fixture.test", "wrong.sandbox.fixture.test", "expired.sandbox.fixture.test"):
        try:
            client.call("WebDriver:Navigate", {"url": "https://" + host + "/"})
        except AssertionError as error:
            assert error.args[0]["error"] == "insecure certificate", error
        else:
            raise AssertionError("invalid certificate was accepted: " + host)
    for host in ('plaintext.sandbox.fixture.test', 'truncated.sandbox.fixture.test'):
        try:
            client.call("WebDriver:Navigate", {"url":"https://"+host+"/"})
        except AssertionError:
            pass
        else:
            raise AssertionError('TLS stripping/truncation was accepted: ' + host)
    client.call("WebDriver:Navigate", {"url": "about:blank"})
    client.call("Marionette:SetContext", {"value": "chrome"})
    actual = client.call("WebDriver:ExecuteAsyncScript", {"script": """
const done = arguments[arguments.length - 1];
IOUtils.exists(arguments[0]).then(privateFile => done({private: privateFile,
        picker: Services.prefs.getIntPref('widget.use-xdg-desktop-portal.file-picker'),
        sandbox: Services.prefs.getIntPref('security.sandbox.content.level')}));
""", "args": [str(private / "secret.txt")], "newSandbox": True})["value"]
    assert actual["private"] is False and actual["picker"] == 1 and actual["sandbox"] > 0, actual
    result = client.call("WebDriver:ExecuteAsyncScript", {"script": """
const done = arguments[arguments.length - 1];
const picker = Cc['@mozilla.org/filepicker;1'].createInstance(Ci.nsIFilePicker);
picker.init(Services.wm.getMostRecentWindow('navigator:browser').browsingContext,
            'Choose a file', Ci.nsIFilePicker.modeOpen);
picker.open(result => done({result, path: picker.file && picker.file.path}));
""", "args": [], "newSandbox": True})["value"]
    assert result["result"] == 0 and result["path"].startswith(str(Path(settings["runtime"]) / "doc") + "/"), result
    request = json.loads((Path.home() / "portal-request.json").read_text())
    assert request[1] == sandbox.APP_ID, request
    contents = client.call("WebDriver:ExecuteAsyncScript", {"script":
        "const done = arguments[arguments.length - 1]; IOUtils.readUTF8(" +
        json.dumps(result["path"]) + ").then(done);", "args": [], "newSandbox": True})["value"]
    assert contents == "existing identity download"
    assert client.call("WebDriver:ExecuteAsyncScript", {"script": """
const done = arguments[arguments.length - 1];
Promise.all(arguments[0].map(path => IOUtils.exists(path))).then(done);
""", "args": [[str(identity_downloads / name) for name in ("old-download.txt", "other-download.txt")]],
        "newSandbox": True})["value"] == [False, False]
    identity_probe = """
from pathlib import Path
import subprocess
import sys
downloads, daily_file, daily_grant = map(Path, sys.argv[1:4])
pactl, gdbus, host_id = sys.argv[4:]
assert (downloads / "old-download.txt").read_text() == "existing identity download"
assert (downloads / "other-download.txt").read_text() == "ungranted identity download"
assert not daily_file.exists()
assert not daily_grant.exists()
(downloads / "new-download.txt").write_text("new identity download")
value = Path('/etc/machine-id').read_text().strip()
assert len(value) == 32 and value != host_id
subprocess.run([pactl, 'info'], capture_output=True, check=True)
subprocess.run([gdbus, 'call', '--session', '--dest', 'org.freedesktop.portal.Desktop',
    '--object-path', '/org/freedesktop/portal/desktop', '--method',
    'org.freedesktop.DBus.Properties.Get', 'org.freedesktop.portal.FileChooser', 'version'],
    capture_output=True, check=True)
"""
    identity_binary = manifest["identityPackage"] + "/bin/.firefox-unchecked"
    assert sandbox.run(identity_settings, identity_binary,
        [manifest["python"], "-I", "-c", identity_probe, str(identity_downloads),
         str(Path(settings["downloads"]) / "allowed.txt"), result["path"], manifest["pactl"],
         manifest["gdbus"], Path("/etc/machine-id").read_text().strip()]) == 0
    assert (identity_downloads / "old-download.txt").read_text() == "existing identity download"
    assert (identity_downloads / "new-download.txt").read_text() == "new identity download"
    assert Path(settings["downloads"], "allowed.txt").read_text() == "download"
    print("Daily and identity downloads, legacy data and per-application portal grant verified", flush=True)
    assert sandbox.check_generation(settings, binary)
    try:
        sandbox.check_generation(settings, "/other-generation/bin/.firefox-unchecked")
    except ValueError as error:
        assert "close the existing Firefox" in str(error)
    else:
        raise AssertionError("old package reuse was accepted")
    # A second confined process must reach the existing window through the
    # filtered bus despite distinct PID/mount/Landlock namespaces.
    opened = subprocess.run([manifest["python"], __file__, "run", binary, "--profile", str(profile),
                             "--new-tab", "about:robots"], timeout=25)
    assert opened.returncode == 0
    deadline = time.monotonic() + 10
    while not client.execute("return [...Services.wm.getMostRecentWindow('navigator:browser').gBrowser.browsers].some(b => b.currentURI.spec == 'about:robots');"):
        assert time.monotonic() < deadline, "URL did not reach the existing browser"
        time.sleep(.2)
    client.call("Marionette:Quit", {"flags": ["eForceQuit"]})
    assert process.wait(timeout=15) == 0
finally:
    if client:
        client.socket.close()
    if process.poll() is None:
        process.terminate()
        process.wait(timeout=10)
assert not sandbox.check_generation(settings, binary)
# The namespace PID in a stale Firefox lock must not prevent a clean restart.
restarted = subprocess.Popen(command)
try:
    client = driver.Marionette(restarted, port)
    client.call("WebDriver:NewSession")
    client.call("Marionette:Quit", {"flags": ["eForceQuit"]})
    assert restarted.wait(timeout=15) == 0
finally:
    if restarted.poll() is None:
        restarted.terminate()
        restarted.wait(timeout=10)

original_session = sandbox.session


@contextmanager
def broken_proxy(settings):
    with original_session(settings) as value:
        value[3].terminate()
        value[3].wait(timeout=5)
        yield value


sandbox.session = broken_proxy
try:
    sandbox.run(settings, binary, [manifest["python"], "-c", "import time; time.sleep(30)"])
except ValueError as error:
    assert "filtered desktop bus exited" in str(error), error
else:
    raise AssertionError("the browser survived a failed bus proxy")
assert not list(Path(settings["runtime"], "firefox-managed").glob("*/generation.json"))
print("Real Wayland Firefox: portal grant, URL reuse, generation rejection and restart passed", flush=True)
