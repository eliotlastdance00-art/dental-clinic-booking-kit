"""How much an installation is used: counts per calendar month at the clinic, nothing else.

The doctor sees them in the admin Overview and the provider in the health report, so a count may never carry a name,
a phone number or a text. Nothing is limited by these numbers."""
from __future__ import annotations

import logging
from datetime import datetime

from .storage import Storage

log = logging.getLogger("dental-bot")

# bookings: made by patients, also those cancelled later. chats: new visitors of the website chat.
# reminders, recalls: messages made for patients; those that could not be sent are in the health report (bot/send_queue.py).
KINDS = ("bookings", "chats", "reminders", "recalls")


def count(db: Storage, kind: str, now: datetime) -> None:
    """Add one. `now` is the clinic's local time. A failure is logged and never reaches the patient."""
    try:
        if kind not in KINDS:
            raise ValueError(f"unknown usage kind {kind!r}")
        db.usage_add(f"{now:%Y-%m}", kind)
    except Exception:
        log.exception("Could not count %s", kind)


def report(db: Storage | None, now: datetime) -> dict | None:
    """This month and the last one. `previous` is None when counting had not started yet: unknown is not zero."""
    if db is None:
        return None
    try:
        month = f"{now:%Y-%m}"
        before = f"{now.year - 1}-12" if now.month == 1 else f"{now.year}-{now.month - 1:02}"
        first = db.usage_first_month()
        return {"month": month, "current": _of(db, month),
                "previous_month": before, "previous": _of(db, before) if first and first <= before else None}
    except Exception:
        log.exception("Could not read the usage counts")
        return None


def _of(db: Storage, month: str) -> dict[str, int]:
    saved = db.usage_of(month)
    return {k: saved.get(k, 0) for k in KINDS}
