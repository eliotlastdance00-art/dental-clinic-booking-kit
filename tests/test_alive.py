"""The container's health check (#96): is the program there and its database open? Other problems are for the report."""
import asyncio
import subprocess
import sys

import pytest
from aiohttp.test_utils import TestServer

from bot import alive
from bot.admin.auth import Auth
from bot.admin.store import SettingsStore
from bot.config import ROOT
from bot.web.server import AdminApp


def ask(tmp_path, status):
    """The answer of the check while the panel reports `status`."""
    app = AdminApp(SettingsStore(path=tmp_path / "doctor.json"), Auth(), site_dir=tmp_path, uploads_dir=tmp_path,
                   health=lambda: {"status": status}).app()

    async def go():
        async with TestServer(app) as server:
            return await asyncio.to_thread(alive.alive, server.port)
    return asyncio.run(go())


@pytest.mark.parametrize("status,alive_", [("ok", True), ("degraded", True), ("down", False)])
def test_only_a_broken_database_makes_a_running_program_unhealthy(tmp_path, status, alive_):
    """Telegram that cannot be reached or a late copy is "degraded": the website and the panel work."""
    assert ask(tmp_path, status) is alive_


def test_nobody_there_is_not_alive(unused_port=1):
    assert alive.alive(unused_port) is False


def test_another_program_on_the_port_is_not_ours():
    async def go():
        async def hello(reader, writer):
            await reader.readline()
            writer.write(b"HTTP/1.1 200 OK\r\nContent-Length: 2\r\n\r\nhi")
            writer.close()
        server = await asyncio.start_server(hello, "127.0.0.1", 0)
        async with server:
            return await asyncio.to_thread(alive.alive, server.sockets[0].getsockname()[1])
    assert asyncio.run(go()) is False


def test_the_command_is_light_and_answers_with_its_exit_code():
    """Docker runs it every half minute, so it must not load the whole kit."""
    code = "import sys; sys.argv = ['x']; import bot.alive; print(sorted(m for m in sys.modules if m in ('aiohttp', 'telegram', 'sqlite3')))"
    assert subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, cwd=ROOT).stdout.strip() == "[]"
    env = {"PATH": "", "WEB_PORT": "1"}
    assert subprocess.run([sys.executable, "-m", "bot.alive"], cwd=ROOT, env=env).returncode == 1
