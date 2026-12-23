"""Run the admin panel with the demo settings on 127.0.0.1, for screenshots (scripts/admin_screenshots.mjs).

Writes a one-time login link to the file given as the first argument, then serves until stopped. Uses a temporary
folder, so the real settings are never touched. Not for production: run `python -m bot` for that."""
from __future__ import annotations

import sys
import tempfile
from pathlib import Path

from aiohttp import web

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from bot.admin.auth import Auth  # noqa: E402
from bot.admin.store import SettingsStore  # noqa: E402
from bot.web.server import AdminApp  # noqa: E402

PORT = 8099


def main(link_file: str) -> None:
    tmp = Path(tempfile.mkdtemp(prefix="admin-demo-"))
    (tmp / "site").mkdir()
    (tmp / "site" / "index.html").write_text("<h1>Demo site</h1>", encoding="utf-8")
    store = SettingsStore(path=tmp / "doctor.json")
    raw = store.load_raw()
    raw["owner_language"] = "en"
    if raw.get("doctor", {}).get("bio", {}).get("ru"):
        raw["doctor"]["bio"]["ru"] = ""          # one empty translation, so the language tabs show their "empty" marker
    store.save(raw)
    auth = Auth()
    Path(link_file).write_text(f"http://127.0.0.1:{PORT}/admin/login?t={auth.new_link_token()}\n", encoding="utf-8")
    app = AdminApp(store, auth, site_dir=tmp / "site", uploads_dir=tmp / "uploads").app()
    web.run_app(app, host="127.0.0.1", port=PORT, print=None)


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else "admin-login.txt")
