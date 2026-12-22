"""The admin panel's Bookings page: a list by day and the doctor's actions on a booking.

Actions go through the same storage and engine functions as the Telegram flow (engine.doctor_cancel is what the
"Cancel" button under a new-booking alert uses), so the bot and the panel always agree. Every action is logged in
booking_log and can be undone. Without the engine (`python -m bot web`) the page is read-only: a cancel has to reach
the patient, and only the running bot can send it."""
from __future__ import annotations

import json
from datetime import date, datetime, timedelta
from typing import Awaitable, Callable

from ..config import text
from ..slots import opening_window
from ..storage import FMT, Storage

DAYS_SHOWN = 8              # today and the next 7 days
REASON_MAX = 200
ACTIONS = ("confirm", "cancel", "visited", "no_show")
CHANGES_SHOWN = 10


def status_of(row, now: datetime) -> str:
    if row["status"] != "booked":
        return "cancelled"
    if row["attended"] is not None:
        return "visited" if row["attended"] else "no_show"
    if datetime.strptime(row["start"], FMT) > now:
        return "confirmed" if row["confirmed"] else "not_confirmed"
    return "to_mark"


def actions_for(status: str) -> list[str]:
    return {"not_confirmed": ["confirm", "cancel"], "confirmed": ["cancel"], "to_mark": ["visited", "no_show"]}.get(status, [])


def parse_day(value: str | None, today: date) -> date:
    try:
        d = date.fromisoformat(str(value))
    except ValueError:
        return today
    return d if abs((d - today).days) <= 366 else today


class ActionError(Exception):
    """The action is not possible (any more): the key of a text to show."""


class Desk:
    def __init__(self, db: Storage | None, engine=None, send: Callable[[list], Awaitable[int]] | None = None):
        self.db, self.engine, self.send = db, engine, send

    @property
    def can_edit(self) -> bool:
        return self.db is not None and self.engine is not None

    # ---------- reading ----------
    def days(self, c: dict, lang: str, first: date, now: datetime) -> list[dict]:
        services = {s["id"]: s for s in c["services"]}
        out = []
        for i in range(DAYS_SHOWN):
            day = first + timedelta(days=i)
            lo = datetime(day.year, day.month, day.day)
            rows = self.db.appointments_between(lo, lo + timedelta(days=1)) if self.db else []
            items = []
            for r in rows:
                st = status_of(r, now)
                svc = services.get(r["service_id"])
                items.append({"id": r["id"], "time": r["start"][11:], "end": r["end"][11:], "name": r["name"], "phone": r["phone"],
                              "service": text(svc["name"], lang, c["default_language"]) if svc else r["service_id"],
                              "channel": r["channel"] or "", "campaign": r["campaign"] or "", "status": st,
                              "actions": actions_for(st) if self.can_edit else []})
            closed = opening_window(c, day) is None or bool(self.db and self.db.is_blocked(day))   # weekly day off, holiday, own day off
            out.append({"day": day, "items": items, "closed": closed})
        return out

    def changes(self, c: dict, lang: str) -> list[dict]:
        if not self.db:
            return []
        services = {s["id"]: s for s in c["services"]}
        out = []
        for r in self.db.recent_changes(CHANGES_SHOWN):
            svc = services.get(r["service_id"])
            out.append({"id": r["id"], "action": r["action"], "at": datetime.strptime(r["at"], FMT),
                        "start": datetime.strptime(r["start"], FMT), "name": r["name"], "reason": r["reason"] or "",
                        "service": text(svc["name"], lang, c["default_language"]) if svc else r["service_id"],
                        "undone": bool(r["undone_at"]),
                        "can_undo": self.can_edit and not r["undone_at"] and self.db.is_last_change(r["id"], r["appt_id"])})
        return out

    # ---------- changing ----------
    async def act(self, appt_id: int, action: str, now: datetime, reason: str = "") -> None:
        if not self.can_edit:
            raise ActionError("bk_read_only")
        if action not in ACTIONS:
            raise ActionError("bk_gone")
        reason = " ".join(reason.split())
        if len(reason) > REASON_MAX:
            raise ActionError("bk_reason_long")
        db = self.db
        if action == "confirm":
            row = db.confirm_by_owner(appt_id, now)
            before = row and {"confirmed": row["confirmed"]}
        elif action in ("visited", "no_show"):
            row = db.mark_attended(appt_id, action == "visited", now)
            before = row and {"attended": row["attended"]}
        else:
            row, outs = self.engine.doctor_cancel(appt_id, reason or None)
            before = row and {"status": "booked"}
            if row and self.send and outs:
                await self.send(outs)
        if not row:
            raise ActionError("bk_gone")
        db.log_change(appt_id, action, before, now, reason or None)

    async def undo(self, log_id: int, now: datetime) -> None:
        if not self.can_edit:
            raise ActionError("bk_read_only")
        entry = self.db.get_change(log_id)
        if not entry or entry["undone_at"] or not self.db.is_last_change(log_id, entry["appt_id"]):
            raise ActionError("bk_undo_gone")
        if entry["action"] == "cancel":
            row, outs = self.engine.doctor_restore(entry["appt_id"])
            if not row:
                raise ActionError("bk_undo_taken")
            if self.send and outs:
                await self.send(outs)
        else:
            self.db.set_fields(entry["appt_id"], json.loads(entry["before"]))
        self.db.mark_undone(log_id, now)
