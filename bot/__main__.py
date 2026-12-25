"""Run the doctor's bot:      python -m bot            (+ admin panel and website when WEB_PORT is set or there is no bot token)
Admin panel only:           python -m bot web        (no Telegram; prints a one-time login link)
The plan (provider only):   python -m bot plan show  (set, extend, history: see bot/plan_cli.py)
Check an installation:      python -m bot health     (exit code 0 = ok, 1 = degraded/down)
The doctor's password:      python -m bot password-link   (a one-time link to set it, for a doctor without Telegram)
Copies of the database:     python -m bot backup     (list, and python -m bot restore latest: see bot/backup_cli.py)
Monitoring agent:           python -m bot agent      (only with MONITOR_URL: reports health, takes commands; see bot/agent.py)"""
import asyncio
import contextlib
import json
import logging
import os
import re
import signal
import sqlite3
import sys
from datetime import date, datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from dotenv import load_dotenv

from . import jobs
from .admin.password import LINK_FILE, PASSWORD_FILE
from .backup import BackupError, Backups
from .channels import Dispatcher
from .channels.telegram import TelegramChannel
from .channels.telegram_link import TelegramLink
from .config import ROOT, ConfigError, db_path, load_clinic
from .core import Engine
from .core.health import Health
from .files import act_as_owner, hold
from .plan_file import PlanFile, PlanWatch
from .send_queue import SendQueue
from .storage import NewerDatabase, Storage

log = logging.getLogger("dental-bot")
PLAN_CHECK_SECONDS = 60
BACKUP_CHECK_SECONDS = 3600


def open_storage() -> Storage:
    """The database, upgraded when it is older than the kit. A copy is made before that."""
    from .backup_cli import clinic_time
    try:
        return Storage(db_path(), before_upgrade=lambda: Backups.here(clinic_time).make("upgrade"))
    except NewerDatabase as e:
        sys.exit(f"The database is newer than this kit ({e}). Update the kit. Nothing was changed.")
    except BackupError as e:
        sys.exit(f"The database has to be upgraded, but no copy could be made before: {e}. Nothing was changed.")
    except sqlite3.OperationalError as e:
        sys.exit(f"The database {db_path()} cannot be opened: {e}")
    except sqlite3.DatabaseError as e:
        sys.exit(f"The database {db_path()} is damaged ({e}). To bring back the last copy: python -m bot restore latest")


def build_engine(with_bot: bool = True) -> Engine:
    from .admin.secrets import ClaimCode, Secrets
    try:
        clinic = load_clinic()
    except ConfigError as e:
        sys.exit(f"Config error: {e}")
    secrets = Secrets()
    owner = secrets.owner()
    owners = [("telegram", owner)] if owner and with_bot else []       # without a bot nobody can be told
    engine = Engine(clinic, open_storage(), owners)
    if not owner and with_bot:
        saved = secrets.load()
        claim = (ClaimCode.restore(saved["claim_code"], saved["claim_expires"]) if saved.get("claim_code") else ClaimCode())
        engine.claim = claim
        engine.on_owner = lambda channel, chat: secrets.update(owner_chat_id=chat, claim_code=None, claim_expires=None)
        log.warning("This bot has no owner yet. Send this to the bot from the doctor's Telegram: /claim %s", claim.code)
    return engine


