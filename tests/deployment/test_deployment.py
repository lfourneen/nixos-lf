"""Verify local deployment with a disposable copy of the configuration."""
import os
from pathlib import Path
import shutil
import stat
import subprocess
import sys
import tempfile
import unittest


SCRIPT = Path(sys.argv.pop(1)).resolve()
PAYLOAD = (
    "flake.nix", "flake.lock", ".sops.yaml",
    "home/config/user.nix", "home/config/agent-skills/safe-delete/SKILL.md",
    "overlays/default.nix", "system/config/network/network.nix",
    "system/programs/hermes/hermes-skills/example/SKILL.md",
    "tests/network/fixture.py", "maintenance/inventory.json",
    "local-data/dns-blocklist.txt.xz", "local-data/README.md",
)
EXCLUDED = (
    "README.md", "docs/maintenance.md", "audit/TODO.md",
    "home/.git/config", "home/config/editor.swp", "overlays/.direnv/cache",
    "system/secrets/keys.txt", "system/config/backup.nix.bak",
    "tests/result-old/output", "scripts/__pycache__/tool.pyc",
)


class DeploymentTests(unittest.TestCase):
    def setUp(self):
        directory = self.enterContext(tempfile.TemporaryDirectory(prefix="nixos-deploy-"))
        self.root = Path(directory)
        self.repo = self.root / "checkout"
        self.dest = self.root / "configuration copy"
        for name in PAYLOAD + EXCLUDED:
            self.write(self.repo / name, name)
        self.script = self.repo / "scripts/push-to-dir.sh"
        shutil.copyfile(SCRIPT, self.script)

    @staticmethod
    def write(path, text):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)

    def deploy(self, dest=None, tools=None):
        return subprocess.run(
            ["bash", str(self.script)],
            env={**os.environ, "DEST_DIR": str(dest if dest is not None else self.dest),
                 "PATH": str(tools) if tools else os.environ["PATH"]},
            cwd=self.root,
            text=True,
            capture_output=True,
            timeout=15,
        )

    def test_copies_local_inputs_without_nix_or_backup_tools(self):
        tools = self.root / "bin"
        tools.mkdir()
        for command in ("bash", "dirname", "realpath", "install", "rsync"):
            (tools / command).symlink_to(shutil.which(command))

        result = self.deploy(tools=tools)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        files = {str(p.relative_to(self.dest)) for p in self.dest.rglob("*") if p.is_file()}
        self.assertEqual(files, set(PAYLOAD) | {"scripts/push-to-dir.sh"})
        for name in files:
            self.assertEqual((self.dest / name).read_bytes(), (self.repo / name).read_bytes(), name)
        for path in [self.dest, *self.dest.rglob("*")]:
            self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o700 if path.is_dir() else 0o600, path)

    def test_resync_updates_files_and_prunes_only_managed_directories(self):
        self.write(self.dest / "local-notes", "keep")
        self.write(self.dest / "system/stale.nix", "remove")
        inode = self.dest.stat().st_ino
        for value in ("first", "again"):
            self.write(self.repo / "flake.nix", value)
            result = self.deploy()
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertEqual((self.dest / "flake.nix").read_text(), value)
            self.assertEqual((self.dest / "local-notes").read_text(), "keep")
            self.assertFalse((self.dest / "system/stale.nix").exists())
            self.assertEqual(self.dest.stat().st_ino, inode)

    def test_missing_input_leaves_destination_intact(self):
        (self.repo / "local-data/dns-blocklist.txt.xz").unlink()
        sentinel = self.dest / "flake.nix"
        self.write(sentinel, "installed")
        result = self.deploy()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("dns-blocklist.txt.xz is missing", result.stderr)
        self.assertEqual(list(self.dest.iterdir()), [sentinel])
        self.assertEqual(sentinel.read_text(), "installed")

    def test_rejects_symlink_and_overlapping_destinations(self):
        alias = self.root / "alias"
        alias.symlink_to(self.repo)
        for dest in (alias, self.repo, self.repo / "inside", self.root):
            with self.subTest(dest=dest):
                self.assertNotEqual(self.deploy(dest=dest).returncode, 0)


if __name__ == "__main__":
    unittest.main()
