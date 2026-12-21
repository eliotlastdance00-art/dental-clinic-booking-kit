"""Run the doctor's bot:  python -m bot"""
import logging
import os
import sys

from dotenv import load_dotenv
from telegram.ext import Application

from .channels import Dispatcher
from .channels.telegram import TelegramChannel
from .config import ROOT, ConfigError, load_clinic
from .core import Engine
from .storage import Storage


def main() -> None:
    load_dotenv(ROOT / ".env")
    logging.basicConfig(format="%(asctime)s %(levelname)s %(name)s: %(message)s", level=logging.INFO)
    logging.getLogger("httpx").setLevel(logging.WARNING)

    token = os.getenv("TELEGRAM_BOT_TOKEN", "").strip()
    if not token:
        sys.exit("TELEGRAM_BOT_TOKEN is not set. Copy .env.example to .env and fill it in.")
    owner = os.getenv("OWNER_CHAT_ID", "").strip()
    try:
        clinic = load_clinic()
    except ConfigError as e:
        sys.exit(f"Config error: {e}")

    app = Application.builder().token(token).build()
    owners = [("telegram", owner)] if owner else []
    engine = Engine(clinic, Storage(os.getenv("DB_PATH", ROOT / "data" / "clinic.db")), owners)
    TelegramChannel(engine, Dispatcher()).register(app)
    logging.info("Bot for %s is running. Press Ctrl+C to stop.", clinic["name"])
    app.run_polling()


if __name__ == "__main__":
    main()