class Web:
    """Admin panel + public website on the bot's event loop (only when WEB_PORT is set or `python -m bot web`)."""

    def __init__(self, engine: Engine | None, health: Health | None, chat=None, dispatcher=None, setup=None):
        from .admin.auth import Auth
        from .admin.store import SettingsStore, data_dir
        from .web.site_builder import build_site
        self.port = web_port()
        self.host = os.getenv("WEB_HOST", "127.0.0.1")
        self.base = base_url()
        self.site_dir, self.uploads = data_dir() / "site", data_dir() / "uploads"
        self.auth = Auth()

        def on_saved(resolved: dict) -> None:
            if engine:
                engine.reload(resolved)
            build_site(self.site_dir, resolved, self.uploads, chat=chat is not None)

        self.store = SettingsStore(on_saved=on_saved)
        self.health = health
        self.chat = chat
        self.setup = setup
        self.db = engine.db if engine else _existing_db()      # the Overview page reads it; web-only mode never creates one
        self.engine = engine                                   # the Bookings page changes bookings only through the engine
        self.send = dispatcher.send_all if dispatcher else None
        self._build = lambda: build_site(self.site_dir, self.store.resolved(), self.uploads, chat=chat is not None)

    def login_link(self) -> str:
        return f"{self.base}/admin/login?t={self.auth.new_link_token()}"

    def login_text(self) -> str:
        """How to get in without the bot."""
        if (self.store.path.parent / PASSWORD_FILE).exists():
            return f"Log in to the admin panel with the password:\n  {self.base}/admin/"
        return password_link_text(self.store.path.parent, self.base)

    async def start(self) -> None:
        from aiohttp import web
        from .web.server import AdminApp
        await asyncio.get_running_loop().run_in_executor(None, self._build)
        app = AdminApp(self.store, self.auth, site_dir=self.site_dir, uploads_dir=self.uploads,
                       health=self.health.report if self.health else None, secure_cookie=self.base.startswith("https://"),
                       chat=self.chat, db=self.db, engine=self.engine, send=self.send, setup=self.setup).app()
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
    path = db_path()
    if not path.is_file():
        return None
    try:
        return open_storage()
    except (Exception, SystemExit):            # a broken or foreign file must not stop the admin panel
        log.exception("Could not open %s; the Overview shows no bookings", path)
        return None


def web_only() -> None:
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


def web_port() -> int:
    return int(os.getenv("WEB_PORT", "").strip() or 8080)


_LABEL = r"[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?"
_NAME = re.compile(rf"({_LABEL}\.)*(?![0-9]+$){_LABEL}", re.I)         # a name, not a number like 203.0.113.9


def base_url() -> str:
    """The panel's address for the links the doctor gets. DOMAIN is the public name, always with HTTPS."""
    if domain := os.getenv("DOMAIN", "").strip():
        if not _NAME.fullmatch(domain):
            sys.exit(f"DOMAIN must be the name alone, without https:// and /, for example dr-karayeva.example. Now it is: {domain}")
        return f"https://{domain}"
    return os.getenv("ADMIN_BASE_URL", f"http://{os.getenv('WEB_HOST', '127.0.0.1')}:{web_port()}").rstrip("/")


def password_link_text(folder: Path, base: str) -> str:
    from .admin.password import LoginLink
    token = LoginLink(folder / LINK_FILE).create()
    return f"Set the password of the admin panel (works once, 24 hours):\n  {base}/admin/new-password?t={token}"


def password_link_cli() -> None:
    """For the provider, who sends the link to the doctor. The running panel reads it from the data folder."""
    from .admin.store import data_dir
    print(password_link_text(data_dir(), base_url()))


def health_cli() -> None:
    engine = build_engine()
    report = Health(engine, jobs_expected=False, backups=Backups.here(engine.now)).report()
    print(json.dumps(report, ensure_ascii=False, indent=2))
    sys.exit(0 if report["status"] == "ok" else 1)


def main() -> None:
    load_dotenv(ROOT / ".env")
    logging.basicConfig(format="%(asctime)s %(levelname)s %(name)s: %(message)s", level=logging.INFO)
    logging.getLogger("httpx").setLevel(logging.WARNING)
    logging.getLogger("aiohttp.access").setLevel(logging.WARNING)      # it writes visitors' addresses and login links
    if sys.argv[1:2] in (["health"], ["plan"], ["password-link"], ["backup"], ["restore"], ["agent"]):
        from .admin.store import data_dir
        act_as_owner(data_dir())
    if sys.argv[1:2] == ["health"]:
        health_cli()
    if sys.argv[1:2] == ["agent"]:
        from .agent import main as agent
        sys.exit(agent())
    if sys.argv[1:2] == ["plan"]:
        from .plan_cli import main as plan_cli
        sys.exit(plan_cli(sys.argv[2:]))
    if sys.argv[1:2] == ["password-link"]:
        password_link_cli()
        return
    if sys.argv[1:2] in (["backup"], ["restore"]):
        from .backup_cli import main as backup_cli
        sys.exit(backup_cli(sys.argv[1:]))
    running = hold(Backups.here().lock, shared=True)       # until the program ends: nothing is restored under it
    if running is None:
        sys.exit("A copy of the database is being restored. Start again when it is done.")
    if sys.argv[1:2] == ["web"]:
        web_only()
        return

    from .admin.secrets import Secrets
    try:
        asyncio.run(serve(Secrets().token()))
    except KeyboardInterrupt:            # only where the event loop cannot catch Ctrl+C itself (Windows)
        pass


