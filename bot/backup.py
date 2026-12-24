"""Copies of the database and the settings, and bringing one back.

A copy is one zip file, readable only by the server's user: clinic.db, doctor.json and plan.json (when they exist) and
manifest.json with their checksums. It holds patient data. The bot token, the password and the photo and video are not in it.

The running bot makes a copy every night (daily). `python -m bot backup` makes one now, and one is made before the
database is upgraded. `python -m bot restore` brings one back: see bot/backup_cli.py."""
from __future__ import annotations

import contextlib
import hashlib
import json
import logging
import os
import re
import shutil
import sqlite3
import tempfile
import time
import zipfile
import zlib
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path

from . import __version__
from .config import db_path
from .files import hold, write_file
from .storage import VERSION

log = logging.getLogger("dental-bot")
KEEP = 14                       # of each kind
NIGHT = 3                       # the daily copy is made from this hour on
BUSY_SECONDS = 60
HALF_MADE_SECONDS = 3600
ID_GAP = 10_000                 # see _skip_ids
DATABASE, MANIFEST = "clinic.db", "manifest.json"
SETTINGS = ("doctor.json", "plan.json")
JOURNALS = ("-journal", "-wal", "-shm")
STAMP = "%Y%m%d-%H%M%S"
NAME = re.compile(r"clinic-(\d{8}-\d{6})-([a-z]+)\.zip")
UNREADABLE = (zipfile.BadZipFile, zlib.error, EOFError, KeyError, TypeError, ValueError, NotImplementedError, RuntimeError)


class BackupError(Exception):
    """A copy could not be made or restored. The text never holds patient data: it is shown in the health report."""


@dataclass(frozen=True)
class Copy:
    path: Path
    made_at: datetime | None = None         # None for a file that was renamed
    kind: str = ""                          # 'daily' | 'manual' | 'upgrade'


@dataclass(frozen=True)
class Restored:
    bookings: int
    files: list[str]
    before: Path | None                     # what was there before, None when there was nothing


