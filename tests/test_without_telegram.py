"""The website, the chat and the reminders work while Telegram cannot be reached, or without a bot at all (#82)."""
import asyncio
import json
import os
import re
import signal
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime, timedelta

import pytest
from aiohttp import web

from bot import jobs
from bot.channels import ChannelDown, telegram_link
from bot.channels.telegram import TelegramChannel
from bot.channels.telegram_link import TelegramLink
from bot.config import ROOT
from bot.core.health import Health
from bot.core.messages import Outbound, Reply
from bot.storage import Storage
from helpers import dispatcher_for
from tests.test_plans_health import At, clinic

TOKEN = "123456789:" + "A" * 35
NOW = datetime(2030, 1, 7, 9, 0)


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class FakeTelegram:
    """The Bot API on this computer, as far as the bot needs it."""

    def __init__(self, port, token_ok=True):
        self.port, self.token_ok, self.sent, self.runner = port, token_ok, [], None

    async def answer(self, request):
        method = request.path.rsplit("/", 1)[1]
        if not self.token_ok:
            return web.json_response({"ok": False, "error_code": 401, "description": "Unauthorized"}, status=401)
        if method == "getMe":
            result = {"id": 1, "is_bot": True, "first_name": "Demo", "username": "DemoBot"}
        elif method == "getUpdates":
            await asyncio.sleep(0.05)
            result = []
        elif method == "sendMessage":
            self.sent.append(dict(await request.post())["text"])
            result = {"message_id": 1, "date": 0, "chat": {"id": 7, "type": "private"}, "text": "x"}
        else:
            result = True
        return web.json_response({"ok": True, "result": result})

    async def start(self):
        app = web.Application()
        app.router.add_route("*", "/{path:.*}", self.answer)
        self.runner = web.AppRunner(app, shutdown_timeout=0.1)
        await self.runner.setup()
        await web.TCPSite(self.runner, "127.0.0.1", self.port).start()

    async def stop(self):
        await self.runner.cleanup()


class Bot:
    def __init__(self, port, monkeypatch):
        monkeypatch.setattr(telegram_link, "FIRST_PAUSE", 0.05)
        self.now = [1000.0]
        self.engine = At(clinic("standard"), Storage(":memory:"), [("telegram", "7")], now=NOW)
        self.d = dispatcher_for(self.engine)
        self.channel = TelegramChannel(self.engine, self.d)
        self.link = TelegramLink(TOKEN, self.channel, base_url=f"http://127.0.0.1:{port}/bot", clock=lambda: self.now[0])
        self.health = Health(self.engine, jobs_expected=False, telegram=self.link.report)


async def until(check, seconds=10):
    end = time.monotonic() + seconds
    while not check():
        assert time.monotonic() < end, "waited too long"
        await asyncio.sleep(0.02)


# ---------- the connection ----------
def test_telegram_connects_later_and_the_waiting_messages_go_out(monkeypatch, caplog):
    port = free_port()
    bot, server = Bot(port, monkeypatch), FakeTelegram(port)

    async def scenario():
        task = asyncio.create_task(bot.link.run())
        await asyncio.sleep(0.3)                                        # several tries, all refused by the closed port
        assert bot.health.report()["telegram"] == "unreachable"
        assert await bot.d.send_all([Outbound("telegram", "7", Reply("New booking"))]) == 0
        await server.start()
        await until(lambda: bot.link.report()[0] == "connected")
        bot.engine._now += timedelta(minutes=5)
        assert await bot.d.deliver() == 1 and server.sent == ["New booking"]
        await bot.link.close()
        task.cancel()
        await server.stop()
    asyncio.run(scenario())
    warnings = [r.getMessage() for r in caplog.records if r.levelname == "WARNING"]
    assert len([w for w in warnings if "cannot be reached" in w]) == 1 and TOKEN not in caplog.text


