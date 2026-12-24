"""Safe handling of the small files in data/."""
from __future__ import annotations

import json
import os
import tempfile
from pathlib import Path
from typing import IO

try:
    import fcntl
except ImportError:          # Windows
    fcntl = None


def write_file(path: Path, data: bytes) -> None:
    """Readers see the old file or the new one, never half of it. Only the server's user can read it (0600)."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=f".{path.stem}-", suffix=path.suffix)      # mkstemp creates 0600
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)        # atomic on the same file system
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise


def write_json(path: Path, data: dict) -> None:
    write_file(path, (json.dumps(data, ensure_ascii=False, indent=2) + "\n").encode())


def hold(path: Path, shared: bool) -> IO | None:
    """Hold a lock until the returned file is closed or the program ends, however it ends. Many can hold it shared, only
    one alone. None: someone else has it. Windows and a few network disks have no such lock; there it always succeeds."""
    path.parent.mkdir(parents=True, exist_ok=True)
    f = os.fdopen(os.open(path, os.O_RDWR | os.O_CREAT, 0o600), "r+")
    if fcntl:
        try:
            fcntl.flock(f, (fcntl.LOCK_SH if shared else fcntl.LOCK_EX) | fcntl.LOCK_NB)
        except BlockingIOError:
            f.close()
            return None
        except OSError:
            pass
    return f


def act_as_owner(folder: Path) -> None:
    """For a command started with sudo: go on as the user the folder belongs to. What it writes is private to its user, so
    a file made by root could not be read by the bot."""
    if not hasattr(os, "geteuid") or os.geteuid() != 0:
        return
    while not folder.exists():
        folder = folder.parent
    owner = folder.stat()
    os.setegid(owner.st_gid)
    os.seteuid(owner.st_uid)
