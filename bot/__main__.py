"""Run the doctor's bot:      python -m bot            (+ admin panel and website when WEB_PORT is set)
Admin panel only:           python -m bot web        (no Telegram; prints a one-time login link)
The plan (provider only):   python -m bot plan show  (set, extend, history: see bot/plan_cli.py)
Check an installation:      python -m bot health     (exit code 0 = ok, 1 = degraded/down)"""
import asyncio
import json
import logging
import os
import sys
from datetime import date, datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from dotenv import load_dotenv
from telegram.ext import Application

from .channels import Dispatcher
from .channels.telegram import TelegramChannel
from .config import ROOT, ConfigError, load_clinic
from .core import Engine
from .core.health import Health
from .plan_file import PlanFile, PlanWatch
from .send_queue import SendQueue
from .storage import Storage

log = logging.getLogger("dental-bot")
PLAN_CHECK_SECONDS = 60


def build_engine() -> Engine:
    from .admin.secrets import ClaimCode, Secrets
    try:
        clinic = load_clinic()
    except ConfigError as e:
        sys.exit(f"Config error: {e}")
    secrets = Secrets()
    owner = secrets.owner()
    owners = [("telegram", owner)] if owner else []
    engine = Engine(clinic, Storage(os.getenv("DB_PATH", ROOT / "data" / "clinic.db")), owners)
    if not owner:
        saved = secrets.load()
        claim = (ClaimCode.restore(saved["claim_code"], saved["claim_expires"]) if saved.get("claim_code") else ClaimCode())
        engine.claim = claim
        engine.on_owner = lambda channel, chat: secrets.update(owner_chat_id=chat, claim_code=None, claim_expires=None)
        log.warning("This bot has no owner yet. Send this to the bot from the doctor's Telegram: /claim %s", claim.code)
    return engine


def setup_mode() -> None:
    """No bot token yet: serve only the setup page, then restart into the full bot."""
    import asyncio
    from aiohttp import web
    from .admin.secrets import Secrets
    from .admin.store import SettingsStore
    from .web.setup import SetupApp
    port, host = int(os.getenv("WEB_PORT", "8080")), os.getenv("WEB_HOST", "127.0.0.1")
    base = os.getenv("ADMIN_BASE_URL", f"http://{host}:{port}")

    def restart() -> None:
        logging.info("Bot token saved, restarting into the full bot")
        os.execv(sys.executable, [sys.executable, "-m", "bot", *sys.argv[1:]])

    setup = SetupApp(SettingsStore(), Secrets(), on_done=restart)

    async def run() -> None:
        runner = web.AppRunner(setup.app())
        await runner.setup()
        await web.TCPSite(runner, host, port).start()
        print(f"\nNo Telegram bot is connected yet. Open the setup page (only you have this link):\n  {setup.link(base)}\n", flush=True)
        await asyncio.Event().wait()
    try:
        asyncio.run(run())
    except KeyboardInterrupt:
        pass


class Web:
    """Admin panel + public website on the bot's event loop (only when WEB_PORT is set or `python -m bot web`)."""

    def __init__(self, engine: Engine | None, health: Health | None, chat=None, dispatcher=None):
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
            build_site(self.site_dir, resolved, self.uploads, chat=chat is not None)

        self.store = SettingsStore(on_saved=on_saved)
        self.health = health
        self.chat = chat
        self.db = engine.db if engine else _existing_db()      # the Overview page reads it; web-only mode never creates one
        self.engine = engine                                   # the Bookings page changes bookings only through the engine
        self.send = dispatcher.send_all if dispatcher else None
        self._build = lambda: build_site(self.site_dir, self.store.resolved(), self.uploads, chat=chat is not None)

    def login_link(self) -> str:
        return f"{self.base}/admin/login?t={self.auth.new_link_token()}"

    async def start(self) -> None:
        import asyncio
        from aiohttp import web
        from .web.server import AdminApp
        await asyncio.get_running_loop().run_in_executor(None, self._build)
        app = AdminApp(self.store, self.auth, site_dir=self.site_dir, uploads_dir=self.uploads,
                       health=self.health.report if self.health else None, secure_cookie=self.base.startswith("https://"),
                       chat=self.chat, db=self.db, engine=self.engine, send=self.send).app()
        runner = web.AppRunner(app)
        await runner.setup()
        await web.TCPSite(runner, self.host, self.port).start()
        log.info("Website and admin panel on %s", self.base)


