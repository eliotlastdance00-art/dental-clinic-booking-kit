"""The admin panel's Bookings page: a list by day, the doctor's actions on a booking, and adding one for a patient who called.

Actions go through the same storage and engine functions as the Telegram flow (engine.doctor_cancel is what the
"Cancel" button under a new-booking alert uses), so the bot and the panel always agree. Every action is logged in
booking_log and can be undone. Without the engine (`python -m bot web`) the page is read-only: a cancel has to reach
the patient, and only the running bot can send it."""
from __future__ import annotations

import json
from datetime import date, datetime, timedelta
from typing import Awaitable, Callable

from .. import closing
from ..config import text
from ..slots import free_times, is_closed
from ..storage import FMT, PANEL, Storage

DAYS_SHOWN = 8              # today and the next 7 days
REASON_MAX = 200
ACTIONS = ("confirm", "cancel", "visited", "no_show")
CHANGES_SHOWN = 10
DAYS_SEARCHED = 90         # for the next day with a free time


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


class AddError(Exception):
    """The new booking cannot be saved: field -> key of the text to show there (err_…)."""

    def __init__(self, errors: dict[str, str]):
        super().__init__(errors)
        self.errors = errors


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
                              "channel": r["channel"] or "", "chat": bool(r["chat_key"]), "campaign": r["campaign"] or "", "status": st,
                              "actions": actions_for(st) if self.can_edit else []})
            closed = is_closed(c, day, self.db.is_blocked if self.db else lambda _: False)
            out.append({"day": day, "items": items, "closed": closed})
        return out

    def changes(self, c: dict, lang: str) -> list[dict]:
        if not self.db:
            return []
        services = {s["id"]: s for s in c["services"]}
        out = []
        for r in self.db.recent_changes(CHANGES_SHOWN):
            svc = services.get(r["service_id"])
            moved = json.loads(r["before"]) if r["action"] == "move" else None
            out.append({"id": r["id"], "action": r["action"], "at": datetime.strptime(r["at"], FMT),
                        "was": datetime.strptime(moved["start"], FMT) if moved else None,
                        "start": datetime.strptime(moved["moved_to"] if moved else r["start"], FMT), "name": r["name"], "reason": r["reason"] or "",
                        "service": text(svc["name"], lang, c["default_language"]) if svc else r["service_id"],
                        "undone": bool(r["undone_at"]),
                        "can_undo": self.can_edit and not moved and not r["undone_at"] and self.db.is_last_change(r["id"], r["appt_id"])})
        return out

    # ---------- closed days that have bookings (bot/closing.py) ----------
    def closed_days(self, c: dict, lang: str, now: datetime) -> list[dict]:
        """Days with bookings that need the doctor: [{"day", "untold", "items": [{"id", "time", "name", "phone", "service", "state"}]}]."""
        return self._by_day(c, lang, closing.cases(c, self.db, now) if self.db else [])

    def about_to_close(self, before: dict, after: dict, lang: str, now: datetime) -> list[dict]:
        """The same for days that are open with the settings `before` and closed with `after`."""
        if not self.db:
            return []
        shut = lambda c, day: is_closed(c, day, self.db.is_blocked)  # noqa: E731
        return self._by_day(after, lang, [x for x in closing.cases(after, self.db, now) if shut(after, x.day) and not shut(before, x.day)])

    @staticmethod
    def _by_day(c: dict, lang: str, cases: list[closing.Case]) -> list[dict]:
        services = {s["id"]: text(s["name"], lang, c["default_language"]) for s in c["services"]}
        days: dict[date, dict] = {}
        for x in cases:
            group = days.setdefault(x.day, {"day": x.day, "untold": 0, "items": []})
            group["untold"] += x.state == closing.NOT_TOLD
            group["items"].append({"id": x.row["id"], "time": x.row["start"][11:], "name": x.row["name"], "phone": x.row["phone"],
                                   "service": services.get(x.row["service_id"], x.row["service_id"]), "state": x.state})
        return list(days.values())

    async def tell(self, days: set[date]) -> int:
        """Tell the patients booked on these closed days, and ask them to choose another time. Returns how many."""
        if not self.can_edit:
            raise ActionError("bk_read_only")
        outs = self.engine.tell_closed(days)
        if self.send and outs:
            await self.send(outs)
        return len(outs)

    # ---------- changing ----------
    async def act(self, appt_id: int, action: str, now: datetime, reason: str = "") -> str:
        """Returns what was done, for the message: the action, or "cancel_call" when nobody could tell the patient."""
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
        return "cancel_call" if action == "cancel" and not row["chat_key"] else action

    async def undo(self, log_id: int, now: datetime) -> None:
        if not self.can_edit:
            raise ActionError("bk_read_only")
        entry = self.db.get_change(log_id)
        if not entry or entry["action"] == "move" or entry["undone_at"] or not self.db.is_last_change(log_id, entry["appt_id"]):
            raise ActionError("bk_undo_gone")
        if entry["action"] == "cancel":
            row, outs = self.engine.doctor_restore(entry["appt_id"])
            if not row:
                raise ActionError("bk_undo_taken")
            if self.send and outs:
                await self.send(outs)
        elif entry["action"] == "add":
            row, outs = self.engine.doctor_cancel(entry["appt_id"])
            if not row:
                raise ActionError("bk_undo_past")
            if self.send and outs:
                await self.send(outs)
        else:
            self.db.set_fields(entry["appt_id"], json.loads(entry["before"]))
        self.db.mark_undone(log_id, now)

    # ---------- adding ----------
    def free(self, service_id: str, day: date, now: datetime) -> list[datetime]:
        """What patients are offered, and also the times they can no longer ask for: today's, and far ahead."""
        return free_times(self.engine.c, day, service_id, self.db.busy, self.db.is_blocked, now, notice=0)

    def next_free(self, service_id: str, after: date, now: datetime) -> date | None:
        """The first day after `after` with a free time."""
        days = (after + timedelta(days=i) for i in range(1, DAYS_SEARCHED + 1))
        return next((d for d in days if self.free(service_id, d, now)), None)

    def add(self, form, now: datetime) -> int:
        """Book a free time for a patient who called. They agreed on the phone, so it is confirmed; the limits for
        patients do not apply. Returns the booking's id, or raises AddError."""
        if not self.can_edit:
            raise ActionError("bk_read_only")
        get = lambda key: str(form.get(key) or "").strip()  # noqa: E731
        name, phone = self.engine.clean_name(get("name")), self.engine.clean_phone(get("phone"))
        service = self.engine.services.get(get("service"))
        errors = {field: code for field, code, bad in (("service", "service_gone", not service), ("time", "time_pick", not get("time")),
                                                       ("name", "name_short", not name), ("phone", "phone", not phone)) if bad}
        if errors:
            raise AddError(errors)
        try:
            start = datetime.strptime(f"{get('day')}T{get('time')}", FMT)
        except ValueError:
            raise AddError({"time": "time_taken"}) from None
        if same := self.db.same_from_panel(service["id"], start, name, phone):
            return same
        new = None
        if start in self.free(service["id"], start.date(), now):
            new = self.db.book(user_key=PANEL, channel=PANEL, chat_key="", lang=self.engine.c["default_language"], service_id=service["id"],
                               start=start, end=start + timedelta(minutes=service["duration"]), name=name, phone=phone, now=now, confirmed=True)
        if new is None:
            raise AddError({"time": "time_taken"})
        self.db.log_change(new, "add", {}, now)
        return new
