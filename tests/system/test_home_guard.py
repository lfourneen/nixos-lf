#!/usr/bin/env python3
"""Test home-guard path confinement with simulated inode flags."""

from contextlib import redirect_stderr, redirect_stdout
import importlib.util
import io
import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

REPO = Path(__file__).resolve().parents[2]
SPEC = importlib.util.spec_from_file_location("home_guard", REPO / "system/config/home_guard.py")
guard = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(guard)
CUSTOM_HOME = "/srv/home-guard-audit"
NIX_EXPR = """
let
  repo = builtins.getEnv "DSH_REPO";
  flake = builtins.getFlake ("path:" + repo);
  base = flake.nixosConfigurations.lfour;
  custom = (base.extendModules {
    modules = [ ({ lib, ... }: { my.homeGuard.home = lib.mkForce "%s"; }) ];
  }).config;
  moved = (base.extendModules {
    modules = [ ({ lib, ... }: {
      users.users.${base.config.my.homeGuard.user}.home = lib.mkForce "/srv/account-home";
    }) ];
  }).config;
in {
  accountHome = base.config.users.users.${base.config.my.homeGuard.user}.home;
  defaultHome = base.config.my.homeGuard.home;
  defaultPaths = base.config.my.homeGuard.paths;
  customHome = custom.my.homeGuard.home;
  customPaths = custom.my.homeGuard.paths;
  movedHome = moved.my.homeGuard.home;
  movedPaths = moved.my.homeGuard.paths;
}
""" % CUSTOM_HOME


class TestFailure(Exception):
    pass


class InodeGuardTests(unittest.TestCase):
    def setUp(self):
        temporary = TemporaryDirectory(prefix="home-guard-fixture-")
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.home = self.root / "home/alice"
        self.home.mkdir(parents=True)
        self.uid = os.getuid()
        self.flags = {}
        self.writes = []
        ioctl = patch.object(guard.fcntl, "ioctl", self.ioctl)
        ioctl.start()
        self.addCleanup(ioctl.stop)

    @staticmethod
    def identity(info):
        return info.st_dev, info.st_ino

    def ioctl(self, fd, operation, flags):
        identity = self.identity(os.fstat(fd))
        if operation == guard.FS_IOC_GETFLAGS:
            flags[0] = self.flags.get(identity, 0)
        elif operation == guard.FS_IOC_SETFLAGS:
            self.flags[identity] = flags[0]
            self.writes.append((identity, flags[0]))
        else:
            self.fail(f"unexpected ioctl {operation:#x}")

    def apply(self, paths, action="lock"):
        with redirect_stdout(io.StringIO()) as output, redirect_stderr(io.StringIO()) as errors:
            status = guard.apply_targets("/home/alice", paths, self.uid, action, filesystem=self.root)
        return status, output.getvalue(), errors.getvalue()

    def test_glob_expands_each_component_and_preserves_other_flags(self):
        ssh = self.home / ".ssh"
        ssh.mkdir()
        key = ssh / "id key"
        key.touch()
        hidden = ssh / ".id"
        hidden.touch()
        folder = self.home / "protected"
        folder.mkdir()
        identity = self.identity(key.stat())
        folder_id = self.identity(folder.stat())
        self.flags[identity] = 0x40
        paths = ["/home/alice/.s?h/id*", "/home/alice/protected", "/home/alice/missing",
                 "/home/alice/absent-*"]
        status, output, errors = self.apply(paths, "status")
        self.assertEqual(status, 1)
        self.assertIn("UNLOCKED", output)
        self.assertEqual(errors, "")
        self.assertEqual(self.apply(paths)[0], 0)
        self.assertEqual(self.writes, [(identity, 0x50), (folder_id, 0x10)])
        self.assertEqual(self.apply(paths)[0], 0)
        self.assertEqual(len(self.writes), 2)
        self.assertEqual(self.apply(paths, "status")[0], 0)
        self.assertEqual(self.apply(paths, "unlock")[0], 0)
        self.assertEqual(self.flags, {identity: 0x40, folder_id: 0})

    def test_rejects_unsafe_entries_and_keeps_an_explicit_persistent_path(self):
        external = self.root / "persist/alice"
        external.mkdir(parents=True)
        target = external / "user data"
        target.touch()
        (self.home / "link").symlink_to(target)
        (self.home / "linked-dir").symlink_to(external, target_is_directory=True)
        hardlink = self.home / "shared"
        os.link(target, hardlink)
        os.mkfifo(self.home / "fifo")
        paths = ["/home/alice/link", "/home/alice/linked-dir/*", "/home/alice/shared", "/home/alice/fifo",
                 "/home/alice/../alice/*"]
        status, _, errors = self.apply(paths)
        self.assertEqual(status, 1)
        for detail in ("symbolic link", "hard links", "regular file or directory", ".. components"):
            self.assertIn(detail, errors)
        self.assertEqual(self.writes, [])
        hardlink.unlink()
        persistence = self.root / "private-volume"
        persistence.mkdir()
        self.assertEqual(self.apply(["/persist/alice/user data", "/private-volume"])[0], 0)
        self.assertEqual(self.writes, [(self.identity(target.stat()), 0x10),
                                       (self.identity(persistence.stat()), 0x10)])

    def test_validation_uses_the_opened_inodes_owner(self):
        target = self.home / "other-owner"
        target.touch()
        target_id = self.identity(target.stat())
        fstat = os.fstat

        def changed_owner(fd):
            actual = fstat(fd)
            if self.identity(actual) != target_id:
                return actual
            return SimpleNamespace(st_mode=actual.st_mode, st_nlink=actual.st_nlink,
                                   st_uid=self.uid + 1, st_dev=actual.st_dev, st_ino=actual.st_ino)

        with patch.object(guard.os, "fstat", changed_owner):
            status, _, errors = self.apply(["/home/alice/other-owner"])
        self.assertEqual(status, 1)
        self.assertIn(f"owned by UID {self.uid + 1}; expected UID {self.uid}", errors)
        self.assertEqual(self.writes, [])

    def test_rebind_retains_the_validated_inode(self):
        directory = self.home / ".ssh"
        directory.mkdir()
        original = directory / "id_test"
        original.touch()
        original_id = self.identity(original.stat())
        saved = self.home / ".ssh-old"
        open_file = os.open
        rebound = False

        def rebind_before_ioctl(path, *args, **kwargs):
            nonlocal rebound
            if isinstance(path, str) and path.startswith("/proc/self/fd/") and not rebound:
                rebound = True
                directory.rename(saved)
                directory.mkdir()
                original.touch()
            return open_file(path, *args, **kwargs)

        with patch.object(guard.os, "open", rebind_before_ioctl):
            self.assertEqual(self.apply(["/home/alice/.ssh/id_*"])[0], 0)
        self.assertTrue(rebound)
        self.assertEqual(self.writes, [(original_id, 0x10)])
        self.assertNotEqual(self.identity(original.stat()), original_id)


