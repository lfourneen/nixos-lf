"""Apply the immutable inode flag to explicitly configured home paths."""
import argparse
from array import array
from contextlib import ExitStack, contextmanager
import fcntl
from fnmatch import fnmatchcase
import json
import os
from pathlib import Path
import pwd
import stat
import struct
import sys


OPEN_PATH = os.O_PATH | os.O_NOFOLLOW | os.O_CLOEXEC
FS_IMMUTABLE_FL = 0x10
# Linux _IOR/_IOW uses sizeof(long) in the request while the filesystem
# passes a 32-bit flags value to and from userspace.
IOC_FILE_FLAGS = (struct.calcsize('l') << 16) | (ord('f') << 8)
FS_IOC_GETFLAGS = (2 << 30) | IOC_FILE_FLAGS | 1
FS_IOC_SETFLAGS = (1 << 30) | IOC_FILE_FLAGS | 2


class UnsafePath(ValueError):
    pass


class VanishedPath(FileNotFoundError):
    pass


@contextmanager
def descriptor(fd):
    try:
        yield fd
    finally:
        os.close(fd)


def absolute_parts(path):
    if not path.startswith('/') or '\0' in path:
        raise UnsafePath('configure an absolute path')
    parts = tuple(part for part in path.split('/') if part)
    if not parts or any(part in ('.', '..') for part in parts):
        raise UnsafePath('configure a path below / without . or .. components')
    return parts


def directory(fd):
    info = os.fstat(fd)
    if not stat.S_ISDIR(info.st_mode):
        raise UnsafePath('symbolic link in path' if stat.S_ISLNK(info.st_mode) else 'not a directory')
    return info


@contextmanager
def anchor(root, components, uid):
    with ExitStack() as held:
        parent = root
        for component in components:
            parent = held.enter_context(descriptor(os.open(component, OPEN_PATH, dir_fd=parent)))
            info = directory(parent)
            if info.st_uid not in (0, uid):
                raise UnsafePath(f'anchor directory {component!r} is owned by UID {info.st_uid}; expected root or UID {uid}')
            if info.st_uid == 0 and info.st_mode & 0o022:
                raise UnsafePath(f'root-owned anchor directory {component!r} allows group or other writes')
        yield parent


def has_glob(component):
    return any(char in component for char in '*?[')


def matching_names(parent, pattern):
    if not has_glob(pattern):
        return [pattern]
    with descriptor(os.open('.', os.O_RDONLY | os.O_DIRECTORY | os.O_CLOEXEC, dir_fd=parent)) as readable:
        return sorted(name for name in os.listdir(readable)
                      if (pattern.startswith('.') or not name.startswith('.')) and fnmatchcase(name, pattern))


def validate_target(info, uid):
    if not info.st_nlink:
        raise VanishedPath
    if stat.S_ISLNK(info.st_mode):
        raise UnsafePath('symbolic link; configure the real path if it is intended')
    if not (stat.S_ISREG(info.st_mode) or stat.S_ISDIR(info.st_mode)):
        raise UnsafePath('expected a regular file or directory')
    if info.st_uid != uid:
        raise UnsafePath(f'owned by UID {info.st_uid}; expected UID {uid}')
    if stat.S_ISREG(info.st_mode) and info.st_nlink != 1:
        raise UnsafePath('regular file has multiple hard links; configure a separate file')


def inode_flags(pin, uid, action):
    original = os.fstat(pin)
    validate_target(original, uid)
    # Only the helper's own already-open inode is resolved through procfs.
    # Opening an untrusted leaf directly could invoke a device before fstat.
    with descriptor(os.open(f'/proc/self/fd/{pin}', os.O_RDONLY | os.O_NONBLOCK | os.O_CLOEXEC)) as fd:
        current = os.fstat(fd)
        if (current.st_dev, current.st_ino) != (original.st_dev, original.st_ino):
            raise UnsafePath('opened inode changed')
        validate_target(current, uid)
        flags = array('I', [0])
        fcntl.ioctl(fd, FS_IOC_GETFLAGS, flags)
        locked = bool(flags[0] & FS_IMMUTABLE_FL)
        if action != 'status' and locked != (action == 'lock'):
            validate_target(os.fstat(fd), uid)
            flags[0] ^= FS_IMMUTABLE_FL
            fcntl.ioctl(fd, FS_IOC_SETFLAGS, flags)
        return locked


def apply_targets(home, paths, uid, action, *, filesystem='/'):
    home_parts = absolute_parts(home)
    failed = False
    flag = '+i' if action == 'lock' else '-i'

    def display(path):
        return path if path.isprintable() else repr(path)

    def reject(path, error):
        nonlocal failed
        failed = True
        print(f'  FAILED  {display(path)}: {error}', file=sys.stderr)

    def visit(parent, prefix, components):
        nonlocal failed
        if not components:
            try:
                locked = inode_flags(parent, uid, action)
            except VanishedPath:
                return
            except (OSError, UnsafePath) as error:
                reject(prefix, error)
                return
            if action == 'status':
                print(f'  {"locked  " if locked else "UNLOCKED"}  {display(prefix)}')
                failed |= not locked
            else:
                print(f'  ok      {flag} {display(prefix)}')
            return
        try:
            candidates = matching_names(parent, components[0])
        except OSError as error:
            reject(prefix, error)
            return
        for name in candidates:
            path = prefix + '/' + name
            try:
                fd = os.open(name, OPEN_PATH, dir_fd=parent)
            except FileNotFoundError:
                continue
            except OSError as error:
                reject(path, error)
                continue
            with descriptor(fd):
                if len(components) > 1:
                    try:
                        directory(fd)
                    except UnsafePath as error:
                        reject(path, error)
                        continue
                visit(fd, path, components[1:])

    with ExitStack() as held:
        root = held.enter_context(descriptor(os.open(filesystem, OPEN_PATH | os.O_DIRECTORY)))
        home_fd = None
        for path in paths:
            try:
                parts = absolute_parts(path)
                if parts[:len(home_parts)] == home_parts:
                    if home_fd is None:
                        home_fd = held.enter_context(anchor(root, home_parts, uid))
                    visit(home_fd, '/' + '/'.join(home_parts), parts[len(home_parts):])
                    continue
                depth = next((index for index, part in enumerate(parts[:-1]) if has_glob(part)), len(parts) - 1)
                if depth == 0 and has_glob(parts[0]):
                    raise UnsafePath('external globs require a literal directory below /')
                with anchor(root, parts[:depth], uid) as external:
                    prefix = ''.join('/' + component for component in parts[:depth])
                    visit(external, prefix, parts[depth:])
            except FileNotFoundError:
                continue
            except (OSError, UnsafePath) as error:
                reject(path, error)
    return int(failed)


def main():
    parser = argparse.ArgumentParser(prog='home-guard', description=__doc__)
    parser.add_argument('action', nargs='?', default='lock', choices=('lock', 'unlock', 'status'))
    args = parser.parse_args(sys.argv[2:])
    try:
        settings = json.loads(Path(sys.argv[1]).read_text())
        uid = pwd.getpwnam(settings['user']).pw_uid
        return apply_targets(settings['home'], settings['paths'], uid, args.action)
    except (OSError, KeyError, ValueError) as error:
        print(f'home-guard: {error}', file=sys.stderr)
        return 1


if __name__ == '__main__':
    sys.exit(main())
