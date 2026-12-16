"""Check private USBGuard policy validation on disposable files."""
import importlib.util
import os
from pathlib import Path
import tempfile
import unittest

SOURCE = Path(__file__).resolve().parents[2] / "system/hardware/usbguard/policy.py"
SPEC = importlib.util.spec_from_file_location("policy", SOURCE)
policy = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(policy)


class PolicyTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.base = Path(temporary.name)
        self.target = self.base / "private/rules.conf"
        self.target.parent.mkdir(mode=0o700)
        self.target.write_text("allow id 1234:abcd\n")
        self.target.chmod(0o600)

    def validate(self):
        policy.validate(self.target, anchor=self.base)

    def test_valid_policy_is_unchanged(self):
        before = self.target.read_bytes()
        self.validate()
        self.assertEqual(self.target.read_bytes(), before)

    def test_symlink_and_hardlink_are_refused(self):
        link = self.base / "link"
        self.target.rename(link)
        self.target.symlink_to(link)
        with self.assertRaises(OSError):
            self.validate()
        self.target.unlink()
        os.link(link, self.target)
        with self.assertRaises(ValueError):
            self.validate()

    def test_unsafe_permissions_and_empty_policy_are_refused(self):
        self.target.parent.chmod(0o777)
        with self.assertRaises(ValueError):
            self.validate()
        self.target.parent.chmod(0o700)
        self.target.chmod(0o644)
        with self.assertRaises(ValueError):
            self.validate()
        self.target.chmod(0o600)
        self.target.write_bytes(b"")
        with self.assertRaises(ValueError):
            self.validate()

    def test_missing_policy_is_not_created(self):
        self.target.unlink()
        with self.assertRaises(FileNotFoundError):
            self.validate()
        self.assertFalse(self.target.exists())


if __name__ == "__main__":
    unittest.main()