def check(condition, message):
    if not condition:
        raise TestFailure(message)


def eval_config():
    env = os.environ.copy()
    cache = REPO / ".nix-cache" / "xdg"
    cache.mkdir(parents=True, exist_ok=True)
    env["XDG_CACHE_HOME"] = str(cache)
    env["DSH_REPO"] = str(REPO)
    proc = subprocess.run(
        ["nix", "eval", "--json", "--impure", "--expr", NIX_EXPR],
        cwd=REPO,
        env=env,
        text=True,
        capture_output=True,
    )
    if proc.returncode != 0:
        raise TestFailure(f"nix eval failed:\n{proc.stderr}")
    return json.loads(proc.stdout)


def main():
    data = eval_config()

    default_home = data["defaultHome"]
    custom_home = data["customHome"]
    default_paths = data["defaultPaths"]
    custom_paths = data["customPaths"]

    check(default_home == data["accountHome"], f"unexpected default home: {default_home!r}")
    check(custom_home == CUSTOM_HOME, f"custom home was not applied: {custom_home!r}")
    check(default_paths, "default path list is empty")
    check(custom_paths, "custom path list is empty")
    check(len(default_paths) == len(custom_paths), "path count changed with the home value")
    check(data["movedHome"] == "/srv/account-home", "home guard ignored the account home")
    check(all(path.startswith(data["movedHome"] + "/") for path in data["movedPaths"]),
          "protected paths ignored the moved account home")

    for path in default_paths:
        check(path.startswith(default_home + "/"), f"default path ignores default home: {path}")
    for path in custom_paths:
        check(path.startswith(custom_home + "/"), f"default path ignores custom home: {path}")
        check(not path.startswith(default_home + "/"), f"default path still uses the hardcoded home: {path}")

    check(any(path.endswith("/.ssh/id_*") for path in custom_paths), "ssh key glob is missing")
    check(any(path.endswith("/.ssh/authorized_keys") for path in custom_paths), "authorized_keys is missing")
    check(
        any(path.endswith("/.config/sops/age/keys.txt") for path in custom_paths),
        "sops age key path is missing",
    )
    print(f"PASS default paths start with {default_home}")
    print(f"PASS custom home {custom_home}: {len(custom_paths)} default paths follow it")
    return 0


if __name__ == "__main__":
    try:
        suite = unittest.defaultTestLoader.loadTestsFromTestCase(InodeGuardTests)
        result = unittest.TextTestRunner(verbosity=2).run(suite)
        sys.exit((0 if "--unit-only" in sys.argv else main()) if result.wasSuccessful() else 1)
    except TestFailure as error:
        print(f"FAIL: {error}", file=sys.stderr)
        sys.exit(1)
