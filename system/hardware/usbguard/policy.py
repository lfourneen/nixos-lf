#!/usr/bin/env python3
"""Verify the private USBGuard policy before activation."""
import os
from pathlib import Path
import stat
import sys


def validate(destination, anchor=Path("/")):
    flags = os.O_RDONLY | os.O_NOFOLLOW
    parent = destination.parent
    relative = parent.relative_to(anchor)
    fd = os.open(anchor, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        for part in relative.parts:
            child = os.open(part, flags | os.O_DIRECTORY, dir_fd=fd)
            os.close(fd)
            fd = child
            st = os.fstat(fd)
            if st.st_uid != os.geteuid() or st.st_mode & 0o022:
                raise ValueError("policy parent must be root owned and not writable by others")
        with os.fdopen(os.open(destination.name, flags | os.O_NONBLOCK, dir_fd=fd), "rb") as handle:
            st = os.fstat(handle.fileno())
            if (not stat.S_ISREG(st.st_mode) or st.st_uid != os.geteuid()
                    or st.st_nlink != 1 or st.st_mode & 0o077 or st.st_size == 0):
                raise ValueError("policy must be a nonempty root-owned private regular file")
    finally:
        os.close(fd)


if __name__ == "__main__":
    try:
        validate(Path("/persist/usbguard/rules.conf"))
    except (OSError, ValueError) as error:
        print(f"usbguard-policy: {error}", file=sys.stderr)
        raise SystemExit(1)
