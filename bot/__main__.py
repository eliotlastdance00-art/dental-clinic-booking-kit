"""Run the clinic bot:  python -m bot"""
import logging
import os
import sys

from dotenv import load_dotenv
from telegram.ext import Application

from .app import ClinicBot
from .config import ROOT, ConfigError, load_clinic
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
    bot = ClinicBot(clinic, Storage(os.getenv("DB_PATH", ROOT / "data" / "clinic.db")), int(owner) if owner else None)
    bot.register(app)
    logging.info("Bot for %s is running. Press Ctrl+C to stop.", clinic["name"])
    app.run_polling()


if __name__ == "__main__":
    main()