def test_a_lost_connection_shows_and_comes_back(monkeypatch):
    port = free_port()
    bot, server = Bot(port, monkeypatch), FakeTelegram(port)

    async def scenario():
        await server.start()
        task = asyncio.create_task(bot.link.run())
        await until(lambda: bot.link.report()[0] == "connected")
        await server.stop()
        await asyncio.sleep(0.3)
        bot.now[0] += 400
        report = bot.health.report()
        assert report["telegram"] == "unreachable" and "Telegram cannot be reached" in report["problems"]
        server.runner = None
        await server.start()
        await until(lambda: bot.link.report()[0] == "connected")
        assert bot.health.report()["problems"] == []
        await bot.link.close()
        task.cancel()
        await server.stop()
    asyncio.run(scenario())


def test_a_wrong_token_is_reported_and_not_tried_again(monkeypatch, caplog):
    port = free_port()
    bot, server = Bot(port, monkeypatch), FakeTelegram(port, token_ok=False)

    async def scenario():
        await server.start()
        await asyncio.wait_for(bot.link.run(), 5)                       # returns instead of trying for ever
        await bot.link.close()
        await server.stop()
    asyncio.run(scenario())
    report = bot.health.report()
    assert report["telegram"] == "refused" and "Telegram refused the bot token" in report["problems"]
    assert TOKEN not in caplog.text and TOKEN not in json.dumps(report)


def test_a_token_withdrawn_later_is_reported_too(monkeypatch, caplog):
    port = free_port()
    bot, server = Bot(port, monkeypatch), FakeTelegram(port)

    async def scenario():
        await server.start()
        task = asyncio.create_task(bot.link.run())
        await until(lambda: bot.link.report()[0] == "connected")
        server.token_ok = False
        await until(lambda: bot.link.report()[0] == "refused")
        await bot.link.close()
        task.cancel()
        await server.stop()
    asyncio.run(scenario())
    assert TOKEN not in caplog.text


def test_nothing_is_sent_before_telegram_is_connected(monkeypatch):
    bot = Bot(free_port(), monkeypatch)
    with pytest.raises(ChannelDown):
        asyncio.run(bot.channel.send(Outbound("telegram", "7", Reply("x"))))


def test_a_short_break_is_not_a_problem(monkeypatch):
    bot = Bot(free_port(), monkeypatch)
    bot.now[0] += 200
    assert bot.health.report()["problems"] == []


def test_health_without_a_bot():
    engine = At(clinic("standard"), Storage(":memory:"), now=NOW)
    report = Health(engine, jobs_expected=False, telegram=lambda: ("off", 0)).report()
    assert report["telegram"] == "off" and report["status"] == "ok"
    assert Health(engine, jobs_expected=False).report()["telegram"] is None       # `python -m bot health` cannot know


# ---------- background work ----------
def test_one_failing_job_does_not_stop_the_others(monkeypatch):
    engine = At(clinic("standard"), Storage(":memory:"), [("telegram", "7")], now=NOW.replace(hour=8))
    engine.c["booking"]["daily_summary_time"] = "08:00"
    d = dispatcher_for(engine)
    monkeypatch.setattr(engine, "plan_notice", lambda now: 1 / 0)
    d.put([Outbound("gone", "7", Reply("x"))])
    asyncio.run(jobs.minute(engine, d)())
    states = [r["state"] for r in engine.db.db.execute("SELECT state FROM send_queue ORDER BY id")]
    assert states == ["refused", "refused"]                             # the old message and the summary were both tried


def test_a_job_that_fails_runs_again():
    runs = []

    async def work():
        runs.append(1)
        raise RuntimeError("odd")

    async def scenario():
        task = asyncio.create_task(jobs.every(0.01, work, first=0))
        await until(lambda: len(runs) >= 3)
        task.cancel()
    asyncio.run(scenario())


def test_the_morning_summary_is_sent_once_and_not_hours_late():
    engine = At(clinic("standard"), Storage(":memory:"), [("telegram", "7")], now=NOW.replace(hour=7, minute=59))
    engine.c["booking"]["daily_summary_time"] = "08:00"
    assert engine.morning_due() == []
    engine._now = NOW.replace(hour=8, minute=3)                         # the bot was busy or starting at 08:00
    assert len(engine.morning_due()) == 1 and engine.morning_due() == []
    engine._now = NOW.replace(hour=11) + timedelta(days=1)
    assert engine.morning_due() == []                                   # started at 11:00: no morning message
    engine._now = NOW.replace(hour=8) + timedelta(days=2)
    assert len(engine.morning_due()) == 1
    engine.owners = []
    engine._now += timedelta(days=1)
    assert engine.morning_due() == []


