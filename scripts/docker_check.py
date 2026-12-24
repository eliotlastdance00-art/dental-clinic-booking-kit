#!/usr/bin/env python3
"""Does the kit work in a container, and does its data survive? Runs in CI, and by hand: python scripts/docker_check.py

Copies the repository into a temporary folder, as on a clean server, and goes through what a provider and a patient do.
Its containers, volumes and image have their own names and are removed at the end; an installation on the same machine is
not touched. Needs Docker with Compose, and nothing else."""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
from http.cookiejar import CookieJar
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PORT = "8098"
URL = f"http://127.0.0.1:{PORT}"
PASSWORD = "only for this check 123"
PHONE = "+99312000000"
SECRET = "must-not-be-in-the-image"


class Kit:
    """The kit in its own Compose project."""

    def __init__(self, folder: Path):
        self.folder = folder
        clean = {k: v for k, v in os.environ.items() if k in ("PATH", "HOME", "DOCKER_HOST", "DOCKER_CONFIG", "DOCKER_CONTEXT")}
        self.env = {**clean, "COMPOSE_PROJECT_NAME": "kit-check", "KIT_IMAGE": "kit-check", "KIT_PORT": PORT}

    def compose(self, *args: str, ok: bool = True) -> str:
        r = subprocess.run(["docker", "compose", *args], cwd=self.folder, env=self.env, capture_output=True, text=True)
        if ok and r.returncode:
            raise AssertionError(f"docker compose {' '.join(args)}: exit {r.returncode}\n{r.stdout[-1500:]}{r.stderr[-1500:]}")
        if not ok and not r.returncode:
            raise AssertionError(f"docker compose {' '.join(args)} should have failed:\n{r.stdout[-1500:]}")
        return r.stdout + r.stderr

    def bot(self, *args: str) -> str:
        return self.compose("exec", "-T", "app", "python", "-m", "bot", *args)

    def once(self, *args: str, ok: bool = True) -> str:
        return self.compose("run", "--rm", "-T", "app", "python", "-m", "bot", *args, ok=ok)

    def shell(self, line: str) -> str:
        return self.compose("exec", "-T", "app", "sh", "-c", line).strip()


class Visitor:
    """Someone with a browser: keeps cookies and the chat's token."""

    def __init__(self):
        self.open = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(CookieJar())).open
        self.token = ""

    def get(self, path: str) -> str:
        return self.open(URL + path, timeout=10).read().decode()

    def post(self, path: str, **form: str) -> str:
        return self.open(URL + path, urllib.parse.urlencode(form).encode(), timeout=30).read().decode()

    def chat(self, **say: str) -> list[dict]:
        head = {"Content-Type": "application/json", **({"X-Chat-Token": self.token} if self.token else {})}
        got = json.load(self.open(urllib.request.Request(URL + "/chat/api/send", json.dumps({"lang": "en", **say}).encode(), head), timeout=10))
        self.token = got.get("token") or self.token
        return got["replies"]


def buttons(replies: list[dict]) -> list[str]:
    return re.findall(r'"action": "([^"]+)"', json.dumps(replies))


def press(patient: Visitor, replies: list[dict], start: str) -> list[dict]:
    found = [a for a in buttons(replies) if a.startswith(start)]
    assert found, f"no button {start!r} in {buttons(replies)}"
    return patient.chat(action=found[0])


def copy_repository(to: Path) -> None:
    names = subprocess.run(["git", "ls-files", "-co", "--exclude-standard", "-z"], cwd=ROOT, capture_output=True, text=True, check=True).stdout
    for name in filter(None, names.split("\0")):
        if (ROOT / name).is_file():
            (to / name).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy(ROOT / name, to / name)
    (to / ".env").write_text(f"INSTANCE_ID={SECRET}\nDB_PATH=/somewhere/else.db\nWEB_HOST=127.0.0.1\n", encoding="utf-8")    # as without Docker
    (to / "data").mkdir()
    (to / "data" / "clinic.db").write_text(SECRET, encoding="utf-8")


