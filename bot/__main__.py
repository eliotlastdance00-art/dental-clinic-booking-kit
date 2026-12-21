"""Run the doctor's bot:      python -m bot
Check an installation:      python -m bot health   (exit code 0 = ok, 1 = degraded/down)"""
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


def build_engine() -> Engine:
    try:
        clinic = load_clinic()
    except ConfigError as e:
        sys.exit(f"Config error: {e}")
    owner = os.getenv("OWNER_CHAT_ID", "").strip()
    owners = [("telegram", owner)] if owner else []
    return Engine(clinic, Storage(os.getenv("DB_PATH", ROOT / "data" / "clinic.db")), owners)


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

    token = os.getenv("TELEGRAM_BOT_TOKEN", "").strip()
    if not token:
        sys.exit("TELEGRAM_BOT_TOKEN is not set. Copy .env.example to .env and fill it in.")
    engine = build_engine()
    health = Health(engine)

    async def post_init(app: Application) -> None:
        port = os.getenv("HEALTH_PORT", "").strip()
        if port:
            app.bot_data["health_server"] = await health.serve(os.getenv("HEALTH_HOST", "127.0.0.1"), int(port))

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
