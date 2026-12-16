import importlib.util
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


spec = importlib.util.spec_from_file_location("overrides", sys.argv.pop(1))
overrides = importlib.util.module_from_spec(spec)
spec.loader.exec_module(overrides)

PROXY = "http://127.0.0.1:33332"
EXPLICIT = dict.fromkeys(("HTTP_PROXY", "HTTPS_PROXY", "http_proxy", "https_proxy"), PROXY)
EXPLICIT["NO_PROXY"] = "127.0.0.1,localhost,::1,192.168.1.1,*.local"


class FlatpakProxyTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.store = self.root / "store"
        self.record = self.root / "gcroots/flatpak-state.json"
        self.overrides = self.root / "data/flatpak/overrides"
        self.path = self.overrides / "global"
        for path in (self.store, self.record.parent, self.overrides):
            path.mkdir(parents=True)
        self.owner = os.geteuid()

    def recorded(self, environment):
        path = self.store / ("a" * 32 + "-flatpak-state.json")
        path.write_text(json.dumps({
            "version": 2,
            "overrides": {"settings": {"global": {"Environment": environment}}},
        }))
        path.chmod(0o444)
        self.record.symlink_to(path)

    def apply(self):
        overrides.reconcile(self.path, self.record, self.store, EXPLICIT, self.owner)

    def test_system_override_matches_exact_owned_values_and_preserves_other_keys(self):
        self.recorded(EXPLICIT)
        instance = self.overrides.parent
        env = dict(os.environ, XDG_DATA_HOME=str(instance.parent), FLATPAK_SYSTEM_DIR=str(instance),
                   XDG_CACHE_HOME=str(self.root / "cache"), XDG_CONFIG_HOME=str(self.root / "config"))

        def flatpak(*args):
            return subprocess.run(["flatpak", "override", *args], env=env, text=True,
                                  capture_output=True, check=True).stdout

        # --user lets the unprivileged Nix builder use the real Flatpak
        # serializer. Then inspect the same tree as a system installation.
        initial = dict(EXPLICIT, https_proxy="http://manual.invalid:8080", QT_THEME="custom")
        flatpak("--user", *(f"--env={key}={value}" for key, value in initial.items()))
        flatpak("--user", "--env=HTTP_PROXY=http://app.invalid:8080", "org.example.ProxyFixture")
        self.assertIn(f"HTTP_PROXY={PROXY}", flatpak("--system", "--show"))
        self.path.chmod(0o640)
        self.apply()
        result = flatpak("--system", "--show")
        for key in ("HTTP_PROXY", "HTTPS_PROXY", "http_proxy", "NO_PROXY"):
            self.assertNotIn(f"\n{key}=", result)
        self.assertIn("https_proxy=http://manual.invalid:8080", result)
        self.assertIn("QT_THEME=custom", result)
        self.assertEqual(self.path.stat().st_mode & 0o777, 0o640)
        self.assertIn("HTTP_PROXY=http://app.invalid:8080", flatpak("--system", "--show", "org.example.ProxyFixture"))

    def test_missing_state_keeps_manual_proxy(self):
        original = f"[Environment]\nHTTP_PROXY={PROXY}\n"
        self.path.write_text(original)
        self.apply()
        self.assertEqual(self.path.read_text(), original)

    def test_unmanaged_overrides_are_preserved(self):
        self.recorded({"GTK_THEME": "Adwaita"})
        original = f"[Environment]\nHTTP_PROXY={PROXY}\nOTHER=quoted%literal\n"
        self.path.write_text(original)
        self.apply()
        self.assertEqual(self.path.read_text(), original)


if __name__ == "__main__":
    unittest.main()