def check(kit: Kit) -> None:
    def done(what: str, since: list[float] = [time.monotonic()]) -> None:  # noqa: B006
        print(f"ok   {what} ({time.monotonic() - since[0]:.0f} s)", flush=True)
        since[0] = time.monotonic()

    kit.compose("build", "--quiet")
    done("the image is built")
    kit.compose("up", "-d", "--wait", "--wait-timeout", "90")
    assert '"Health":"healthy"' in kit.compose("ps", "--format", "json"), "Docker does not check whether it is alive"
    assert json.loads(Visitor().get("/health"))["status"] == "ok"
    assert kit.compose("port", "app", "8080").strip() == f"127.0.0.1:{PORT}", "it can be reached from other machines"
    done("one command starts it, and Docker sees it as healthy")

    assert kit.shell("id -u") not in ("", "0"), "it runs as root"
    assert kit.shell(f"grep -rls {SECRET} /app /home /root /tmp 2>/dev/null || true") == "", "the image has files that are not part of the kit"
    assert kit.shell("ls -A /app").split() == sorted(["bot", "config", "locales", "presets", "scripts", "site", "requirements.txt"], key=str), kit.shell("ls -A /app")
    assert kit.shell("touch /var/tmp/x 2>/dev/null || echo refused") == "refused", "it can write outside the data folder"
    rights = dict(line.split(":\t") for line in kit.shell("grep -E '^(CapBnd|NoNewPrivs)' /proc/1/status").splitlines())
    assert int(rights["CapBnd"], 16) == 0 and rights["NoNewPrivs"] == "1", rights
    assert kit.shell("stat -c '%a %u' /data/clinic.db") == f"600 {kit.shell('id -u')}"
    assert SECRET in kit.bot("health"), "the settings from .env do not arrive"
    done("not root, no foreign files inside, only the data folder can be written")

    patient = Visitor()
    replies = press(patient, patient.chat(action="book"), "svc:")
    replies = press(patient, replies, "early:")
    patient.chat(text="Docker Demo")
    replies = patient.chat(text="+99361000000")
    press(patient, replies, "confirm")
    assert any(a.startswith("cxl:") for a in buttons(patient.chat(action="my")))
    done("a patient books in the website chat")

    link = re.search(r"http\S+/admin/new-password\?t=(\S+)", kit.bot("password-link"))
    assert link and link[0].startswith(URL), "the password link does not lead to this address"
    doctor = Visitor()
    doctor.post("/admin/new-password", t=link[1], new=PASSWORD, repeat=PASSWORD)
    page = doctor.get("/admin/contacts")
    fields = dict(re.findall(r'<input type="(?:tel|text|url|hidden)"[^>]*? name="([^"]+)" value="([^"]*)"', page))
    fields |= dict(re.findall(r'<input type="hidden" name="([^"]+)" value="([^"]*)"', page))
    assert PHONE not in doctor.get("/")
    doctor.post("/admin/contacts", **{**fields, "phone": PHONE})
    assert PHONE.removeprefix("+") in doctor.get("/"), "the website was not rebuilt (Node)"
    done("the doctor sets a password, saves a page, and the website follows")

    assert "Copy made: /backups/" in kit.bot("backup")
    refused = kit.once("restore", "latest", ok=False)
    assert "Stop the bot first" in refused, refused
    done("a copy is made, and a restore is refused while the kit runs")

    patient.chat(action=next(a for a in buttons(patient.chat(action="my")) if a.startswith("cxl:")))
    kit.compose("stop")
    assert '"ExitCode":0,' in kit.compose("ps", "--all", "--format", "json"), "it does not stop by itself, Docker had to kill it"
    kit.once("restore", "latest")
    kit.compose("down")
    kit.compose("up", "-d", "--wait", "--wait-timeout", "90")
    assert any(a.startswith("cxl:") for a in buttons(patient.chat(action="my"))), "the booking is gone"
    assert PHONE.removeprefix("+") in Visitor().get("/"), "the doctor's settings are gone"
    assert 'name="csrf"' in _login().get("/admin/contacts"), "the password is gone"
    done("the copy is restored, and everything is there in a new container")


def _login() -> Visitor:
    v = Visitor()
    v.post("/admin/login", password=PASSWORD)
    return v


def main() -> int:
    folder = Path(tempfile.mkdtemp(prefix="kit-check-"))
    kit = Kit(folder)
    try:
        copy_repository(folder)
        check(kit)
        print("Everything works.")
        return 0
    except (AssertionError, urllib.error.URLError, OSError) as ex:
        print(f"FAIL {type(ex).__name__}: {ex}")
        with_logs = subprocess.run(["docker", "compose", "logs", "--tail", "30"], cwd=folder, env=kit.env, capture_output=True, text=True)
        print(with_logs.stdout[-3000:])
        return 1
    finally:
        subprocess.run(["docker", "compose", "down", "--volumes"], cwd=folder, env=kit.env, capture_output=True)
        subprocess.run(["docker", "image", "rm", kit.env["KIT_IMAGE"]], env=kit.env, capture_output=True)
        shutil.rmtree(folder, ignore_errors=True)


if __name__ == "__main__":
    sys.exit(main())
