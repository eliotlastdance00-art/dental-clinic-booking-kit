"""Data for the admin Overview page, read only from the database (nothing estimated).

Works without the bot (web-only mode): with no database it returns `has_db=False` and empty lists."""
from __future__ import annotations

from datetime import datetime, timedelta

from .. import stats as stats_mod
from .. import usage
from ..config import text
from ..slots import earliest_slot
from ..storage import FMT, Storage

PERIOD_DAYS = 30
QUESTIONS_SHOWN = 10


def first_name(name: str | None) -> str:
    """Only the first name on the overview: enough to recognise the patient, less to show on a shared screen."""
    return (str(name or "").split() or ["—"])[0]


def overview(db: Storage | None, c: dict, now: datetime, lang: str) -> dict:
    out = {"has_db": db is not None, "today": [], "next_free": None, "questions": [], "questions_total": 0,
           "period": {"days": PERIOD_DAYS, "visitors": 0, "questions": 0, "bookings": 0, "visits": 0}, "ads": [],
           "usage": usage.report(db, now)}
    if db is None:
        return out
    services = {s["id"]: s for s in c["services"]}
    day0 = now.replace(hour=0, minute=0, second=0, microsecond=0)
    for r in db.appointments_between(day0, day0 + timedelta(days=1)):
        if r["status"] == "booked":
            svc = services.get(r["service_id"])
            out["today"].append({"time": datetime.strptime(r["start"], FMT).strftime("%H:%M"), "name": first_name(r["name"]),
                                 "service": text(svc["name"], lang, c["default_language"]) if svc else r["service_id"]})
    first = c["services"][0]
    slot = earliest_slot(c, first["id"], db.busy, db.is_blocked, now)
    if slot:
        out["next_free"] = {"at": slot, "service": text(first["name"], lang, c["default_language"])}
    questions = [r for r in db.open_requests(limit=300) if r["kind"] == "question"]
    out["questions_total"] = len(questions)
    out["questions"] = [{"id": r["id"], "text": r["text"] or "", "phone": r["phone"] or "", "channel": r["channel"],
                         "at": datetime.strptime(r["created_at"], FMT)} for r in questions[:QUESTIONS_SHOWN]]
    since = now - timedelta(days=PERIOD_DAYS)
    rows = db.appointments_between(since, now + timedelta(days=c["booking"]["days_ahead"] + 1))
    s = stats_mod.compute(rows, c, now)        # the same rows and rules as /stats in Telegram
    out["period"].update(visitors=db.web_visitors_since(since), questions=db.questions_since(since),
                         bookings=s["booked"], visits=s["completed"])
    arrivals = db.campaign_arrivals(since)
    names = {x["code"]: x["name"] for x in c.get("campaigns", [])}
    for code in list(names) + sorted((set(arrivals) | set(s["campaigns"])) - set(names)):
        b = s["campaigns"].get(code, {})
        out["ads"].append({"code": code, "name": names.get(code, code), "chats": arrivals.get(code, 0),
                           "bookings": b.get("bookings", 0), "visits": b.get("visits", 0)})
    return out