class Backups:
    def __init__(self, db: Path, data: Path, folder: Path, now: Callable[[], datetime] = datetime.now):
        self.db, self.data, self.folder, self.now = Path(db), Path(data), Path(folder), now
        self.lock = self.db.with_name(self.db.name + ".lock")      # shared by running programs, alone by a restore
        self.error: str | None = None                              # why the last daily copy failed

    @classmethod
    def here(cls, now: Callable[[], datetime] = datetime.now) -> Backups:
        """The copies of this installation."""
        from .admin.store import data_dir
        return cls(db_path(), data_dir(), Path(os.getenv("BACKUP_DIR", "").strip() or data_dir() / "backups"), now)

    # ---------- looking ----------
    def copies(self) -> list[Copy]:
        """The newest first."""
        try:
            names = os.listdir(self.folder)
        except OSError:
            return []
        found = []
        for name in names:
            if m := NAME.fullmatch(name):
                with contextlib.suppress(ValueError):
                    found.append(Copy(self.folder / name, datetime.strptime(m[1], STAMP), m[2]))
        return sorted(found, key=lambda c: (c.made_at, c.path.name), reverse=True)

    def find(self, which: str) -> Copy:
        """'latest', the name of a copy, or the path of a file brought from elsewhere."""
        copies = self.copies()
        if which == "latest":
            if not copies:
                raise BackupError(f"There are no copies in {self.folder}")
            return copies[0]
        for copy in copies:
            if copy.path.name == which:
                return copy
        with contextlib.suppress(OSError):
            if Path(which).is_file():
                return Copy(Path(which))
        raise BackupError(f"There is no copy {which}, or it cannot be read")

    # ---------- making ----------
    def daily(self) -> Copy | None:
        """Called every hour by the running bot: makes today's copy when it is missing. A failure stays in `error` and is
        tried again the next hour."""
        now = self.now()
        days = [c.made_at.date() for c in self.copies() if c.kind == "daily"]
        if now.date() in days or (now.hour < NIGHT and now.date() - timedelta(days=1) in days):
            return None
        try:
            copy = self.make("daily")
        except BackupError as ex:
            self.error = str(ex)
            log.error(f"The database could not be copied: {ex}")        # a fixed text: values are left out of the report
            return None
        self.error = None
        return copy

    def make(self, kind: str = "manual") -> Copy:
        """Copy the database while it is in use, check the copy, then keep the last ones of this kind."""
        now = self.now()
        copy = Copy(self.folder / f"clinic-{now.strftime(STAMP)}-{kind}.zip", now.replace(microsecond=0), kind)
        try:
            self.folder.mkdir(mode=0o700, parents=True, exist_ok=True)
            self._clear_half_made()
            with tempfile.TemporaryDirectory(dir=self.folder, prefix=".making-") as tmp:        # 0700
                self._write(Path(tmp), now, kind).replace(copy.path)
            for old in [c for c in self.copies() if c.kind == kind][KEEP:]:
                old.path.unlink(missing_ok=True)
        except OSError as ex:
            raise BackupError(f"the copy could not be written: {_reason(ex)}") from ex
        return copy

    def _write(self, tmp: Path, now: datetime, kind: str) -> Path:
        self._copy_database(tmp / DATABASE)
        version, _ = check(tmp / DATABASE)
        for name in SETTINGS:
            with contextlib.suppress(FileNotFoundError):
                shutil.copyfile(self.data / name, tmp / name)
        files = [name for name in (DATABASE, *SETTINGS) if (tmp / name).exists()]
        manifest = {"made_at": now.isoformat(timespec="seconds"), "kind": kind, "kit_version": __version__,
                    "database_version": version, "files": {name: _sha256(tmp / name) for name in files}}
        write_file(tmp / MANIFEST, json.dumps(manifest, indent=2).encode())
        made = tmp / "copy.zip"
        made.touch(mode=0o600)
        with open(made, "r+b") as f:
            with zipfile.ZipFile(f, "w", zipfile.ZIP_DEFLATED) as z:
                for name in (MANIFEST, *files):
                    z.write(tmp / name, name)
            f.flush()
            os.fsync(f.fileno())
        with zipfile.ZipFile(made) as z:
            if z.testzip():
                raise BackupError("the copy was not written correctly")
        return made

    def _copy_database(self, target: Path) -> None:
        """With SQLite's own backup: never a plain copy of the file, which could catch a change half-written."""
        if not self.db.is_file():
            raise BackupError("there is no database")
        until = time.monotonic() + BUSY_SECONDS

        def waiting(status: int, remaining: int, total: int) -> None:
            if status in (sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED) and time.monotonic() > until:
                raise BackupError("the database is busy")
        try:
            with contextlib.closing(sqlite3.connect(self.db.resolve().as_uri() + "?mode=rw", uri=True)) as source, \
                    contextlib.closing(sqlite3.connect(target)) as copy:
                source.backup(copy, progress=waiting)
        except sqlite3.OperationalError as ex:
            raise BackupError(f"SQLite says: {ex}") from ex
        except sqlite3.DatabaseError as ex:
            raise BackupError("the database is damaged") from ex

    def _clear_half_made(self) -> None:
        """Left by a program that was killed while it made a copy."""
        for left in self.folder.glob(".making-*"):
            if left.stat().st_mtime < time.time() - HALF_MADE_SECONDS:
                shutil.rmtree(left, ignore_errors=True)

    # ---------- restoring ----------
    def restore(self, copy: Copy, settings: bool = False) -> Restored:
        """Put the database of this copy in place. The settings and the plan come back only when they are missing or
        damaged, or when asked for. Everything is checked first, and what was there before is kept."""
        try:
            alone = hold(self.lock, shared=False)
            if alone is None:
                raise BackupError("Stop the bot first: it is using the database")
            with alone, tempfile.TemporaryDirectory(dir=self.db.parent, prefix=".restoring-") as tmp:
                new = Path(tmp)
                files = _unpack(copy.path, new)
                version, bookings = check(new / DATABASE)
                if version > VERSION:
                    raise BackupError("This copy is from a newer version of the kit. Update the kit first")
                _skip_ids(new / DATABASE)
                back = [n for n in SETTINGS if n in files and (settings or not _is_json(self.data / n))]
                before = self._set_aside(back)
                for name in back:
                    write_file(self.data / name, (new / name).read_bytes())
                for end in JOURNALS:                # they belong to the old database and would damage the new one
                    self.db.with_name(self.db.name + end).unlink(missing_ok=True)
                (new / DATABASE).chmod(0o600)
                os.replace(new / DATABASE, self.db)
        except OSError as ex:
            raise BackupError(f"The copy could not be restored: {_reason(ex)}") from ex
        return Restored(bookings, [DATABASE, *back], before)

    def _set_aside(self, settings: list[str]) -> Path | None:
        """Keep the present files in a folder of their own next to the database."""
        present = [p for p in (self.db, *(self.db.with_name(self.db.name + end) for end in JOURNALS)) if p.exists()]
        present += [p for p in (self.data / name for name in settings) if p.exists()]
        if not present:
            return None
        name = f"before-restore-{self.now().strftime(STAMP)}"
        folder, n = self.db.with_name(name), 1
        while folder.exists():
            n += 1
            folder = self.db.with_name(f"{name}-{n}")
        folder.mkdir(mode=0o700)
        for path in present:
            try:
                os.link(path, folder / path.name)       # without reading it: the disk may be failing
            except OSError:
                shutil.copy2(path, folder / path.name)  # the settings can be on another disk
        return folder


