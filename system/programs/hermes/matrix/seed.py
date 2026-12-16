"""Install one initial database as its service user, never replacing live keys."""
import base64
import gzip
import os
from pathlib import Path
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


if __name__ == "__main__":
    os.umask(0o077)
    seed = Path(os.environ["CREDENTIALS_DIRECTORY"]) / "seed"
    if sys.argv[1] == "new":
        target = Path(sys.argv[2])
        target.mkdir(mode=0o700, parents=True, exist_ok=False)
        install(target, "store/crypto.db", seed)
    else:
        install(Path(os.environ["STATE_DIRECTORY"]), sys.argv[1], seed)
