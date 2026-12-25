#!/usr/bin/env python3
"""Do ./update.sh and the way back work? Runs in CI, and by hand: python scripts/update_check.py

Makes a small copy of the project on this machine, publishes made-up versions there, and does what the guide in the README
says: install, book, update. Then come a version that cannot be had and one that breaks after it changed the database; the
commands that update.sh prints are carried out as they are printed. Everything is removed at the end."""
from __future__ import annotations

import json
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

from docker_check import Kit, Steps, Visitor, book, buttons, copy_repository

NAME, PORT = "kit-update-check", "8095"
URL = f"http://127.0.0.1:{PORT}"
NOWHERE = f"127.0.0.1:9/{NAME}"          # nothing answers there, as when GitHub cannot be reached: the kit is built on the server


def git(folder: Path, *args: str) -> None:
    subprocess.run(["git", "-c", "user.name=check", "-c", "user.email=check@example.invalid", *args], cwd=folder, check=True, capture_output=True)


def change(file: Path, old: str, new: str) -> None:
    text, n = re.subn(old, new, file.read_text(encoding="utf-8"), flags=re.M)
    assert n == 1, f"{n} places for {old!r} in {file.name}"
    file.write_text(text, encoding="utf-8")


class Project:
    """What is on GitHub: the files, and a tag for each version."""

    def __init__(self, folder: Path):
        self.folder = folder
        folder.mkdir()
        copy_repository(folder, own_files=False)
        git(folder, "init", "-q", "-b", "main")

    def publish(self, version: str) -> None:
        change(self.folder / "bot/__init__.py", r'^__version__ = ".*"$', f'__version__ = "{version}"')
        change(self.folder / "compose.yaml", r"^(x-kit-image: &kit-image \$\{KIT_IMAGE:-\S+\}):\S+$", rf"\g<1>:{version}")
        git(self.folder, "add", "-A")
        git(self.folder, "commit", "-q", "-m", version)
        git(self.folder, "tag", f"v{version}")


class Server(Kit):
    def run(self, command: str, ok: bool = True) -> str:
        r = subprocess.run(["sh", "-c", command], cwd=self.folder, env=self.env, capture_output=True, text=True)
        said = r.stdout + r.stderr
        assert (r.returncode == 0) is ok, f"{command}: exit {r.returncode}\n{said[-3000:]}"
        return said

    def version(self) -> str:
        return json.loads(self.compose("exec", "-T", "app", "python", "-c", "import bot, json; print(json.dumps(bot.__version__))"))


def told(said: str) -> str:
    """The command that update.sh gives to the reader: the only line that starts with four spaces and is not from the log."""
    found = re.findall(r"^    (\S.*)$", said, re.M)
    assert len(found) == 1, f"one command expected, got {found} in\n{said}"
    return found[0]


def check(home: Path, server: Server) -> None:
    done = Steps()
    project = Project(home / "github")
    project.publish("0.0.9")
    subprocess.run(["git", "clone", "-q", str(project.folder), str(server.folder)], check=True)
    said = server.run("./update.sh")
    assert "v0.0.9 is running" in said and "password-link" in told(said), said
    patient = Visitor(URL)
    book(patient)
    done("one command installs the kit, also where no ready image can be downloaded")

    def booked() -> bool:
        return any(a.startswith("cxl:") for a in buttons(patient.chat(action="my")))

    project.publish("0.0.10")            # newer than 0.0.9, although it comes first in the alphabet
    said = server.run("./update.sh")
    assert "v0.0.10 is running" in said and server.version() == "0.0.10", said
    assert "-manual.zip" in server.bot("backup", "list"), "no copy was made before the update"
    assert booked(), "the booking is gone after the update"
    done("the same command updates it: a copy first, and the booking is still there")

    whole = (project.folder / "Dockerfile").read_text(encoding="utf-8")
    (project.folder / "Dockerfile").write_text("FROM python:3.13-slim\nRUN exit 7\n", encoding="utf-8")
    project.publish("0.0.11")
    said = server.run("./update.sh", ok=False)
    assert "Nothing was changed" in said and server.version() == "0.0.10" and booked(), said
    assert ":0.0.10" in (server.folder / "compose.yaml").read_text(encoding="utf-8"), "the files are from another version than the program"
    done("a version that cannot be had changes nothing")

    (project.folder / "Dockerfile").write_text(whole, encoding="utf-8")
    change(project.folder / "bot/storage.py", r"^VERSION = 1 ", "VERSION = 2 ")
    change(project.folder / "bot/__main__.py", r"^    dispatcher = Dispatcher\(", '    sys.exit("broken on purpose")\n    dispatcher = Dispatcher(')
    project.publish("0.0.12")
    said = server.run("./update.sh", ok=False)
    assert "broken on purpose" in said, f"the reason is not shown:\n{said}"
    assert told(said) == "./update.sh v0.0.10", said
    said = server.run(told(said), ok=False)
    assert "restore latest" in told(said), f"the old version cannot read the new database, and nobody says what to do:\n{said}"
    said = server.run(told(said))
    assert "v0.0.10 is running" in said and server.version() == "0.0.10" and booked(), said
    done("a version that breaks after it changed the database: the printed commands bring everything back")


def main() -> int:
    home = Path(tempfile.mkdtemp(prefix=f"{NAME}-"))
    server = Server(home / "server", NAME, PORT, image=NOWHERE)
    try:
        check(home, server)
        print("Everything works.")
        return 0
    except (AssertionError, OSError, subprocess.CalledProcessError) as ex:
        print(f"FAIL {type(ex).__name__}: {ex}")
        return 1
    finally:
        if server.folder.is_dir():
            server.remove()
        shutil.rmtree(home, ignore_errors=True)


if __name__ == "__main__":
    sys.exit(main())
