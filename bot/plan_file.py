"""The doctor's plan, its last day and its payments: data/plan.json.

It is separate from the doctor's settings (data/doctor.json) on purpose: the admin panel edits and undoes the settings,
and neither may change the plan. Only the provider writes this file, with `python -m bot plan`.
Without the file, the plan named in the settings is used and has no end."""
from __future__ import annotations

import calendar
import json
import logging
import os
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Callable

from .config import ROOT, ConfigError
from .core.plans import FEATURES, PLANS, RETIRED
from .files import write_json

log = logging.getLogger("dental-bot")
NOTE_MAX = 200


class PlanError(ConfigError):
    """The plan file or a change to it is not valid."""


def plan_path() -> Path:
    return Path(os.getenv("DATA_DIR") or ROOT / "data") / "plan.json"


def add_months(day: date, months: int) -> date:
    """The same day of a later month; the 31st becomes the last day of a shorter month."""
    y, m = divmod(day.year * 12 + day.month - 1 + months, 12)
    return date(y, m + 1, min(day.day, calendar.monthrange(y, m + 1)[1]))


def _day(value, name: str) -> date | None:
    if value is None:
        return None
    try:
        return date.fromisoformat(value)
    except (TypeError, ValueError):
        raise PlanError(f"{name} must be a date like 2027-01-31") from None


def _check(data) -> dict:
    if not isinstance(data, dict):
        raise PlanError("the plan file must hold an object")
    if data.get("package") not in PLANS:
        raise PlanError(f"package (the plan) must be one of {', '.join(PLANS)}")
    start, until = _day(data.get("start"), "start"), _day(data.get("until"), "until")
    if start and until and until < start:
        raise PlanError("the last day is before the first day")
    feats = data.get("features", {})
    if not isinstance(feats, dict) or any(k not in FEATURES or not isinstance(v, bool) for k, v in feats.items()):
        raise PlanError("features must map known feature names to true/false")
    history = data.get("history", [])
    if not isinstance(history, list) or not all(isinstance(h, dict) for h in history):
        raise PlanError("history must be a list of changes")
    return data


def _amount(value: str | None) -> str | None:
    """Money stays text ("450.50"): a float would change the number."""
    if value is None:
        return None
    try:
        n = Decimal(str(value).strip())
    except InvalidOperation:
        n = None
    if n is None or not n.is_finite() or n < 0 or n != round(n, 2):
        raise PlanError("the amount must be a number like 450 or 450.50")
    return format(n, "f")


class PlanFile:
    def __init__(self, path: Path | None = None):
        self.path = Path(path or plan_path())
        self.copy = self.path.with_name(self.path.name + ".bak")      # the last good version

    def load(self) -> dict | None:
        """The active plan, or None when there is no plan file. A broken file falls back to the last good copy."""
        if not self.path.exists():
            return None
        try:
            return self._read(self.path)
        except (OSError, ValueError) as ex:
            log.error("%s is broken (%s); using the last good copy", self.path.name, ex)
        try:
            return self._read(self.copy)
        except (OSError, ValueError):
            log.error("%s has no good copy; using the plan from the settings", self.path.name)
            return None

    @staticmethod
    def _read(path: Path) -> dict:
        return _check(json.loads(path.read_text(encoding="utf-8")))

    def apply(self, raw: dict) -> dict:
        """The settings with the plan from this file. The settings' own plan and feature switches are then ignored."""
        plan = self.load()
        if plan is None:
            return raw
        out = {k: v for k, v in raw.items() if k not in ("plan", "package", "features")}
        return {**out, "package": plan["package"], "features": dict(plan.get("features", {})), "package_until": plan.get("until")}

    # ---------- changes (the provider's command) ----------
    def set(self, package: str, *, now: datetime, months: int | None = None, until: date | None = None, endless: bool = False,
            features: dict | None = None, amount: str | None = None, currency: str | None = None, note: str = "") -> dict:
        """Start a plan or switch to another one. Without a new end the current one stays, so an upgrade keeps its last day."""
        if sum([months is not None, until is not None, endless]) > 1:
            raise PlanError("give only one of: months, last day, no end")
        old, today = self._current(), now.date()
        if months is not None:
            until = add_months(today, self._months(months))
        elif until is None and not endless:
            if old is None:
                raise PlanError("a new plan needs an end: months, a last day, or no end")
            until = _day(old.get("until"), "until")
        if until and until < today:
            raise PlanError(f"the last day {until} is in the past")
        base = old or {"features": {k: v for k, v in (features or {}).items() if k not in RETIRED}}
        return self._save({**base, "package": package, "start": today.isoformat(), "until": until and until.isoformat()},
                          "set", now, amount, currency, note)

    def extend(self, months: int, *, now: datetime, amount: str | None = None, currency: str | None = None, note: str = "") -> dict:
        """Add months after the last day. A plan that already ended continues from today."""
        old = self._current()
        if old is None:
            raise PlanError("there is no plan to extend; use set first")
        until = _day(old.get("until"), "until")
        if until is None:
            raise PlanError("this plan has no end, so there is nothing to extend")
        until = add_months(max(until, now.date()), self._months(months))
        return self._save({**old, "until": until.isoformat()}, "extend", now, amount, currency, note)

    def _current(self) -> dict | None:
        """The plan to change. A broken file stops the change: writing over it could lose the payment history."""
        if not self.path.exists():
            return None
        try:
            return self._read(self.path)
        except (OSError, ValueError) as ex:
            raise PlanError(f"{self.path} is broken ({ex}). Repair it or copy {self.copy.name} over it, then try again") from ex

    @staticmethod
    def _months(months: int) -> int:
        if not 1 <= months <= 60:
            raise PlanError("months must be from 1 to 60")
        return months

    def _save(self, data: dict, action: str, now: datetime, amount: str | None, currency: str | None, note: str) -> dict:
        amount, note = _amount(amount), " ".join(note.split())
        if len(note) > NOTE_MAX:
            raise PlanError(f"the note can have at most {NOTE_MAX} characters")
        entry = {"at": now.isoformat(timespec="minutes"), "action": action, "package": data["package"], "until": data["until"]}
        if amount is not None:
            entry.update(amount=amount, currency=currency)
        if note:
            entry["note"] = note
        data = _check({**data, "history": [*data.get("history", []), entry]})
        write_json(self.path, data)
        write_json(self.copy, data)
        return data


class PlanWatch:
    """Lets a running bot notice a change of the plan file: call check() from time to time."""

    def __init__(self, file: PlanFile, on_change: Callable[[], None]):
        self.file, self.on_change = file, on_change
        self.seen = self._stamp()

    def _stamp(self) -> tuple | None:
        try:
            st = self.file.path.stat()
        except OSError:
            return None
        return st.st_mtime_ns, st.st_size, st.st_ino

    def check(self) -> bool:
        stamp = self._stamp()
        if stamp == self.seen:
            return False
        try:
            self.on_change()
        except Exception:            # stay on the old plan and try again at the next check
            log.exception("The changed plan could not be used")
            return False
        self.seen = stamp
        log.info("The plan file changed; the new plan is active")
        return True
