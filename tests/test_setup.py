"""First run: secrets file, /claim, and the setup page (Telegram getMe faked)."""
import asyncio
import json
import os
import stat
from datetime import datetime, timedelta

from aiohttp.test_utils import TestClient, TestServer

from bot.admin.auth import Auth
from bot.admin.secrets import ClaimCode, Secrets
from bot.admin.store import SettingsStore
from bot.config import load_clinic
from bot.core import Engine, Incoming
from bot.storage import Storage
from bot.web.server import AdminApp
from bot.web.setup import SetupApp

TOKEN = "123456789:" + "A" * 35


def test_secrets_file_is_private_and_merges(tmp_path, monkeypatch):
    monkeypatch.delenv("TELEGRAM_BOT_TOKEN", raising=False)
    s = Secrets(tmp_path / "secrets.json")
    s.update(telegram_token=TOKEN)
    s.update(owner_chat_id="900")
    assert s.token() == TOKEN and s.owner() == "900"
    assert stat.S_IMODE(os.stat(tmp_path / "secrets.json").st_mode) == 0o600
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "1:env")
    assert s.token() == "1:env"                                   # the environment wins


def test_claim_code_once_case_insensitive_and_expiring():
    now = [datetime(2030, 1, 1, 9)]
    c = ClaimCode(clock=lambda: now[0])
    assert not c.check("WRONG") and c.check(c.code.lower()) and not c.check(c.code)
    d = ClaimCode.restore("ABCDEFGH", (now[0] + timedelta(minutes=30)).isoformat(), clock=lambda: now[0])
    now[0] += timedelta(minutes=31)
    assert not d.check("ABCDEFGH")


def test_doctor_claims_the_bot():
    e = Engine(load_clinic(), Storage(":memory:"))
    saved = []
    e.claim, e.on_owner = ClaimCode(), lambda ch, chat: saved.append((ch, chat))
    code = e.claim.code
    assert "not valid" in e.handle(Incoming("telegram", "5", "5", text="/claim NOPE1234")).replies[0].text
    assert "owner" in e.handle(Incoming("telegram", "900", "900", text=f"/claim {code}")).replies[0].text
    assert e.owners == [("telegram", "900")] and saved == [("telegram", "900")]
    assert "not valid" in e.handle(Incoming("telegram", "6", "6", text=f"/claim {code}")).replies[0].text   # only once
    assert "only for the doctor" not in e.handle(Incoming("telegram", "900", "900", text="/stats")).replies[0].text  # now the owner


def test_setup_page_connects_the_bot(tmp_path):
    done = []

    async def fake_get_me(token):
        return "KarayevaDentBot" if token == TOKEN else None

    store = SettingsStore(path=tmp_path / "doctor.json")
    secrets = Secrets(tmp_path / "secrets.json")
    setup = SetupApp(store, secrets, get_me=fake_get_me, on_done=lambda: done.append(1))

    app = AdminApp(store, Auth(), site_dir=tmp_path / "site", uploads_dir=tmp_path / "up", setup=setup).app()

    async def scenario():
        async with TestClient(TestServer(app)) as c:
            assert (await c.get("/setup?code=guess")).status == 403
            r = await c.get(f"/setup?code={setup.code}")
            assert r.status == 200 and r.headers["Referrer-Policy"] == "no-referrer" and r.headers["Cache-Control"] == "no-store"
            r = await c.post("/setup", data={"code": setup.code, "token": "not a token"})
            assert r.status == 400 and "does not look like" in await r.text()
            r = await c.post("/setup", data={"code": setup.code, "token": "123456789:" + "B" * 35})
            assert r.status == 400 and "did not accept" in await r.text()
            r = await c.post("/setup", data={"code": setup.code, "token": TOKEN})
            html = await r.text()
            assert r.status == 200 and "@KarayevaDentBot" in html and "/claim " in html
            assert (await c.get(f"/setup?code={setup.code}")).status == 403      # closed after success
            await asyncio.sleep(1.1)
    asyncio.run(scenario())
    saved = json.loads((tmp_path / "secrets.json").read_text())
    assert saved["telegram_token"] == TOKEN and len(saved["claim_code"]) == 8
    assert store.load_raw()["telegram_bot_username"] == "KarayevaDentBot" and done == [1]
