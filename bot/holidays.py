"""Public holidays: fixed yearly dates, exact dated holidays (e.g. Oraza / Gurban Bayram) and moved days off.

Config keys used:
  holidays            yearly dates, "MM-DD" or {"date": "MM-DD", "name": {...}}
  holidays_dated      exact dates, {"date": "YYYY-MM-DD", "id": "...", "name": {...}}
                      (filled by scripts/update_holidays.py, can be edited by hand)
  movable_holidays    Hijri rules used by the update script, {"id", "hijri": "MM-DD", "days", "name"}
  holiday_sunday_transfer
                      true: when a holiday block includes a Sunday, the first working day after it is also a
                      day off (Labour Code of Turkmenistan, e.g. Gurban 2024: 16-18 June -> 19 June off).
  days_off            the doctor's own closed dates (vacation, conference), set in the admin panel:
                      {"from": "YYYY-MM-DD", "to": "YYYY-MM-DD" (optional, same day if missing), "note": "..."}.
                      Never moved and never moving anything; a public holiday on the same date keeps its name.
"""
from __future__ import annotations

from datetime import date, timedelta
from typing import Callable

SUNDAY = 6


def _fixed(clinic: dict) -> list[tuple[str, dict | None]]:
    out = []
    for h in clinic.get("holidays", []):
        if isinstance(h, str):
            out.append((h, None))
        else:
            out.append((h["date"], h.get("name")))
    return out


def base_holidays(clinic: dict, year: int) -> dict[date, dict]:
    """Holidays falling in `year` before Sunday transfers: {date: {"id", "name"}}."""
    days: dict[date, dict] = {}
    for mmdd, name in _fixed(clinic):
        m, d = map(int, mmdd.split("-"))
        try:
            days[date(year, m, d)] = {"id": mmdd, "name": name}
        except ValueError:  # 02-29 in a non-leap year
            pass
    for h in clinic.get("holidays_dated", []):
        day = date.fromisoformat(h["date"])
        if day.year == year:
            days[day] = {"id": h.get("id", h["date"]), "name": h.get("name")}
    return days


def own_days_off(clinic: dict, year: int) -> dict[date, dict]:
    """The doctor's days off (config days_off) that fall in `year`: {date: {"id": "day_off", "name": None, "off": True,
    "note"}}."""
    out: dict[date, dict] = {}
    for r in clinic.get("days_off", []):
        first = date.fromisoformat(r["from"])
        last = date.fromisoformat(r.get("to") or r["from"])
        day = max(first, date(year, 1, 1))
        while day <= last and day.year == year:
            out[day] = {"id": "day_off", "name": None, "off": True, "note": r.get("note", "")}
            day += timedelta(days=1)
    return out


def closed_days(clinic: dict, year: int) -> dict[date, dict]:
    """All days off in `year`: public holidays, moved days off ("moved": True) and the doctor's own ("off": True)."""
    # look one year around so a block at the year edge still produces its transfer day
    days: dict[date, dict] = {}
    for y in (year - 1, year, year + 1):
        days.update(base_holidays(clinic, y))
    if clinic.get("holiday_sunday_transfer"):
        extra: dict[date, dict] = {}
        for day in sorted(days):
            if day - timedelta(days=1) in days:
                continue  # not the start of a block
            block = [day]
            while block[-1] + timedelta(days=1) in days:
                block.append(block[-1] + timedelta(days=1))
            if any(d.weekday() == SUNDAY for d in block):
                nxt = block[-1] + timedelta(days=1)
                while nxt.weekday() == SUNDAY or nxt in days or nxt in extra:
                    nxt += timedelta(days=1)
                extra[nxt] = {**days[block[0]], "moved": True}
        days.update(extra)
    out = own_days_off(clinic, year)
    out.update({d: v for d, v in days.items() if d.year == year})      # a public holiday keeps its own name
    return out


def holiday_on(clinic: dict, day: date) -> dict | None:
    return closed_days(clinic, day.year).get(day)


def upcoming(clinic: dict, today: date, within_days: int = 60) -> list[tuple[date, dict]]:
    """Days off from today up to `within_days` ahead, sorted."""
    end = today + timedelta(days=within_days)
    found: dict[date, dict] = {}
    for y in range(today.year, end.year + 1):
        found.update(closed_days(clinic, y))
    return sorted((d, v) for d, v in found.items() if today <= d <= end)


# ---------- Hijri → Gregorian (used by scripts/update_holidays.py) ----------
def hijri_years_overlapping(year: int) -> range:
    """Hijri years that can have days inside Gregorian `year` (a Hijri year is ~354 days)."""
    approx = int((year - 622) * 33 / 32)
    return range(approx - 1, approx + 3)


def movable_dates(rules: list[dict], years: range, to_gregorian: Callable[[int, int, int], date]) -> list[dict]:
    """Expand Hijri rules into exact dated holidays inside the given Gregorian years.

    `to_gregorian(day, month, hijri_year)` converts one Hijri date (network call in the script, fake in tests).
    """
    out = []
    for rule in rules:
        hm, hd = map(int, rule["hijri"].split("-"))
        seen = set()
        for gy in years:
            for hy in hijri_years_overlapping(gy):
                if hy in seen:
                    continue
                seen.add(hy)
                first = to_gregorian(hd, hm, hy)
                for i in range(rule.get("days", 1)):
                    day = first + timedelta(days=i)
                    if day.year in years:
                        out.append({"date": day.isoformat(), "id": rule["id"], "name": rule["name"], "source": "hijri"})
    return sorted(out, key=lambda h: h["date"])


def merge_dated(existing: list[dict], generated: list[dict], rule_ids: set[str], years: range) -> list[dict]:
    """Replace previously generated entries for these rules/years.

    Manual entries (no "source": "hijri") win: if the owner typed the official dates of e.g. Oraza 2027 by hand,
    no generated Oraza 2027 dates are added.
    """
    def year(h):
        return date.fromisoformat(h["date"]).year

    keep = [h for h in existing if not (h.get("source") == "hijri" and h.get("id") in rule_ids and year(h) in years)]
    manual = {(h.get("id"), year(h)) for h in keep if h.get("source") != "hijri"}
    merged = keep + [g for g in generated if (g["id"], year(g)) not in manual]
    return sorted(merged, key=lambda h: h["date"])
