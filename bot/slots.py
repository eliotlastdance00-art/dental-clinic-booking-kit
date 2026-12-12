"""Pure scheduling logic: which start times are free for a service on a given day.

All datetimes are naive and in the clinic's local time zone. Functions that need the
database take callables (busy, blocked) so they stay easy to test."""
from __future__ import annotations

from datetime import date, datetime, timedelta
from typing import Callable

from .config import DAYS
from .holidays import holiday_on

Busy = Callable[[str, date], list[tuple[datetime, datetime]]]   # (doctor_id, day) -> busy intervals
Blocked = Callable[[str, date], bool]                            # (doctor_id, day) -> day blocked for doctor


def _at(day: date, hm: str) -> datetime:
    h, m = map(int, hm.split(":"))
    return datetime(day.year, day.month, day.day, h, m)


def is_holiday(clinic: dict, day: date) -> bool:
    return holiday_on(clinic, day) is not None


def opening_window(clinic: dict, day: date) -> tuple[datetime, datetime] | None:
    hours = clinic["hours"][DAYS[day.weekday()]]
    if not hours or is_holiday(clinic, day):
        return None
    return _at(day, hours[0]), _at(day, hours[1])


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
    breaks = [(_at(day, a), _at(day, b)) for a, b in clinic.get("breaks", [])]
    out, t = [], open_
    while t + length <= close:
        if not any(_overlaps(t, t + length, bs, be) for bs, be in breaks):
            out.append(t)
        t += step
    return out


def free_starts(clinic: dict, day: date, duration: int, busy: list[tuple[datetime, datetime]], now: datetime) -> list[datetime]:
    """Candidate starts minus the past/too-soon ones and those overlapping existing appointments."""
    earliest = now + timedelta(minutes=clinic["booking"].get("min_notice_minutes", 0))
    length = timedelta(minutes=duration)
    return [t for t in candidate_starts(clinic, day, duration)
            if t >= earliest and not any(_overlaps(t, t + length, bs, be) for bs, be in busy)]


def bookable_days(clinic: dict, today: date) -> list[date]:
    """Open days (not weekends-off, not holidays) from today up to booking.days_ahead days ahead."""
    n = clinic["booking"]["days_ahead"]
    return [today + timedelta(days=i) for i in range(n + 1) if opening_window(clinic, today + timedelta(days=i))]


def doctors_for(clinic: dict, service_id: str) -> list[str]:
    return [d["id"] for d in clinic["doctors"] if service_id in d["services"]]


def free_by_time(clinic: dict, day: date, service_id: str, doctor_ids: list[str], busy: Busy, blocked: Blocked,
                 now: datetime) -> dict[datetime, str]:
    """For 'any doctor': every free start time on `day`, mapped to the doctor who takes it.
    When several doctors are free, the one with fewer appointments that day is chosen (spreads the load)."""
    duration = next(s["duration"] for s in clinic["services"] if s["id"] == service_id)
    load, options = {}, {}
    for did in doctor_ids:
        if blocked(did, day):
            continue
        b = busy(did, day)
        load[did] = len(b)
        for t in free_starts(clinic, day, duration, b, now):
            options.setdefault(t, []).append(did)
    return {t: min(ds, key=lambda d: (load[d], doctor_ids.index(d))) for t, ds in sorted(options.items())}


def earliest_slot(clinic: dict, service_id: str, doctor_ids: list[str], busy: Busy, blocked: Blocked,
                  now: datetime) -> tuple[datetime, str] | None:
    """The first free (start, doctor) for the service within the booking window, or None."""
    for day in bookable_days(clinic, now.date()):
        found = free_by_time(clinic, day, service_id, doctor_ids, busy, blocked, now)
        if found:
            t = min(found)
            return t, found[t]
    return None
