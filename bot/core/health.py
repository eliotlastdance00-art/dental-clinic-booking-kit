"""Health of one installation, for the doctor's provider and the future central monitoring panel.

- report(): a JSON-friendly dict (also served at GET /health on HEALTH_PORT and printed by `python -m bot health`);
  the public website answers only its status
- serve(): a tiny HTTP endpoint on the bot's event loop (HEALTH_PORT), no extra dependencies
- heartbeat(): POST the report to MONITOR_URL every few minutes, so the panel notices when an installation goes quiet
"""
from __future__ import annotations

import asyncio
import collections
import json
import logging
import os
import re
import time
from collections.abc import Callable
from datetime import datetime, timedelta

from .. import __version__, send_queue, usage
from ..backup import Backups
from .engine import Engine
from .plans import package_of

log = logging.getLogger("dental-bot")
TICK_LATE_SECONDS = 5 * 60   # the reminder job runs every minute; 5 minutes of silence means it is stuck
TELEGRAM_LATE_SECONDS = 5 * 60   # a shorter break is normal
FIRST_COPY_SECONDS = 10 * 60     # the first copy is made soon after the start
COPY_LATE = timedelta(hours=48)  # there is one every night


PLACEHOLDER = re.compile(r"%(?:%|(?:\(\w+\))?[-#0 +]*\d*(?:\.\d+)?[a-zA-Z])")


def without_values(record: logging.LogRecord) -> str:
    """The text of a log line without the values filled into it: a value can be a patient's name or chat.
    Of an error only its type stays."""
    if not record.args:
        return str(record.msg)
    args = iter(record.args if isinstance(record.args, tuple) else ())

    def fill(m: re.Match) -> str:
        if m.group() == "%%":
            return "%"
        value = next(args, None)
        return type(value).__name__ if isinstance(value, BaseException) else "…"
    return PLACEHOLDER.sub(fill, str(record.msg))


class ErrorLog(logging.Handler):
    """Keeps the last warnings/errors in memory for the report, which leaves the clinic."""

    def __init__(self, size: int = 20):
        super().__init__(level=logging.WARNING)
        self.items: collections.deque = collections.deque(maxlen=size)

    def emit(self, record: logging.LogRecord) -> None:
        self.items.append({"at": datetime.fromtimestamp(record.created).isoformat(timespec="seconds"),
                           "level": record.levelname, "message": without_values(record)[:300]})


