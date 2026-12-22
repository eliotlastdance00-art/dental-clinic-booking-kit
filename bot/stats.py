"""Clinic statistics and CSV export, computed from appointment rows (pure functions)."""
from __future__ import annotations

import csv
import io
from collections import Counter
from datetime import datetime

from .storage import FMT


def _no_show(r) -> bool:
    """The doctor marked the patient as not come (admin panel); unmarked past bookings count as visits."""
    return "attended" in r.keys() and r["attended"] == 0


def compute(rows, clinic: dict, now: datetime) -> dict:
    prices = {s["id"]: s["price"] for s in clinic["services"]}
    booked = [r for r in rows if r["status"] == "booked"]
    cancelled = [r for r in rows if r["status"] == "cancelled"]
    past = [r for r in booked if datetime.strptime(r["end"], FMT) <= now and not _no_show(r)]
    upcoming = [r for r in booked if datetime.strptime(r["start"], FMT) > now]
    ratings = [r["rating"] for r in rows if r["rating"] is not None]
    reminded = [r for r in booked if r["reminders"]]
    weekdays = Counter(datetime.strptime(r["start"], FMT).weekday() for r in booked)
    campaigns: dict[str, dict] = {}
    for r in booked:
        code = r["campaign"] if "campaign" in r.keys() else None
        if code:
            d = campaigns.setdefault(code, {"bookings": 0, "visits": 0})
            d["bookings"] += 1
            d["visits"] += datetime.strptime(r["end"], FMT) <= now and not _no_show(r)
    return {
        "total": len(rows),
        "booked": len(booked),
        "cancelled": len(cancelled),
        "cancel_rate": round(100 * len(cancelled) / len(rows)) if rows else 0,
        "completed": len(past),
        "upcoming": len(upcoming),
        "confirmed_rate": round(100 * sum(r["confirmed"] for r in reminded) / len(reminded)) if reminded else 0,
        "revenue": sum(prices.get(r["service_id"], 0) for r in past),
        "pipeline": sum(prices.get(r["service_id"], 0) for r in upcoming),
        "top_services": Counter(r["service_id"] for r in booked).most_common(3),
        "busiest_weekday": weekdays.most_common(1)[0][0] if weekdays else None,
        "avg_rating": round(sum(ratings) / len(ratings), 1) if ratings else None,
        "ratings": len(ratings),
        "campaigns": campaigns,     # code -> bookings (not cancelled) and visits (bookings already past)
    }


EXPORT_FIELDS = ["id", "start", "end", "service_id", "name", "phone", "status", "confirmed", "rating", "channel", "lang", "created_at",
                 "campaign", "attended"]


def to_csv(rows) -> bytes:
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(EXPORT_FIELDS)
    for r in rows:
        w.writerow([r[f] for f in EXPORT_FIELDS])
    return ("﻿" + buf.getvalue()).encode("utf-8")  # BOM so Excel opens Cyrillic/Turkmen text correctly
