"""Secrets that must never be in the doctor's settings file or the repo: the Telegram bot token and the
owner's chat. Stored in data/secrets.json, readable only by the server's user (0600)."""
from __future__ import annotations

import json
import os
import re
import secrets as _secrets
import tempfile
from datetime import datetime, timedelta
from pathlib import Path

from .store import data_dir

TOKEN_RE = re.compile(r"^\d{5,12}:[A-Za-z0-9_-]{30,64}$")
CLAIM_TTL = timedelta(minutes=30)


def secrets_path() -> Path:
    return data_dir() / "secrets.json"


class Secrets:
    def __init__(self, path: Path | None = None):
        self.path = Path(path or secrets_path())

    def load(self) -> dict:
        return json.loads(self.path.read_text(encoding="utf-8")) if self.path.is_file() else {}

    def update(self, **values) -> dict:
        data = {**self.load(), **values}
        self.path.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp = tempfile.mkstemp(dir=self.path.parent, prefix=".secrets-")
        try:
            os.fchmod(fd, 0o600)
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                json.dump(data, f)
            os.replace(tmp, self.path)
        except BaseException:
            Path(tmp).unlink(missing_ok=True)
            raise
        return data

    def token(self) -> str:
        return os.getenv("TELEGRAM_BOT_TOKEN", "").strip() or self.load().get("telegram_token", "")

    def owner(self) -> str:
        return os.getenv("OWNER_CHAT_ID", "").strip() or str(self.load().get("owner_chat_id", "") or "")


class ClaimCode:
    """Short one-time code the doctor sends to the bot (/claim CODE) to become its owner."""

    def __init__(self, clock=datetime.now):
        self.clock = clock
        self.code = "".join(_secrets.choice("ABCDEFGHJKLMNPQRSTUVWXYZ23456789") for _ in range(8))
        self.expires = clock() + CLAIM_TTL
        self.used = False

    @classmethod
    def restore(cls, code: str, expires_iso: str, clock=datetime.now) -> "ClaimCode":
        """A code created by the setup page, carried over the restart in data/secrets.json."""
        c = cls(clock)
        c.code, c.expires = code, datetime.fromisoformat(expires_iso)
        return c

    def check(self, value: str) -> bool:
        if self.used or self.clock() > self.expires:
            return False
        ok = _secrets.compare_digest(self.code, (value or "").strip().upper())
        self.used = self.used or ok
        return ok
