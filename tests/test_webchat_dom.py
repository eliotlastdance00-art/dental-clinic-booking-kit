"""The chat window on the real page, driven in jsdom (tests/dom/chat_flow.mjs) against the real server, keyboard only:
open from the hero's book button, choose by pressing the focused answer, type name and phone into the focused field,
confirm, survive a lost connection with Try again, close with Escape (focus goes back), reopen with the history.

Needs jsdom:  npm install --no-save jsdom   (skipped when it is not installed)."""
import asyncio
import json
import shutil
import subprocess
from pathlib import Path

import pytest
from aiohttp import web

from bot.admin.auth import Auth
from bot.admin.store import SettingsStore
from bot.web.server import AdminApp
from bot.web.site_builder import build_site
from test_webchat import setup

ROOT = Path(__file__).resolve().parent.parent
NODE = shutil.which("node")


def _has_jsdom() -> bool:
    if NODE is None:
        return False
    return subprocess.run([NODE, "--input-type=module", "-e", "await import('jsdom')"], cwd=ROOT,
                          capture_output=True).returncode == 0


@pytest.mark.skipif(not _has_jsdom(), reason="jsdom is not installed (npm install --no-save jsdom)")
def test_keyboard_only_booking_in_the_chat_window(tmp_path):
    engine, chat, tg = setup()
    assert build_site(tmp_path / "site", engine.c, chat=True)
    app = AdminApp(SettingsStore(path=tmp_path / "d.json", on_saved=lambda c: None), Auth(), site_dir=tmp_path / "site",
                   uploads_dir=tmp_path / "u", chat=chat).app()

    async def go():
        runner = web.AppRunner(app)
        await runner.setup()
        site = web.TCPSite(runner, "127.0.0.1", 0)
        await site.start()
        port = site._server.sockets[0].getsockname()[1]
        proc = await asyncio.create_subprocess_exec(NODE, "tests/dom/chat_flow.mjs", f"http://127.0.0.1:{port}", cwd=ROOT,
                                                    stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
        out, err = await asyncio.wait_for(proc.communicate(), 60)
        await runner.cleanup()
        return proc.returncode, out.decode(), err.decode()

    code, out, err = asyncio.run(go())
    assert code == 0, out + err
    lines = [json.loads(line) for line in out.splitlines() if line.strip()]
    result = next(x["result"] for x in lines if isinstance(x, dict) and "result" in x)
    steps = result["steps"]
    # every choice was made by pressing the control that had focus, typing went into the focused field
    assert [s.split("[")[0] for s in steps] == ["button.reply", "button.reply", "button.reply", "type text: Ann Smith-Longname-" + "x" * 60,
                                                "type tel: +993 61 234567", "button.reply"]
    assert "Confirm" in steps[-1]
    rows = engine.db.all_appointments()
    assert [(r["channel"], r["start"], r["phone"]) for r in rows] == [("webchat", "2030-01-07T10:00", "+99361234567")]
    assert len(tg.out) == 1                                   # the doctor got the booking
    assert any(isinstance(x, list) and x[0] == "offline note" for x in lines)
    assert any(isinstance(x, list) and x[:2] == ["reopened", True] for x in lines)
