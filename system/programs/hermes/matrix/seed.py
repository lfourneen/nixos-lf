"""Install one initial database as its service user, never replacing live keys."""
import base64
import contextlib
import gzip
import os
from pathlib import Path
import pwd
import shutil
import sqlite3
import stat
import sys


def install(directory, database, credential):
    # The state root is private to this service. A missing DB in a used profile
    # requires a backup restore, never a rollback to the initial identity.
    if any(directory.iterdir()):
        raise RuntimeError("State directory is not empty. Restore the matching backup instead.")
    data = gzip.decompress(base64.b64decode(credential.read_bytes().strip(), validate=True))
    if not data.startswith(b"SQLite format 3\0"):
        raise ValueError("Invalid seed")
    target = directory / database
    target.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with target.open("xb") as stream:
        stream.write(data)
        stream.flush()
        os.fsync(stream.fileno())
    (directory / ".initialized").touch(exist_ok=False)


def import_store(legacy, destination, user):
    """Carry the live device forward without granting either account the other's home."""
    account = pwd.getpwnam(user)
    owner = pwd.getpwnam("hermes-matrix").pw_uid
    flags = os.O_RDONLY | os.O_CLOEXEC | os.O_NOFOLLOW
    with contextlib.ExitStack() as stack:
        # Pin only the old store. Never follow a service-owned symlink as root.
        directory = None
        for name in (legacy, ".hermes", "platforms", "matrix", "store"):
            directory = os.open(name, flags | os.O_DIRECTORY, dir_fd=directory)
            stack.callback(os.close, directory)
            info = os.fstat(directory)
            if info.st_uid != owner or info.st_mode & 0o022:
                raise PermissionError("Unsafe source directory")
            if name == legacy and not stat.S_ISREG(os.stat(
                    ".initialized", dir_fd=directory, follow_symlinks=False).st_mode):
                raise ValueError("Missing original device marker")
        names = set(os.listdir(directory))
        if "crypto.db" not in names or names - {
            "crypto.db", "crypto.db-wal", "crypto.db-shm", "crypto.db-journal", "sync_token.json"
        }:
            raise ValueError("Unexpected Matrix store layout. Inspect the offline backup.")
        sources = {}
        for name in names - {"crypto.db-shm"}:  # SQLite rebuilds its shared-memory index.
            fd = os.open(name, flags | os.O_NONBLOCK, dir_fd=directory)
            stack.callback(os.close, fd)
            info = os.fstat(fd)
            if (not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or
                    info.st_uid != owner or info.st_mode & 0o022):
                raise PermissionError("Unsafe Matrix store file")
            sources[name] = fd

        # No SQLite parsing or writes with elevated privileges. Leave the old
        # directory intact. The gate ignores interrupted imports without a marker.
        os.setgroups([])
        os.setgid(account.pw_gid)
        os.setuid(account.pw_uid)
        destination.mkdir(mode=0o700, parents=True, exist_ok=False)
        store = destination / "store"
        store.mkdir(mode=0o700)
        for name, fd in sources.items():
            with os.fdopen(fd, "rb", closefd=False) as source, (store / name).open("xb") as output:
                shutil.copyfileobj(source, output)
                output.flush()
                os.fsync(output.fileno())
        with contextlib.closing(sqlite3.connect(store / "crypto.db")) as db:
            if (db.execute("PRAGMA quick_check").fetchall() != [("ok",)]
                    or not db.execute("SELECT 1 FROM crypto_account LIMIT 1").fetchone()):
                raise ValueError("Invalid or empty Matrix crypto store")
        (destination / ".initialized").touch(exist_ok=False)


if __name__ == "__main__":
    os.umask(0o077)
    if sys.argv[1] == "import":
        import_store(Path(sys.argv[2]), Path(sys.argv[3]), sys.argv[4])
    else:
        seed = Path(os.environ["CREDENTIALS_DIRECTORY"]) / "seed"
        if sys.argv[1] == "new":
            target = Path(sys.argv[2])
            target.mkdir(mode=0o700, parents=True, exist_ok=False)
            install(target, "store/crypto.db", seed)
        else:
            install(Path(os.environ["STATE_DIRECTORY"]), sys.argv[1], seed)
