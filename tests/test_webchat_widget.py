"""The website chat end to end: the browser's ChatClient (site/js/chat/client.js, run by Node) books a visit
through the real HTTP server and then receives reminders over the stream, across a reconnect, each exactly once."""
import asyncio
import json
import shutil
from datetime import datetime, timedelta
from pathlib import Path

import pytest
from aiohttp import web

from bot.admin.auth import Auth
from bot.admin.store import SettingsStore
from bot.channels.webchat import hash_token
from bot.core.messages import Outbound, Reply
from bot.web import chat as chat_mod
from bot.web.server import AdminApp
from test_webchat import setup

ROOT = Path(__file__).resolve().parent.parent
NODE = shutil.which("node")


@pytest.mark.skipif(NODE is None, reason="Node 18+ is needed to run the browser client")
def test_widget_client_books_and_gets_reminders_across_a_reconnect(tmp_path, monkeypatch):
    monkeypatch.setattr(chat_mod, "STREAM_LIFETIME", 0.8)    # the server closes the stream; the client must reconnect
    monkeypatch.setattr(chat_mod, "HEARTBEAT", 0.2)
    engine, chat, tg = setup()
    connects = []
    watch = chat.watch
    chat.watch = lambda vid: (connects.append(vid), watch(vid))[1]    # one call per stream connection
    site = tmp_path / "site"
    site.mkdir()
    app = AdminApp(SettingsStore(path=tmp_path / "d.json", on_saved=lambda c: None), Auth(), site_dir=site,
                   uploads_dir=tmp_path / "u", chat=chat).app()

    async def go():
        runner = web.AppRunner(app)
        await runner.setup()
        site_ = web.TCPSite(runner, "127.0.0.1", 0)
        await site_.start()
        port = site_._server.sockets[0].getsockname()[1]
        proc = await asyncio.create_subprocess_exec(NODE, "tests/js/live_client.mjs", f"http://127.0.0.1:{port}/chat/api",
                                                    cwd=ROOT, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
        lines = []

        async def read_line():
            line = await asyncio.wait_for(proc.stdout.readline(), 15)
            lines.append(json.loads(line))
            return lines[-1]

        booked = await read_line()
        assert "booked" in booked, (booked, (await proc.stderr.read()).decode())
        rows = engine.db.all_appointments()
        assert len(rows) == 1 and rows[0]["channel"] == "webchat"
        chat_key = rows[0]["chat_key"]
        await asyncio.sleep(0.3)                              # stream connected
        await chat.send(Outbound("webchat", chat_key, Reply("First <b>reminder</b>")))
        first = await read_line()
        await asyncio.sleep(1.2)                              # longer than the stream lifetime: a reconnect happens
        await chat.send(Outbound("webchat", chat_key, Reply("Second reminder")))
        second = await read_line()
        end = await read_line()
        await proc.wait()
        await runner.cleanup()
        return booked, first, second, end, chat_key, proc.returncode

    booked, first, second, end, chat_key, code = asyncio.run(go())
    assert code == 0
    assert any("booked" in h for h in booked["booked"])
    assert [first["message"]["html"], second["message"]["html"]] == ["First <b>reminder</b>", "Second reminder"]
    assert second["message"]["id"] == first["message"]["id"] + 1      # nothing lost, nothing repeated
    assert "live" in end["states"] and len(connects) >= 2              # the stream really reconnected
    assert chat_key == hash_token(end["token"])                       # the database holds only the hash
    assert [o.channel for o in tg.out] == ["telegram"]                # the doctor got the new booking


@pytest.mark.skipif(NODE is None, reason="Node 18+ is needed to pre-render the site")
def test_only_the_bots_server_builds_a_site_with_the_chat(tmp_path):
    from bot.config import load_clinic
    from bot.web.site_builder import build_site
    with_chat, static = tmp_path / "with", tmp_path / "static"
    assert build_site(with_chat, load_clinic(), chat=True) and build_site(static, load_clinic())
    page = (with_chat / "index.html").read_text(encoding="utf-8")
    assert 'data-action="chat-open"' in page and 'class="chat-launcher"' in page
    assert json.loads((with_chat / "data" / "clinic.json").read_text(encoding="utf-8"))["chat_endpoint"] == "chat/api"
    plain = (static / "index.html").read_text(encoding="utf-8")
    assert "chat-open" not in plain and "chat_endpoint" not in (static / "data" / "clinic.json").read_text(encoding="utf-8")
    # the chat's client is not preloaded: it loads only when a patient opens the chat
    assert 'href="js/chat/client.js"' not in page and (with_chat / "js" / "chat" / "client.js").is_file()
