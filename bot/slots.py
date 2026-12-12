"""Pure scheduling logic: which start times are free for a service on a given day.

All datetimes are naive and in the clinic's local time zone."""
from __future__ import annotations

from datetime import date, datetime, timedelta

from .config import DAYS


def _at(day: date, hm: str) -> datetime:
    h, m = map(int, hm.split(":"))
    return datetime(day.year, day.month, day.day, h, m)


def opening_window(clinic: dict, day: date) -> tuple[datetime, datetime] | None:
    hours = clinic["hours"][DAYS[day.weekday()]]
    if not hours:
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
    """Open days from today up to booking.days_ahead days ahead."""
    n = clinic["booking"]["days_ahead"]
    return [today + timedelta(days=i) for i in range(n + 1) if opening_window(clinic, today + timedelta(days=i))]