def plan_watch(engine: Engine | None, web: Web | None) -> PlanWatch:
    """A plan set with `python -m bot plan` reaches the running bot and website within a minute."""
    def apply() -> None:
        if web:
            web.store.on_saved(web.store.resolved())
        elif engine:
            engine.reload(load_clinic())

    def today() -> date:
        zone = engine.tz if engine else ZoneInfo(web.store.load_raw()["timezone"])
        return datetime.now(zone).date()
    return PlanWatch(PlanFile(), apply, today)


def _existing_db():
    """Web-only mode (`python -m bot web`): open the bot's database only if it already exists, so the Overview can show it."""
    path = Path(os.getenv("DB_PATH", ROOT / "data" / "clinic.db"))
    if not path.is_file():
        return None
    try:
        return Storage(path)
    except Exception:            # a broken or foreign file must not stop the admin panel
        log.exception("Could not open %s; the Overview shows no bookings", path)
        return None


def web_only() -> None:
    import asyncio
    web = Web(engine=None, health=None)

    async def run() -> None:
        await web.start()
        print(f"\nOpen the admin panel (works once, 15 minutes):\n  {web.login_link()}\nWebsite: {web.base}/\n", flush=True)
        watch = plan_watch(None, web)
        while True:
            await asyncio.sleep(PLAN_CHECK_SECONDS)
            await asyncio.to_thread(watch.check)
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
    if sys.argv[1:2] == ["plan"]:
        from .plan_cli import main as plan_cli
        sys.exit(plan_cli(sys.argv[2:]))
    if sys.argv[1:2] == ["web"]:
        web_only()
        return

    from .admin.secrets import Secrets
    token = Secrets().token()
    if not token:
        setup_mode()
        return
    engine = build_engine()
    health = Health(engine)
    dispatcher = Dispatcher(SendQueue(engine.db, engine.now))
    web = None
    if os.getenv("WEB_PORT", "").strip():
        from .channels.webchat import WebChatChannel
        # the website chat answers only when the doctor's plan includes it (feature "web_chat")
        web = Web(engine, health, chat=WebChatChannel(engine, dispatcher), dispatcher=dispatcher)
    if web:
        engine.admin_link = web.login_link

    async def post_init(app: Application) -> None:
        port = os.getenv("HEALTH_PORT", "").strip()
        if port:
            app.bot_data["health_server"] = await health.serve(os.getenv("HEALTH_HOST", "127.0.0.1"), int(port))
        if web:
            await web.start()

    app = Application.builder().token(token).post_init(post_init).build()
    TelegramChannel(engine, dispatcher).register(app)

    if app.job_queue:
        watch = plan_watch(engine, web)

        async def check_plan(context) -> None:
            await asyncio.to_thread(watch.check)
        app.job_queue.run_repeating(check_plan, interval=PLAN_CHECK_SECONDS, first=PLAN_CHECK_SECONDS)

    monitor = os.getenv("MONITOR_URL", "").strip()
    if monitor and app.job_queue:
        minutes = max(1, int(os.getenv("HEARTBEAT_MINUTES", "5")))
        token_m = os.getenv("MONITOR_TOKEN", "").strip() or None

        async def beat(context) -> None:
            await health.heartbeat(monitor, token_m)
        app.job_queue.run_repeating(beat, interval=minutes * 60, first=30)

    logging.info("Bot for %s is running (plan: %s). Press Ctrl+C to stop.", engine.c["name"], engine.c["package"])
    app.run_polling()


if __name__ == "__main__":
    main()