# ---------- the whole program ----------
class Program:
    """`python -m bot` in its own folder. Every https request goes to a closed port, like a blocked Telegram."""

    def __init__(self, tmp_path, **env):
        self.port = free_port()
        self.base = f"http://127.0.0.1:{self.port}"
        self.log = tmp_path / "log.txt"
        blocked = "http://127.0.0.1:9"
        full = {**os.environ, "DATA_DIR": str(tmp_path), "DB_PATH": str(tmp_path / "c.db"), "WEB_PORT": str(self.port),
                "HEALTH_PORT": "", "MONITOR_URL": "", "TELEGRAM_BOT_TOKEN": "", "OWNER_CHAT_ID": "",
                "HTTPS_PROXY": blocked, "https_proxy": blocked, "ALL_PROXY": blocked, "PYTHONUNBUFFERED": "1", **env}
        with open(self.log, "w") as out:
            self.p = subprocess.Popen([sys.executable, "-m", "bot"], cwd=ROOT, env=full, stdout=out, stderr=subprocess.STDOUT)

    def __enter__(self):
        end = time.monotonic() + 30
        while time.monotonic() < end and self.p.poll() is None:
            try:
                self.get("/health")
                return self
            except OSError:
                time.sleep(0.1)
        self.p.kill()
        raise AssertionError("the website did not open:\n" + self.log.read_text())

    def __exit__(self, *a):
        if self.p.poll() is None:
            self.p.kill()
        self.p.wait()

    def get(self, path):
        try:
            with urllib.request.urlopen(self.base + path, timeout=5) as r:
                return r.status, r.read().decode()
        except urllib.error.HTTPError as e:
            return e.code, e.read().decode()

    def chat(self, token=None, **body):
        req = urllib.request.Request(self.base + "/chat/api/send", json.dumps({"lang": "en", **body}).encode(),
                                     {"Content-Type": "application/json", **({"X-Chat-Token": token} if token else {})})
        with urllib.request.urlopen(req, timeout=5) as r:
            return json.load(r)

    def book(self) -> str:
        """A whole booking through the website chat. Returns the last answer."""
        a = self.chat(action="svc:consult")
        token = a["token"]
        early = next(b["action"] for r in a["replies"] for row in r["buttons"] for b in row if b.get("action", "").startswith("early:"))
        for step in ({"action": early}, {"text": "Demo Patient"}, {"text": "+99361000000"}, {"action": "confirm"}):
            a = self.chat(token, **step)
        return a["replies"][0]["html"]


def test_with_telegram_blocked_the_website_opens_and_takes_a_booking(tmp_path):
    with Program(tmp_path, TELEGRAM_BOT_TOKEN=TOKEN, OWNER_CHAT_ID="7") as bot:
        status, page = bot.get("/")
        assert status == 200 and "Karayeva" in page
        assert "booked" in bot.book().lower()
        db = Storage(tmp_path / "c.db")
        assert [r["name"] for r in db.all_appointments()] == ["Demo Patient"]
        assert db.db.execute("SELECT COUNT(*) FROM send_queue WHERE state = 'waiting'").fetchone()[0] == 1   # the doctor's alert
        db.db.close()
        asyncio.run(until(lambda: "/admin/new-password?t=" in bot.log.read_text()))      # /admin in the bot cannot work now
        bot.p.send_signal(signal.SIGTERM)
        assert bot.p.wait(10) == 0
    assert TOKEN not in bot.log.read_text() and "Traceback" not in bot.log.read_text()


def test_without_a_token_the_website_takes_bookings_and_the_setup_page_is_there(tmp_path):
    with Program(tmp_path) as bot:
        assert bot.get("/health") == (200, '{"status": "ok"}')
        assert "booked" in bot.book().lower()
        log = bot.log.read_text()
        assert bot.get(re.search(r"/setup\?code=\S+", log).group())[0] == 200 and bot.get("/setup?code=guess")[0] == 403
        assert bot.get(re.search(r"/admin/new-password\?t=\S+", log).group())[0] == 200 and "/claim" not in log