async def serve(token: str) -> None:
    """Everything that runs: the website with its chat and admin panel, the background jobs, and Telegram when there is a
    token. Nothing waits for Telegram: it connects by itself, now or later."""
    engine = build_engine(with_bot=bool(token))
    dispatcher = Dispatcher(SendQueue(engine.db, engine.now))
    link = TelegramLink(token, TelegramChannel(engine, dispatcher)) if token else None
    backups = Backups.here(engine.now)
    health = Health(engine, telegram=link.report if link else lambda: ("off", 0), backups=backups)
    web = None
    if os.getenv("WEB_PORT", "").strip() or not token:         # without a bot the website is all there is
        from .channels.webchat import WebChatChannel
        # the website chat answers only when the doctor's plan includes it (feature "web_chat")
        web = Web(engine, health, chat=WebChatChannel(engine, dispatcher), dispatcher=dispatcher, setup=None if token else new_setup())
        engine.admin_link = web.login_link
        if link:
            link.on_blocked = lambda: print(f"\nTelegram cannot be reached, so /admin in the bot does not work now.\n{web.login_text()}\n", flush=True)

    stop = asyncio.Event()
    for sig in (signal.SIGINT, signal.SIGTERM):
        with contextlib.suppress(NotImplementedError):         # Windows
            asyncio.get_running_loop().add_signal_handler(sig, stop.set)

    port = os.getenv("HEALTH_PORT", "").strip()
    server = await health.serve(os.getenv("HEALTH_HOST", "127.0.0.1"), int(port)) if port else None
    if web:
        await web.start()
        if web.setup:
            print(f"\nNo Telegram bot is connected. The website and its chat work without one.\n"
                  f"To connect a bot (only you have this link):\n  {web.setup.link(web.base)}\n{web.login_text()}\n", flush=True)

    tasks = [asyncio.create_task(x) for x in background(engine, dispatcher, web, health, backups)]
    if link:
        tasks.append(asyncio.create_task(link.run()))
        tasks[-1].add_done_callback(_log_crash)
    log.info("%s is running (plan: %s). Press Ctrl+C to stop.", engine.c["name"], engine.c["package"])
    await stop.wait()
    for task in tasks:
        task.cancel()
    await asyncio.gather(*tasks, return_exceptions=True)
    if link:
        await link.close()
    if server:
        server.close()


def _log_crash(task: asyncio.Task) -> None:
    if not task.cancelled() and task.exception():
        log.error("The Telegram connection stopped: %s", type(task.exception()).__name__, exc_info=task.exception())


def background(engine: Engine, dispatcher: Dispatcher, web: Web | None, health: Health, backups: Backups) -> list:
    watch = plan_watch(engine, web)
    work = [jobs.every(60, jobs.minute(engine, dispatcher), first=10),
            jobs.every(PLAN_CHECK_SECONDS, lambda: asyncio.to_thread(watch.check), first=PLAN_CHECK_SECONDS),
            jobs.every(BACKUP_CHECK_SECONDS, lambda: asyncio.to_thread(backups.daily), first=20)]
    monitor = os.getenv("MONITOR_URL", "").strip()
    if monitor:
        minutes = max(1, int(os.getenv("HEARTBEAT_MINUTES", "5")))
        token = os.getenv("MONITOR_TOKEN", "").strip() or None
        work.append(jobs.every(minutes * 60, lambda: health.heartbeat(monitor, token), first=30))
    return work


def new_setup():
    """The page where the doctor pastes the bot token; saving it restarts the program with the bot."""
    from .admin.secrets import Secrets
    from .admin.store import SettingsStore
    from .web.setup import SetupApp

    def restart() -> None:
        log.info("Bot token saved, restarting with the bot")
        os.execv(sys.executable, [sys.executable, "-m", "bot", *sys.argv[1:]])
    return SetupApp(SettingsStore(), Secrets(), on_done=restart)


if __name__ == "__main__":
    main()
