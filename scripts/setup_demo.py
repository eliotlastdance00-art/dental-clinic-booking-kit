"""Run the first-run setup page with empty demo settings on 127.0.0.1, for the README screenshot
(scripts/docs_screenshots.mjs). Writes the page's link to the file given as the first argument. Uses a temporary
folder and never calls Telegram, so no token is needed or stored."""
from __future__ import annotations

import sys
import tempfile
from pathlib import Path

from aiohttp import web

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from bot.admin.secrets import Secrets  # noqa: E402
from bot.admin.store import SettingsStore  # noqa: E402
from bot.web.setup import SetupApp  # noqa: E402

PORT = 8098


def demo_app(folder: Path) -> tuple[web.Application, SetupApp]:
    """The setup page on empty demo settings in `folder`; checking a token always fails, so nothing is saved."""
    async def no_telegram(token: str) -> None:
        return None
    setup = SetupApp(SettingsStore(path=folder / "doctor.json"), Secrets(folder / "secrets.json"), get_me=no_telegram)
    app = web.Application()
    setup.register(app)
    return app, setup


def main(link_file: str) -> None:
    app, setup = demo_app(Path(tempfile.mkdtemp(prefix="setup-demo-")))
    Path(link_file).write_text(setup.link(f"http://127.0.0.1:{PORT}") + "\n", encoding="utf-8")
    web.run_app(app, host="127.0.0.1", port=PORT, print=None)


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else "setup-link.txt")
