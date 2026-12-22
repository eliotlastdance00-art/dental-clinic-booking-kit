"""Website chat settings in the admin panel (issue #30): switch and greeting, live after saving without a restart."""
import asyncio
import copy
import re

import pytest
from aiohttp import CookieJar
from aiohttp.test_utils import TestClient, TestServer

from bot.admin import forms as F
from bot.admin.auth import Auth
from bot.admin.store import SettingsStore
from bot.channels import Dispatcher
from bot.channels.webchat import WebChatChannel
from bot.config import ConfigError, load_clinic, resolve, validate
from bot.core.plans import web_chat_on, web_chat_settings
from bot.web.server import AdminApp
from bot.storage import Storage
from test_webchat import Clock, Sent


def test_defaults_keep_the_chat_on_with_the_standard_greeting():
    c = load_clinic()
    assert web_chat_settings(c) == {"enabled": True, "greeting": {}}
    assert web_chat_on(c)                                     # demo plan includes it
    assert not web_chat_on({**c, "web_chat": {"enabled": False}})
    standard = resolve({**{k: v for k, v in c.items() if k != "features"}, "plan": "standard"})
    assert not web_chat_on({**standard, "web_chat": {"enabled": True}})   # the switch cannot add what the plan lacks


@pytest.mark.parametrize("bad", [{"enabled": "yes"}, {"greeting": {"de": "Hallo"}}, {"greeting": {"en": "x" * 601}}, "on"])
def test_bad_chat_settings_are_refused(bad):
    with pytest.raises(ConfigError, match="web_chat"):
        validate({**load_clinic(), "web_chat": bad})


def test_greeting_form_keeps_line_breaks_and_needs_the_main_language():
    raw = {"languages": ["en", "ru", "tk"]}
    new, errors = F.apply_chat(raw, F.SimpleForm({"enabled": "on", "greeting_en": "Hello!\n\n\n\nBook  below.", "greeting_ru": "Привет!",
                                                  "greeting_tk": "Salam!"}))
    assert not errors and new["web_chat"] == {"enabled": True, "greeting": {"en": "Hello!\n\nBook below.", "ru": "Привет!", "tk": "Salam!"}}
    new, errors = F.apply_chat(raw, F.SimpleForm({"greeting_en": "Only English"}))      # #52: others fall back to it
    assert not errors and new["web_chat"]["greeting"] == {"en": "Only English"}
    _, errors = F.apply_chat(raw, F.SimpleForm({"greeting_ru": "Только русский"}))
    assert errors == {"greeting_en": "main_required"}
    new, errors = F.apply_chat(raw, F.SimpleForm({}))
    assert not errors and new["web_chat"] == {"enabled": False}          # unticked box = off, empty = standard greeting
    _, errors = F.apply_chat(raw, F.SimpleForm({"enabled": "on", "greeting_en": "x" * 601, "greeting_ru": "a", "greeting_tk": "b"}))
    assert errors == {"greeting_en": "too_long"}


def _greeting(engine, chat):
    async def go():
        token = (await chat.handle(None, {"action": "lang:en"}, "10.0.0.1")).token
        return (await chat.handle(token, {"action": "menu"}, "10.0.0.1")).replies[0]["html"]
    return asyncio.run(go())


def test_admin_change_is_live_without_a_restart(tmp_path):
    """Save in the admin panel → the running engine reloads → the chat API and the greeting change at once."""
    store = SettingsStore(path=tmp_path / "doctor.json")
    engine = Clock(store.resolved(), Storage(":memory:"), owners=[("telegram", "900")])
    dispatcher = Dispatcher()
    dispatcher.add(Sent())
    chat = WebChatChannel(engine, dispatcher)
    rebuilt = []
    store.on_saved = lambda resolved: (engine.reload(resolved), rebuilt.append(resolved))   # what bot/__main__.py wires
    site = tmp_path / "site"
    site.mkdir()
    auth = Auth()
    app = AdminApp(store, auth, site_dir=site, uploads_dir=tmp_path / "u", chat=chat).app()
    assert "Dr. Leyla Karayeva" in _greeting(engine, chat)                 # standard greeting

    async def s(client):
        assert (await client.get(f"/admin/login?t={auth.new_link_token()}", allow_redirects=False)).status == 303
        page = await (await client.get("/admin/chat")).text()
        assert 'name="enabled" value="on" checked' in page and 'name="greeting_tk"' in page
        csrf = re.search(r'name="csrf" value="([^"]+)"', page).group(1)
        form = {"csrf": csrf, "enabled": "on", "greeting_en": "Hi! I am <b>Leyla</b>.\nBook below.", "greeting_ru": "Здравствуйте!",
                "greeting_tk": "Salam!"}
        r = await client.post("/admin/chat", data=form, allow_redirects=False)
        assert r.status == 303
        assert (await client.post("/chat/api/send", json={"action": "menu"})).status == 200
        form = {"csrf": csrf, "greeting_en": "", "greeting_ru": "", "greeting_tk": ""}   # box unticked: off
        assert (await client.post("/admin/chat", data=form, allow_redirects=False)).status == 303
        assert (await client.post("/chat/api/send", json={"action": "menu"})).status == 404
        r = await client.post("/admin/chat", data={"csrf": csrf, "greeting_ru": "только ru"})      # no main language
        assert r.status == 400 and "aria-invalid" in await r.text()
    async def go():
        async with TestClient(TestServer(app), cookie_jar=CookieJar(unsafe=True)) as client:
            return await s(client)

    asyncio.run(go())
    assert rebuilt and rebuilt[0]["web_chat"]["greeting"]["en"].startswith("Hi!")
    assert rebuilt[-2]["web_chat"]["enabled"] is True and rebuilt[-1]["web_chat"] == {"enabled": False}
    assert len(rebuilt) == 2                                               # the refused form saved nothing
    assert not chat.enabled


def test_doctors_greeting_is_escaped_and_only_on_the_website(tmp_path):
    c = copy.deepcopy(load_clinic())
    c["web_chat"] = {"enabled": True, "greeting": {"en": "Hi! I am <b>Leyla</b>.\nBook below.", "ru": "Здравствуйте!", "tk": "Salam!"}}
    engine = Clock(c, Storage(":memory:"))
    dispatcher = Dispatcher()
    chat = WebChatChannel(engine, dispatcher)
    html = _greeting(engine, chat)
    assert html.startswith("Hi! I am &lt;b&gt;Leyla&lt;/b&gt;.\nBook below.")
    from bot.core import Incoming
    tg = engine.handle(Incoming("telegram", "5", "5", action="lang:en")).replies[0].text
    assert "Dr. Leyla Karayeva" in tg and "Hi! I am" not in tg            # Telegram keeps the standard greeting
