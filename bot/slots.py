"""Pure scheduling logic: which start times are free for a service on a given day.

All datetimes are naive and in the clinic's local time zone. Functions that need the
database take callables (busy, blocked) so they stay easy to test."""
from __future__ import annotations

from datetime import date, datetime, timedelta
from typing import Callable

from .config import DAYS
from .holidays import holiday_on

Busy = Callable[[date], list[tuple[datetime, datetime]]]   # day -> booked intervals
Blocked = Callable[[date], bool]                            # day -> closed by the doctor (vacation, sick day)


def _at(day: date, hm: str) -> datetime:
    h, m = map(int, hm.split(":"))
    return datetime(day.year, day.month, day.day, h, m)


def is_holiday(clinic: dict, day: date) -> bool:
    return holiday_on(clinic, day) is not None


def breaks_for(clinic: dict, day: date) -> list[list[str]]:
    """Breaks on `day`: breaks_by_day[weekday] when the admin panel set breaks per day (an empty list = no break that
    day), otherwise the old one-for-all `breaks`, so configs from before per-day breaks keep working."""
    by_day = clinic.get("breaks_by_day")
    if isinstance(by_day, dict) and DAYS[day.weekday()] in by_day:
        return by_day[DAYS[day.weekday()]] or []
    return clinic.get("breaks", [])


def opening_window(clinic: dict, day: date) -> tuple[datetime, datetime] | None:
    hours = clinic["hours"][DAYS[day.weekday()]]
    if not hours or is_holiday(clinic, day):
        return None
    return _at(day, hours[0]), _at(day, hours[1])


def is_closed(clinic: dict, day: date, blocked: Blocked) -> bool:
    """Nobody is seen on this day: a weekly day off, a holiday, the doctor's day off, or closed with /block."""
    return blocked(day) or opening_window(clinic, day) is None


def _overlaps(a_start, a_end, b_start, b_end) -> bool:
    return a_start < b_end and b_start < a_end


def candidate_starts(clinic: dict, day: date, duration: int) -> list[datetime]:
    """Start times on the slot grid where the whole service fits inside opening hours and outside breaks."""
    window = opening_window(clinic, day)
    if not window:
        return []
    open_, close = window
    step = timedelta(minutes=clinic["booking"]["slot_minutes"])
    length = timedelta(minutes=duration)
    breaks = [(_at(day, a), _at(day, b)) for a, b in breaks_for(clinic, day)]
    out, t = [], open_
    while t + length <= close:
        if not any(_overlaps(t, t + length, bs, be) for bs, be in breaks):
            out.append(t)
        t += step
    return out


def free_starts(clinic: dict, day: date, duration: int, busy: list[tuple[datetime, datetime]], now: datetime,
                notice: int | None = None) -> list[datetime]:
    """Candidate starts minus the past/too-soon ones and those overlapping existing appointments.
    `notice`: minutes from now, instead of what patients have to keep."""
    earliest = now + timedelta(minutes=clinic["booking"].get("min_notice_minutes", 0) if notice is None else notice)
    length = timedelta(minutes=duration)
    return [t for t in candidate_starts(clinic, day, duration)
            if t >= earliest and not any(_overlaps(t, t + length, bs, be) for bs, be in busy)]


def bookable_days(clinic: dict, today: date) -> list[date]:
    """Open days (not weekends-off, not holidays) from today up to booking.days_ahead days ahead."""
    n = clinic["booking"]["days_ahead"]
    return [today + timedelta(days=i) for i in range(n + 1) if opening_window(clinic, today + timedelta(days=i))]


def service_duration(clinic: dict, service_id: str) -> int:
    return next(s["duration"] for s in clinic["services"] if s["id"] == service_id)


def free_times(clinic: dict, day: date, service_id: str, busy: Busy, blocked: Blocked, now: datetime,
               notice: int | None = None) -> list[datetime]:
    """Every free start time for the service on `day` (empty if the day is closed)."""
    if blocked(day):
        return []
    return free_starts(clinic, day, service_duration(clinic, service_id), busy(day), now, notice)


def earliest_slot(clinic: dict, service_id: str, busy: Busy, blocked: Blocked, now: datetime) -> datetime | None:
    """The first free start time for the service within the booking window, or None."""
    for day in bookable_days(clinic, now.date()):
        found = free_times(clinic, day, service_id, busy, blocked, now)
        if found:
            return found[0]
    return None
