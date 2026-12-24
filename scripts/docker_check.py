#!/usr/bin/env python3
"""Does the kit work in a container, and does its data survive? Runs in CI, and by hand: python scripts/docker_check.py

Copies the repository into a temporary folder, as on a clean server, and goes through what a provider and a patient do.
Its containers, volumes and image have their own names and are removed at the end; an installation on the same machine is
not touched. Needs Docker with Compose, and nothing else. With --keep-image the image that was tried stays (for a release)."""
from __future__ import annotations

import http.client
import json
import os
import re
import shutil
import ssl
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
HTTP, HTTPS = "8097", "8096"             # instead of 80 and 443, which may be taken on this machine
SAFE_URL = f"https://localhost:{HTTPS}"  # for this name Caddy makes the certificate itself
PASSWORD = "only for this check 123"
PHONE = "+99312000000"
SECRET = "must-not-be-in-the-image"


class Kit:
    """The kit in its own Compose project."""

    def __init__(self, folder: Path, name: str = "kit-check", port: str = PORT, image: str | None = None):
        self.folder, self.image = folder, image or name
        clean = {k: v for k, v in os.environ.items() if k in ("PATH", "HOME", "DOCKER_HOST", "DOCKER_CONFIG", "DOCKER_CONTEXT")}
        self.env = {**clean, "COMPOSE_PROJECT_NAME": name, "KIT_IMAGE": self.image, "KIT_PORT": port}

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

    def remove(self, images: bool = True) -> None:
        """Its containers and volumes, and the images that were built for it. Nothing else on this machine."""
        subprocess.run(["docker", "compose", "down", "--volumes"], cwd=self.folder, env=self.env, capture_output=True)
        own = subprocess.run(["docker", "image", "ls", "--format", "{{.Repository}}:{{.Tag}}", self.image], env=self.env, capture_output=True, text=True).stdout.split()
        if images and own:
            subprocess.run(["docker", "image", "rm", *own], env=self.env, capture_output=True)


class Visitor:
    """Someone with a browser: keeps cookies and the chat's token."""

    def __init__(self, url: str = URL, trusts: str | None = None):
        self.url, self.token, self.cookies = url, "", CookieJar()
        tls = urllib.request.HTTPSHandler(context=ssl.create_default_context(cadata=trusts))
        self.open = urllib.request.build_opener(tls, urllib.request.HTTPCookieProcessor(self.cookies)).open

    def get(self, path: str) -> str:
        return self.open(self.url + path, timeout=10).read().decode()

    def post(self, path: str, **form: str) -> str:
        return self.open(self.url + path, urllib.parse.urlencode(form).encode(), timeout=30).read().decode()

    def wrong_password(self, pretends: str) -> int:
        """The status of the answer to a wrong password, from someone who says to be at the address `pretends`."""
        ask = urllib.request.Request(self.url + "/admin/login", b"password=wrong", {"X-Forwarded-For": pretends})
        try:
            return self.open(ask, timeout=10).status
        except urllib.error.HTTPError as ex:
            return ex.code

    def chat(self, **say: str) -> list[dict]:
        head = {"Content-Type": "application/json", **({"X-Chat-Token": self.token} if self.token else {})}
        got = json.load(self.open(urllib.request.Request(self.url + "/chat/api/send", json.dumps({"lang": "en", **say}).encode(), head), timeout=10))
        self.token = got.get("token") or self.token
        return got["replies"]


def buttons(replies: list[dict]) -> list[str]:
    return re.findall(r'"action": "([^"]+)"', json.dumps(replies))


def press(patient: Visitor, replies: list[dict], start: str) -> list[dict]:
    found = [a for a in buttons(replies) if a.startswith(start)]
    assert found, f"no button {start!r} in {buttons(replies)}"
    return patient.chat(action=found[0])


def book(patient: Visitor) -> None:
    replies = press(patient, patient.chat(action="book"), "svc:")
    replies = press(patient, replies, "early:")
    patient.chat(text="Docker Demo")
    replies = patient.chat(text="+99361000000")
    press(patient, replies, "confirm")
    assert any(a.startswith("cxl:") for a in buttons(patient.chat(action="my")))


def copy_repository(to: Path, own_files: bool = True) -> None:
    """The files of the project. With `own_files` also what lies around on a real server and must not get into the image."""
    names = subprocess.run(["git", "ls-files", "-co", "--exclude-standard", "-z"], cwd=ROOT, capture_output=True, text=True, check=True).stdout
    for name in filter(None, names.split("\0")):
        if (ROOT / name).is_file():
            (to / name).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy(ROOT / name, to / name)
    if not own_files:
        return
    (to / ".env").write_text(f"INSTANCE_ID={SECRET}\nDB_PATH=/somewhere/else.db\nWEB_HOST=127.0.0.1\n", encoding="utf-8")    # as without Docker
    (to / "data").mkdir()
    (to / "data" / "clinic.db").write_text(SECRET, encoding="utf-8")


class Steps:
    """Prints each step that worked, with the time it took."""

    def __init__(self):
        self.since = time.monotonic()

    def __call__(self, what: str) -> None:
        print(f"ok   {what} ({time.monotonic() - self.since:.0f} s)", flush=True)
        self.since = time.monotonic()


def check(kit: Kit) -> Visitor:
    """The kit without a domain. Returns the patient, whose booking is still there."""
    done = Steps()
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
    book(patient)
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
    return patient


