"""The health report leaves the clinic, so it must never name a patient (#77)."""
import asyncio
import json
import logging
from datetime import datetime

from aiohttp.test_utils import TestClient, TestServer

from bot.admin.auth import Auth
from bot.admin.store import SettingsStore
from bot.core.health import Health
from bot.core.messages import Outbound, Reply
from bot.storage import Storage
from bot.web.server import AdminApp
from helpers import dispatcher_for
from tests.test_plans_health import At, clinic

CHAT = "990000555"


class Broken:
    name = "telegram"

    async def send(self, out):
        raise RuntimeError(f"chat {out.chat} not found")       # the messenger's own text may name the chat too


def _health() -> Health:
    return Health(At(clinic("standard"), Storage(":memory:"), now=datetime(2030, 1, 7, 9, 0)), jobs_expected=False)


def _fail_two_messages(h: Health) -> None:
    d = dispatcher_for(h.engine)
    d.add(Broken())
    assert asyncio.run(d.send_all([Outbound("telegram", CHAT, Reply("x")), Outbound("gone", CHAT, Reply("x"))])) == 0


def test_an_undelivered_message_does_not_name_the_chat(caplog):
    h = _health()
    _fail_two_messages(h)
    errors = h.report()["recent_errors"]
    assert len(errors) == 2 and "RuntimeError" in errors[0]["message"]      # the provider still sees what kind of error
    assert CHAT not in json.dumps(errors) and CHAT not in caplog.text


def test_the_report_leaves_out_the_values_of_any_warning():
    h = _health()
    logging.getLogger("dental-bot").warning("Something about %s failed: %s", "Aman Amanow", ValueError("+99365000000"))
    assert h.report()["recent_errors"][-1]["message"] == "Something about … failed: ValueError"
    logging.getLogger("dental-bot").warning("100% plain")
    assert h.report()["recent_errors"][-1]["message"] == "100% plain"


def test_the_public_health_address_answers_only_the_status(tmp_path):
    h = _health()

    async def ask():
        app = AdminApp(SettingsStore(path=tmp_path / "doctor.json"), Auth(), site_dir=tmp_path / "site", uploads_dir=tmp_path / "up", health=h.report).app()
        async with TestClient(TestServer(app)) as client:
            ok = await client.get("/health")
            first = ok.status, await ok.json()
            h.engine.db.db.close()
            down = await client.get("/health")
            return first, (down.status, await down.json())
    assert asyncio.run(ask()) == ((200, {"status": "ok"}), (503, {"status": "down"}))
