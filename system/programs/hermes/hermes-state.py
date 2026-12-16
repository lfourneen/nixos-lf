#!/usr/bin/env python3
"""Create the Hermes state layout and verify root-managed paths.

Runs as root during activation. The state root belongs to root and only
fixed writable subdirectories belong to the service user. Every
component is therefore opened relative to a directory descriptor with
O_NOFOLLOW. A symlink or a hardlinked file in a root-managed path stops
activation; activation never follows or repairs such a path.
"""

import argparse
import errno
import grp
import os
import pwd
import stat
import sys

STATE_ROOT = "/var/lib/hermes"

# The only entries this script creates, with their final modes.
LAYOUT = (
    (".hermes", 0o700),
    ("home", 0o700),
    ("workspace", 0o2770),
    (".local", 0o700),
    (".config", 0o700),
    (".cache", 0o700),
)
RUNTIME_SUBDIRS = ("cron", "sessions", "logs", "memories", "plugins", "skills")
RUNTIME_MODE = 0o700

# The service and desktop group can traverse to the shared workspace.
ROOT_MODE = 0o750
GITCONFIG = ".gitconfig"

DIR_FLAGS = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC


class StateError(Exception):
    pass


def fail(message):
    raise StateError(message)


def lstat(parent_fd, name, path):
    try:
        return os.stat(name, dir_fd=parent_fd, follow_symlinks=False)
    except FileNotFoundError:
        return None
    except OSError as exc:
        fail(f"{path}: cannot stat: {exc.strerror}")


def open_dir(parent_fd, name, path, device):
    try:
        fd = os.open(name, DIR_FLAGS, dir_fd=parent_fd)
    except OSError as exc:
        if exc.errno in (errno.ELOOP, errno.ENOTDIR):
            fail(f"{path}: not a plain directory; activation does not follow symlinks")
        fail(f"{path}: cannot open: {exc.strerror}")
    st = os.fstat(fd)
    if st.st_dev != device:
        os.close(fd)
        fail(f"{path}: on a different filesystem than the state root")
    return fd


def check_directory(parent_fd, name, path, device):
    st = lstat(parent_fd, name, path)
    if st is None:
        return
    if stat.S_ISLNK(st.st_mode):
        fail(f"{path}: unexpected symlink; remove it manually and rerun activation")
    if not stat.S_ISDIR(st.st_mode):
        fail(f"{path}: unexpected non-directory entry")
    os.close(open_dir(parent_fd, name, path, device))


def validate(root_fd, root, device):
    for name, _mode in LAYOUT:
        check_directory(root_fd, name, os.path.join(root, name), device)

    hermes_path = os.path.join(root, ".hermes")
    hermes_st = lstat(root_fd, ".hermes", hermes_path)
    if hermes_st is not None:
        hermes_fd = open_dir(root_fd, ".hermes", hermes_path, device)
        try:
            for name in RUNTIME_SUBDIRS:
                check_directory(
                    hermes_fd, name, os.path.join(hermes_path, name), device
                )
        finally:
            os.close(hermes_fd)

    gitconfig = os.path.join(root, GITCONFIG)
    st = lstat(root_fd, GITCONFIG, gitconfig)
    if st is not None:
        if stat.S_ISLNK(st.st_mode):
            fail(f"{gitconfig}: unexpected symlink; remove it manually and rerun activation")
        if not stat.S_ISREG(st.st_mode):
            fail(f"{gitconfig}: expected a regular file")
        if st.st_dev != device:
            fail(f"{gitconfig}: on a different filesystem than the state root")
        if st.st_nlink != 1:
            fail(f"{gitconfig}: hardlinked file; activation refuses to write through it")


def ensure_dir(parent_fd, name, path, mode, uid, gid, device):
    st = lstat(parent_fd, name, path)
    if st is None:
        try:
            os.mkdir(name, mode, dir_fd=parent_fd)
        except FileExistsError:
            pass
        except OSError as exc:
            fail(f"{path}: cannot create directory: {exc.strerror}")
        st = lstat(parent_fd, name, path)
        if st is None:
            fail(f"{path}: disappeared while it was created")
    if stat.S_ISLNK(st.st_mode):
        fail(f"{path}: unexpected symlink; remove it manually and rerun activation")
    if not stat.S_ISDIR(st.st_mode):
        fail(f"{path}: unexpected non-directory entry")
    fd = open_dir(parent_fd, name, path, device)
    try:
        os.fchown(fd, uid, gid)
        os.fchmod(fd, mode)
    finally:
        os.close(fd)


def managed_parent_paths(files):
    """Return the fixed parent directories of relative managed file paths."""
    parents = set()
    for name in files:
        parts = name.split("/")
        if len(parts) > 33 or any(part in ("", ".", "..") for part in parts) or any(
            ord(char) < 32 or ord(char) == 127 for char in name
        ):
            fail(f"invalid managed file path: {name!r}")
        parents.update(tuple(parts[:end]) for end in range(1, len(parts)))
    return sorted(parents)