def _login(*where: str) -> Visitor:
    v = Visitor(*where)
    v.post("/admin/login", password=PASSWORD)
    return v


# a wrong password from another machine (the app's container), through Caddy
ELSEWHERE = """import socket, ssl
c = ssl._create_unverified_context().wrap_socket(socket.create_connection(("caddy", 443), 5), server_hostname="localhost")
c.sendall(b"POST /admin/login HTTP/1.1\\r\\nHost: localhost\\r\\nContent-Type: application/x-www-form-urlencoded\\r\\nContent-Length: 14\\r\\nConnection: close\\r\\n\\r\\npassword=wrong")
print(c.recv(100).split()[1].decode())"""


def check_https(kit: Kit, patient: Visitor) -> None:
    """One more line in .env turns HTTPS on, for an installation that already has its bookings."""
    done = Steps()
    assert kit.compose("ps", "--services").split() == ["app"], "Caddy runs without a domain"
    with (kit.folder / ".env").open("a", encoding="utf-8") as f:
        f.write("DOMAIN=localhost\n")
    services = json.loads(kit.compose("config", "--format", "json"))["services"]
    doors = {(p.get("host_ip"), p["published"]) for s in services.values() for p in s.get("ports", [])}
    assert doors == {("127.0.0.1", PORT), ("0.0.0.0", "80"), ("0.0.0.0", "443")}, doors
    (kit.folder / "compose.override.yaml").write_text(
        f'services: {{caddy: {{ports: !override ["127.0.0.1:{HTTP}:80", "127.0.0.1:{HTTPS}:443"]}}}}\n', encoding="utf-8")
    kit.compose("up", "-d", "--wait", "--wait-timeout", "90")
    root = "/data/caddy/pki/authorities/local/root.crt"
    ca = kit.compose("exec", "-T", "caddy", "sh", "-c", f"for i in 1 2 3 4 5 6 7 8 9; do [ -s {root} ] && break; sleep 1; done; cat {root}")
    safe = (SAFE_URL, ca)
    assert "<html" in Visitor(*safe).get("/")
    plain = http.client.HTTPConnection("127.0.0.1", int(HTTP), timeout=10)
    plain.request("GET", "/", headers={"Host": "localhost"})
    assert (plain.getresponse().getheader("Location") or "").startswith("https://localhost"), "http does not lead to https"
    assert "https://localhost/admin/new-password?t=" in kit.bot("password-link"), "the doctor's links do not have the public address"
    done("one line turns HTTPS on: only 80 and 443 are open, and http leads to https")

    doctor = _login(*safe)
    assert [c.secure for c in doctor.cookies] == [True], "the cookie of the admin panel is not Secure"
    page = doctor.get("/admin/bookings")
    booking = re.search(r'name="appt" value="(\d+)"><input type="hidden" name="do" value="cancel"', page)
    csrf = re.search(r'name="csrf" value="([^"]+)"', page)
    assert booking and csrf, "the booking is not in the panel"
    patient.url, patient.open = SAFE_URL, Visitor(*safe).open
    head = {"X-Chat-Token": patient.token}
    seen = json.load(patient.open(urllib.request.Request(SAFE_URL + "/chat/api/inbox", headers=head), timeout=10))["messages"]
    after = max((m["id"] for m in seen), default=0)
    with patient.open(urllib.request.Request(f"{SAFE_URL}/chat/api/stream?after={after}", headers=head), timeout=8) as stream:
        assert stream.readline().startswith(b"retry"), "the stream does not open"
        sent = time.monotonic()
        doctor.post("/admin/bookings/action", csrf=csrf[1], appt=booking[1], do="cancel", reason="Docker check")
        while b"Docker check" not in (line := stream.readline()):
            assert line and not line.startswith(b": ping"), "the message did not come through"
        assert time.monotonic() - sent < 5, "the message was held back on the way"
    done("the doctor's cookie is Secure, and a message reaches the open chat at once")

    tries = [Visitor(*safe).wrong_password(f"198.51.100.{n}") for n in range(6)]
    assert tries == [403] * 5 + [429], f"made-up addresses get around the limit: {tries}"
    other = kit.compose("exec", "-T", "app", "python", "-c", ELSEWHERE).strip()
    assert other == "403", f"one visitor's wrong passwords lock out the others: {other}"
    done("a made-up address does not get around the password limit, and others are not locked out")

    kit.compose("down")
    kit.compose("up", "-d", "--wait", "--wait-timeout", "90")
    assert kit.compose("exec", "-T", "caddy", "cat", root) == ca, "the certificates are gone"
    done("the certificates are kept")


def main() -> int:
    folder = Path(tempfile.mkdtemp(prefix="kit-check-"))
    kit = Kit(folder)
    try:
        copy_repository(folder)
        check_https(kit, check(kit))
        print("Everything works.")
        return 0
    except (AssertionError, urllib.error.URLError, OSError) as ex:
        print(f"FAIL {type(ex).__name__}: {ex}")
        with_logs = subprocess.run(["docker", "compose", "logs", "--tail", "30"], cwd=folder, env=kit.env, capture_output=True, text=True)
        print(with_logs.stdout[-3000:])
        return 1
    finally:
        kit.remove(images="--keep-image" not in sys.argv)
        shutil.rmtree(folder, ignore_errors=True)


if __name__ == "__main__":
    sys.exit(main())
