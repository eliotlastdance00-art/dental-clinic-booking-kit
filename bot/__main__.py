"""Run the doctor's bot:      python -m bot            (+ admin panel and website when WEB_PORT is set)
Admin panel only:           python -m bot web        (no Telegram; prints a one-time login link)
Check an installation:      python -m bot health     (exit code 0 = ok, 1 = degraded/down)"""
import asyncio
import json
import logging
import os
import sys

from dotenv import load_dotenv
from telegram.ext import Application

from .channels import Dispatcher
from .channels.telegram import TelegramChannel
from .config import ROOT, ConfigError, load_clinic
from .core import Engine
from .core.health import Health
from .storage import Storage

log = logging.getLogger("dental-bot")


def build_engine() -> Engine:
    try:
        clinic = load_clinic()
    except ConfigError as e:
        sys.exit(f"Config error: {e}")
    owner = os.getenv("OWNER_CHAT_ID", "").strip()
    owners = [("telegram", owner)] if owner else []
    return Engine(clinic, Storage(os.getenv("DB_PATH", ROOT / "data" / "clinic.db")), owners)


class Web:
    """Admin panel + public website on the bot's event loop (only when WEB_PORT is set or `python -m bot web`)."""

    def __init__(self, engine: Engine | None, health: Health | None):
        from .admin.auth import Auth
        from .admin.store import SettingsStore, data_dir
        from .web.site_builder import build_site
        self.port = int(os.getenv("WEB_PORT", "8080"))
        self.host = os.getenv("WEB_HOST", "127.0.0.1")
        self.base = os.getenv("ADMIN_BASE_URL", f"http://{self.host}:{self.port}").rstrip("/")
        self.site_dir, self.uploads = data_dir() / "site", data_dir() / "uploads"
        self.auth = Auth()

        def on_saved(resolved: dict) -> None:
            if engine:
                engine.reload(resolved)
            build_site(self.site_dir, resolved, self.uploads)

        self.store = SettingsStore(on_saved=on_saved)
        self.health = health
        self._build = lambda: build_site(self.site_dir, self.store.resolved(), self.uploads)

    def login_link(self) -> str:
        return f"{self.base}/admin/login?t={self.auth.new_link_token()}"

    async def start(self) -> None:
        import asyncio
        from aiohttp import web
        from .web.server import AdminApp
        await asyncio.get_running_loop().run_in_executor(None, self._build)
        app = AdminApp(self.store, self.auth, site_dir=self.site_dir, uploads_dir=self.uploads,
                       health=self.health.report if self.health else None, secure_cookie=self.base.startswith("https://")).app()
        runner = web.AppRunner(app)
        await runner.setup()
        await web.TCPSite(runner, self.host, self.port).start()
        log.info("Website and admin panel on %s", self.base)


def web_only() -> None:
    import asyncio
    web = Web(engine=None, health=None)

    async def run() -> None:
        await web.start()
        print(f"\nOpen the admin panel (works once, 15 minutes):\n  {web.login_link()}\nWebsite: {web.base}/\n", flush=True)
        await asyncio.Event().wait()
    try:
        asyncio.run(run())
    except KeyboardInterrupt:
        pass


def health_cli() -> None:
    report = Health(build_engine(), jobs_expected=False).report()
    print(json.dumps(report, ensure_ascii=False, indent=2))
    sys.exit(0 if report["status"] == "ok" else 1)


def main() -> None:
    load_dotenv(ROOT / ".env")
    logging.basicConfig(format="%(asctime)s %(levelname)s %(name)s: %(message)s", level=logging.INFO)
    logging.getLogger("httpx").setLevel(logging.WARNING)
    if sys.argv[1:2] == ["health"]:
        health_cli()
    if sys.argv[1:2] == ["web"]:
        web_only()
        return

    token = os.getenv("TELEGRAM_BOT_TOKEN", "").strip()
    if not token:
        sys.exit("TELEGRAM_BOT_TOKEN is not set. Copy .env.example to .env and fill it in.")
    engine = build_engine()
    health = Health(engine)
    web = Web(engine, health) if os.getenv("WEB_PORT", "").strip() else None
    if web:
        engine.admin_link = web.login_link

    async def post_init(app: Application) -> None:
        port = os.getenv("HEALTH_PORT", "").strip()
        if port:
            app.bot_data["health_server"] = await health.serve(os.getenv("HEALTH_HOST", "127.0.0.1"), int(port))
        if web:
            await web.start()

    app = Application.builder().token(token).post_init(post_init).build()
    TelegramChannel(engine, Dispatcher()).register(app)

    monitor = os.getenv("MONITOR_URL", "").strip()
    if monitor and app.job_queue:
        minutes = max(1, int(os.getenv("HEARTBEAT_MINUTES", "5")))
        token_m = os.getenv("MONITOR_TOKEN", "").strip() or None

        async def beat(context) -> None:
            await health.heartbeat(monitor, token_m)
        app.job_queue.run_repeating(beat, interval=minutes * 60, first=30)

    logging.info("Bot for %s is running (plan: %s). Press Ctrl+C to stop.", engine.c["name"], engine.c.get("plan"))
    app.run_polling()


if __name__ == "__main__":
    main()