def managed_parents(root_fd, root, device, parents, uid=None, gid=None):
    """Check all declared parents before creating or changing any of them."""
    path = os.path.join(root, ".hermes")
    if lstat(root_fd, ".hermes", path) is None:
        return
    hermes_fd = open_dir(root_fd, ".hermes", path, device)
    try:
        for parts in parents:
            parent_fd = os.dup(hermes_fd)
            child = path
            try:
                for name in parts:
                    child = os.path.join(child, name)
                    if uid is not None:
                        ensure_dir(parent_fd, name, child, RUNTIME_MODE, uid, gid, device)
                    if lstat(parent_fd, name, child) is None:
                        break
                    child_fd = open_dir(parent_fd, name, child, device)
                    os.close(parent_fd)
                    parent_fd = child_fd
            finally:
                os.close(parent_fd)
    finally:
        os.close(hermes_fd)


def make_layout(root_fd, root, uid, gid, device):
    try:
        config_fd = os.open(GITCONFIG, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW,
                            0o640, dir_fd=root_fd)
    except FileExistsError:
        pass
    else:
        with os.fdopen(config_fd, "wb") as handle:
            os.fchown(handle.fileno(), os.geteuid(), gid)
            handle.write(b"[user]\n\tname = Hermes Agent\n\temail = hermes@local.domain\n")
            handle.flush()
            os.fsync(handle.fileno())
    hermes_path = os.path.join(root, ".hermes")
    ensure_dir(root_fd, ".hermes", hermes_path, LAYOUT[0][1], uid, gid, device)
    hermes_fd = open_dir(root_fd, ".hermes", hermes_path, device)
    try:
        for name in RUNTIME_SUBDIRS:
            ensure_dir(
                hermes_fd,
                name,
                os.path.join(hermes_path, name),
                RUNTIME_MODE,
                uid,
                gid,
                device,
            )
    finally:
        os.close(hermes_fd)
    for name, mode in LAYOUT[1:]:
        ensure_dir(root_fd, name, os.path.join(root, name), mode, uid, gid, device)


def resolve_ids(user, group):
    try:
        uid = pwd.getpwnam(user).pw_uid
    except KeyError:
        fail(f"user {user!r} does not exist")
    try:
        gid = grp.getgrnam(group).gr_gid
    except KeyError:
        fail(f"group {group!r} does not exist")
    return uid, gid


def open_root(root, gid):
    if root in ("/", "/var", "/var/lib", "/etc", "/home", "/root", "/tmp", "/persist"):
        fail("refusing a system directory as the Hermes state root")
    parent_fd = os.open("/", DIR_FLAGS)
    try:
        parts = root.strip("/").split("/")
        for part in parts[:-1]:
            child_fd = os.open(part, DIR_FLAGS, dir_fd=parent_fd)
            os.close(parent_fd)
            parent_fd = child_fd
        try:
            fd = os.open(parts[-1], DIR_FLAGS, dir_fd=parent_fd)
        except FileNotFoundError:
            os.mkdir(parts[-1], ROOT_MODE, dir_fd=parent_fd)
            fd = os.open(parts[-1], DIR_FLAGS, dir_fd=parent_fd)
    except OSError as exc:
        if exc.errno in (errno.ELOOP, errno.ENOTDIR):
            fail(f"{root}: not a plain directory; activation does not follow symlinks")
        fail(f"{root}: cannot open state root: {exc.strerror}")
    finally:
        os.close(parent_fd)
    os.fchown(fd, os.geteuid(), gid)
    os.fchmod(fd, ROOT_MODE)
    return fd


def apply(root, user, group, managed_files=()):
    parents = managed_parent_paths(managed_files)
    uid, gid = resolve_ids(user, group)
    root = os.path.abspath(root)
    root_fd = open_root(root, gid)
    try:
        device = os.fstat(root_fd).st_dev
        validate(root_fd, root, device)
        managed_parents(root_fd, root, device, parents)
        make_layout(root_fd, root, uid, gid, device)
        managed_parents(root_fd, root, device, parents, uid, gid)
    finally:
        os.close(root_fd)


def main(argv=None):
    parser = argparse.ArgumentParser(
        description="Create and verify the root-managed Hermes state layout."
    )
    parser.add_argument("--root", default=STATE_ROOT)
    parser.add_argument("--user", default="hermes")
    parser.add_argument("--group", default="hermes")
    parser.add_argument("--managed-file", action="append", default=[])
    args = parser.parse_args(argv)
    try:
        apply(args.root, args.user, args.group, args.managed_file)
    except StateError as exc:
        print(f"hermes-state: {exc}", file=sys.stderr)
        return 1
    except OSError as exc:
        print(f"hermes-state: {exc.filename}: {exc.strerror}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
