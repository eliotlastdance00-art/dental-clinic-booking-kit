"""Copies of the database and the settings, on the server:

    python -m bot backup                       make a copy now (the running bot makes one every night)
    python -m bot backup list
    python -m bot restore latest               stop the bot first
    python -m bot restore clinic-20270131-030012-daily.zip
    python -m bot restore /path/to/copy.zip --settings"""
from __future__ import annotations

import argparse
from datetime import datetime
from zoneinfo import ZoneInfo

from .backup import Backups, BackupError
from .config import ConfigError, load_clinic


def parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="python -m bot", description="Copies of the database and the settings.")
    sub = p.add_subparsers(dest="cmd", required=True)
    b = sub.add_parser("backup", help="make a copy now, or list the copies")
    b.add_argument("what", nargs="?", choices=["now", "list"], default="now")
    r = sub.add_parser("restore", help="bring a copy back (stop the bot first)")
    r.add_argument("which", help="latest, the name of a copy, or the path of a file")
    r.add_argument("--settings", action="store_true",
                   help="also replace the doctor's settings and the plan; without it they come back only when missing or damaged")
    return p


def clinic_time() -> datetime:
    """The clinic's time. The server's, when the settings are what has to be restored."""
    try:
        return datetime.now(ZoneInfo(load_clinic()["timezone"])).replace(tzinfo=None)
    except (ConfigError, OSError, ValueError, KeyError):
        return datetime.now()


def main(argv: list[str], backups: Backups | None = None) -> int:
    args, backups = parser().parse_args(argv), backups or Backups.here(clinic_time)
    try:
        if args.cmd == "restore":
            _restore(backups, args.which, args.settings)
        elif args.what == "list":
            for copy in backups.copies():
                print(f"{copy.made_at:%Y-%m-%d %H:%M}  {copy.kind:<8} {copy.path.stat().st_size / 1024:>8.0f} KB  {copy.path.name}")
            print(f"Folder: {backups.folder}")
        else:
            print(f"Copy made: {backups.make().path}")
        return 0
    except BackupError as ex:
        print(f"Error: {ex}")
        return 1


def _restore(backups: Backups, which: str, settings: bool) -> None:
    copy = backups.find(which)
    done = backups.restore(copy, settings)
    print(f"Restored from {copy.path.name}: {', '.join(done.files)} ({done.bookings} booking{'' if done.bookings == 1 else 's'})")
    if copy.made_at:
        print(f"Bookings made or changed after {copy.made_at:%Y-%m-%d %H:%M} are not in it.")
    if done.before:
        print(f"What was there before is in {done.before}\nIt holds patient data: delete it when everything is in order.")
    print("Now start the bot.")