def check(path: Path) -> tuple[int, int]:
    """The version and the number of bookings of a whole database of this program, or BackupError."""
    try:
        with contextlib.closing(sqlite3.connect(path)) as db:
            if [r[0] for r in db.execute("PRAGMA integrity_check")] != ["ok"]:
                raise BackupError("the database is damaged")
            if not db.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'appointments'").fetchone():
                raise BackupError("the database is empty")
            return (db.execute("PRAGMA user_version").fetchone()[0],
                    db.execute("SELECT COUNT(*) FROM appointments").fetchone()[0])
    except sqlite3.DatabaseError as ex:
        raise BackupError("the database is damaged") from ex


def _unpack(path: Path, folder: Path) -> list[str]:
    """Only the files this program writes, each checked against its checksum."""
    try:
        with zipfile.ZipFile(path) as z:
            sums = json.loads(z.read(MANIFEST))["files"]
            files = [name for name in (DATABASE, *SETTINGS) if name in sums]
            for name in files:
                with z.open(name) as source, open(folder / name, "xb") as target:
                    shutil.copyfileobj(source, target)
                if _sha256(folder / name) != sums[name]:
                    raise BackupError("This copy is damaged. Take another one: python -m bot backup list")
    except UNREADABLE as ex:
        raise BackupError("This file is damaged or is not a copy. The copies: python -m bot backup list") from ex
    if DATABASE not in files:
        raise BackupError("There is no database in this copy")
    return files


def _skip_ids(path: Path) -> None:
    """Numbers given out after the copy was made are still in use outside: in the buttons of old messages and in the
    website chats that ask for "everything after number N". New rows start far above them, so none is given twice."""
    with contextlib.closing(sqlite3.connect(path)) as db:
        for (table, sql) in db.execute("SELECT name, sql FROM sqlite_master WHERE type = 'table'").fetchall():
            if "AUTOINCREMENT" not in (sql or ""):
                continue
            if not db.execute("UPDATE sqlite_sequence SET seq = seq + ? WHERE name = ?", (ID_GAP, table)).rowcount:
                db.execute("INSERT INTO sqlite_sequence (name, seq) VALUES (?, ?)", (table, ID_GAP))
        db.commit()


def _reason(ex: OSError) -> str:
    """Without the path, which may name the doctor."""
    return ex.strerror or type(ex).__name__


def _sha256(path: Path) -> str:
    with open(path, "rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def _is_json(path: Path) -> bool:
    try:
        return isinstance(json.loads(path.read_text(encoding="utf-8")), dict)
    except (OSError, ValueError):
        return False