class Health:
    def __init__(self, engine: Engine, instance_id: str | None = None, jobs_expected: bool = True,
                 telegram: Callable[[], tuple[str, int]] | None = None, backups: Backups | None = None):
        self.engine = engine
        self.backups = backups
        self.telegram = telegram         # TelegramLink.report, or None when nobody can know (another process)
        self.instance_id = instance_id or os.getenv("INSTANCE_ID") or engine.c.get("instance_id") or "unnamed"
        self.started = time.monotonic()
        self.jobs_expected = jobs_expected
        self.errors = ErrorLog()
        logging.getLogger("dental-bot").addHandler(self.errors)

    def report(self) -> dict:
        e = self.engine
        now = e.now()
        problems = []
        try:
            db_ok = e.db.ping()
        except Exception as ex:  # a broken database is the one thing that must show up here
            db_ok = False
            problems.append(f"database: {ex}")
        overdue, messages = 0, None
        if db_ok:
            overdue = e.db.overdue_reminders(now, e.c["booking"].get("reminder_hours", []))
            if overdue:
                problems.append(f"{overdue} reminder(s) overdue")
            messages = send_queue.counts(e.db, now)
            if waiting := send_queue.late(e.db, now):
                problems.append(f"{waiting} message(s) could not be sent yet")
            if messages["failed"]:
                problems.append(f"{messages['failed']} message(s) never arrived in the last 24 hours")
        tick_age = None
        if e.last_tick_at is not None:
            tick_age = int((datetime.now(e.tz) - e.last_tick_at).total_seconds())
        if self.jobs_expected and (tick_age is None and time.monotonic() - self.started > TICK_LATE_SECONDS
                                   or tick_age is not None and tick_age > TICK_LATE_SECONDS):
            problems.append("background job (reminders) is not running")
        telegram, silent = self.telegram() if self.telegram else (None, 0)
        if telegram == "refused":
            problems.append("Telegram refused the bot token")
        elif telegram == "unreachable" and silent > TELEGRAM_LATE_SECONDS:
            problems.append("Telegram cannot be reached")
        backup = self._backup(now, problems) if self.backups else None
        status = "down" if not db_ok else ("degraded" if problems else "ok")
        return {
            "status": status,
            "problems": problems,
            "instance_id": self.instance_id,
            "version": __version__,
            "plan": package_of(e.c),
            "plan_until": e.c.get("package_until"),
            "plan_state": e.c.get("package_state", "active"),
            "features": sorted(f for f, on in (e.c.get("features") or {}).items() if on),
            "doctor": e.c.get("name"),
            "uptime_seconds": int(time.monotonic() - self.started),
            "database": db_ok,
            "telegram": telegram,                                     # connected, unreachable, refused, off (no bot) or unknown
            "last_tick_seconds_ago": tick_age,
            "overdue_reminders": overdue,
            "messages": messages,                                     # counts only: waiting, failed, refused
            "backup": backup,                                         # the last good copy and how many there are
            "bookings_today": len(e.db.day_schedule(now.date())) if db_ok else None,
            "usage": usage.report(e.db, now) if db_ok else None,      # counts only, never patient data
            "recent_errors": list(self.errors.items)[-5:],
            "time": now.isoformat(timespec="minutes"),
        }

    def _backup(self, now: datetime, problems: list[str]) -> dict:
        copies = self.backups.copies()
        last = copies[0].made_at if copies else None
        if self.backups.error:
            problems.append(f"the database could not be copied: {self.backups.error}")
        if last and now - last > COPY_LATE:
            problems.append(f"the last copy of the database is {(now - last).days} days old")
        elif not last and self.jobs_expected and time.monotonic() - self.started > FIRST_COPY_SECONDS:
            problems.append("there is no copy of the database")
        return {"last": last.isoformat(timespec="minutes") if last else None, "copies": len(copies)}

    # ---------- GET /health ----------
    async def _handle(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        try:
            line = (await asyncio.wait_for(reader.readline(), 5)).decode("latin-1")
            while (await asyncio.wait_for(reader.readline(), 5)) not in (b"\r\n", b"\n", b""):
                pass   # skip headers
            path = line.split(" ")[1] if line.count(" ") >= 2 else "/"
            if path.split("?")[0] != "/health":
                body, code = b'{"error": "not found"}', "404 Not Found"
            else:
                r = self.report()
                body, code = json.dumps(r).encode(), ("200 OK" if r["status"] == "ok" else "503 Service Unavailable")
            writer.write(f"HTTP/1.1 {code}\r\nContent-Type: application/json\r\nContent-Length: {len(body)}\r\n"
                         f"Cache-Control: no-store\r\nConnection: close\r\n\r\n".encode() + body)
            await writer.drain()
        except Exception as ex:
            log.debug("health request failed: %s", ex)
        finally:
            writer.close()

    async def serve(self, host: str, port: int) -> asyncio.base_events.Server:
        server = await asyncio.start_server(self._handle, host, port)
        log.info("Health check on http://%s:%s/health", host, port)
        return server

    # ---------- heartbeat to the central panel ----------
    async def heartbeat(self, url: str, token: str | None = None) -> bool:
        import httpx  # installed with python-telegram-bot
        headers = {"Authorization": f"Bearer {token}"} if token else {}
        try:
            async with httpx.AsyncClient(timeout=10) as client:
                resp = await client.post(url, json=self.report(), headers=headers)
            return resp.status_code < 300
        except Exception as ex:
            log.warning("Heartbeat to monitor failed: %s", ex)
            return False
