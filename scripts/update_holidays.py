#!/usr/bin/env python3
"""Fill `holidays_dated` in config/clinic.json with exact dates of Hijri-calendar holidays.

Uses the free Aladhan API (https://aladhan.com/islamic-calendar-api), Umm al-Qura method by default.
For Turkmenistan this matched every official decree checked: Oraza 2023-04-21, 2024-04-10, 2025-03-30 and
Gurban 2023-06-28, 2024-06-16, 2025-06-06.

Official dates are confirmed by decree shortly before each holiday. If a decree differs, edit the entry in
config/clinic.json and remove its "source" field: manual entries are never overwritten.

Usage:
  python scripts/update_holidays.py              # this year + 4 years
  python scripts/update_holidays.py --years 3 --from-year 2027 --dry-run
"""
from __future__ import annotations

import argparse
import json
import sys
import urllib.request
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from bot.holidays import merge_dated, movable_dates  # noqa: E402

API = "https://api.aladhan.com/v1/hToG/{d:02d}-{m:02d}-{y}?calendarMethod={method}"


def aladhan(method: str):
    def to_gregorian(d: int, m: int, y: int) -> date:
        req = urllib.request.Request(API.format(d=d, m=m, y=y, method=method),
                                     headers={"User-Agent": "dental-clinic-booking-kit"})
        with urllib.request.urlopen(req, timeout=20) as r:
            data = json.load(r)
        dd, mm, yy = map(int, data["data"]["gregorian"]["date"].split("-"))
        return date(yy, mm, dd)
    return to_gregorian


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--config", default=str(ROOT / "config" / "clinic.json"))
    ap.add_argument("--from-year", type=int, default=date.today().year)
    ap.add_argument("--years", type=int, default=5)
    ap.add_argument("--method", default="UAQ", help="Aladhan calendarMethod (UAQ, HJCoSA, DIYANET, MATHEMATICAL)")
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()

    path = Path(args.config)
    clinic = json.loads(path.read_text(encoding="utf-8"))
    rules = clinic.get("movable_holidays", [])
    if not rules:
        print("No movable_holidays in config, nothing to do.")
        return 0
    years = range(args.from_year, args.from_year + args.years)
    generated = movable_dates(rules, years, aladhan(args.method))
    clinic["holidays_dated"] = merge_dated(clinic.get("holidays_dated", []), generated, {r["id"] for r in rules}, years)

    for h in clinic["holidays_dated"]:
        if date.fromisoformat(h["date"]).year in years:
            tag = "" if h.get("source") == "hijri" else "  (manual)"
            print(f'{h["date"]}  {h["id"]}{tag}')
    if args.dry_run:
        print("Dry run: config not changed.")
    else:
        path.write_text(json.dumps(clinic, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        print(f"Updated {path.relative_to(ROOT) if path.is_relative_to(ROOT) else path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
