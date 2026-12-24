"""Run the admin panel with the demo settings on 127.0.0.1, for screenshots (scripts/admin_screenshots.mjs).

Writes a one-time login link to the file given as the first argument, then serves until stopped. Uses a temporary
folder, so the real settings are never touched. Not for production: run `python -m bot` for that."""
from __future__ import annotations

import sys
import tempfile
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

from aiohttp import web

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from bot import usage  # noqa: E402
from bot.admin.auth import Auth  # noqa: E402
from bot.admin.store import SettingsStore  # noqa: E402
from bot.core import Engine  # noqa: E402
from bot.storage import PANEL, Storage  # noqa: E402
from bot.web.server import AdminApp  # noqa: E402

PORT = 8099


def demo_db(path: Path, timezone: str) -> Storage:
    """Made-up bookings, questions and ad visits for the Overview. Names and numbers are fake."""
    db = Storage(path)
    now = datetime.now(ZoneInfo(timezone)).replace(tzinfo=None, second=0, microsecond=0)
    day = now.replace(hour=0, minute=0)
    made = now - timedelta(days=40)

    def book(start, name, service="consult", minutes=30, campaign=None):
        db.book(user_key=f"demo-{start:%m%d%H%M}", channel="telegram", chat_key="0", lang="en", service_id=service, start=start,
                end=start + timedelta(minutes=minutes), name=name, phone="+99360000000", now=made, campaign=campaign)
    book(day.replace(hour=9), "Aýna Demo")
    book(day.replace(hour=11, minute=30), "Merdan Demo", campaign="insta")
    book(day.replace(hour=15), "Jeren Demo", service="diagnostics", minutes=60)
    tomorrow = day + timedelta(days=1)
    book(tomorrow.replace(hour=10), "Batyr Demo", campaign="flyer")
    book(tomorrow.replace(hour=12), "Ogulgerek Demo")
    phoned = db.book(user_key=PANEL, channel=PANEL, chat_key="", lang="en", service_id="consult", start=tomorrow.replace(hour=14),
                     end=tomorrow.replace(hour=14, minute=30), name="Jeren Demo", phone="+99363000000", now=now, confirmed=True)
    db.log_change(phoned, "add", {}, now - timedelta(minutes=30))            # the doctor added it for a patient who called
    book(tomorrow.replace(hour=16), "Anna Demo", service="diagnostics", minutes=60)
    rows = db.appointments_between(tomorrow, tomorrow + timedelta(days=1))
    db.confirm_by_owner(rows[0]["id"], now)                                  # a confirmed one, logged so Undo shows
    db.log_change(rows[0]["id"], "confirm", {"confirmed": 0}, now - timedelta(minutes=20))
    db.cancel_by_owner(rows[1]["id"], now)                                   # a cancelled one, with its reason
    db.log_change(rows[1]["id"], "cancel", {"status": "booked"}, now - timedelta(minutes=5), "The doctor is at a conference")
    closed = day + timedelta(days=3)                                         # a closed day that still has bookings
    for hour, name, channel in ((9, "Maral Demo", "telegram"), (10, "Selbi Demo", "webchat"), (11, "Kerim Demo", "telegram")):
        db.book(user_key=f"demo-closed-{hour}", channel=channel, chat_key="0", lang="en", service_id="consult", start=closed.replace(hour=hour),
                end=closed.replace(hour=hour, minute=30), name=name, phone="+99364000000", now=made)
    db.add_block(closed.date(), now)
    for row in db.appointments_between(closed, closed + timedelta(days=1))[:2]:
        db.tell(row, now)
    for i in range(1, 12):
        book(day - timedelta(days=2 * i) + timedelta(hours=10), f"Demo {i}", campaign="insta" if i % 3 == 0 else None)
    db.add_request(user_key="demo-q1", channel="webchat", chat_key="demo-q1", lang="en", kind="question",
                   now=now - timedelta(hours=3), text="Do metal braces hurt in the first week?", phone="+99361000000")
    db.add_request(user_key="demo-q2", channel="telegram", chat_key="0", lang="ru", kind="question",
                   now=now - timedelta(hours=1), text="Можно прийти в субботу после 12?", phone="+99362000000")
    for i in range(9):
        db.campaign_arrive(f"demo-a{i}", "insta" if i < 7 else "flyer", now - timedelta(days=i + 1))
    for i in range(23):
        db.add_web_token(f"demo-t{i}", now - timedelta(days=i))
    last_month = now.replace(day=1) - timedelta(days=1)
    for kind, before, this in (("bookings", 14, 11), ("chats", 17, 12), ("reminders", 25, 19), ("recalls", 3, 2)):
        for at, n in ((last_month, before), (now, this)):
            for _ in range(n):
                usage.count(db, kind, at)
    return db


def main(link_file: str) -> None:
    tmp = Path(tempfile.mkdtemp(prefix="admin-demo-"))
    (tmp / "site").mkdir()
    (tmp / "site" / "index.html").write_text("<h1>Demo site</h1>", encoding="utf-8")
    store = SettingsStore(path=tmp / "doctor.json")
    raw = store.load_raw()
    raw["owner_language"] = "en"
    if raw.get("doctor", {}).get("bio", {}).get("ru"):
        raw["doctor"]["bio"]["ru"] = ""          # one empty translation, so the language tabs show their "empty" marker
    raw["breaks"] = []                           # a break per day, and two days off, for the Hours page
    raw["breaks_by_day"] = {d: [["13:00", "14:00"]] for d in ("mon", "tue", "wed", "thu", "fri")} | {"sat": [], "sun": []}
    raw["breaks_by_day"]["wed"] = [["12:30", "13:00"]]
    soon = datetime.now(ZoneInfo(store.resolved()["timezone"])).date() + timedelta(days=20)
    raw["days_off"] = [{"from": soon.isoformat(), "to": (soon + timedelta(days=4)).isoformat(), "note": "Vacation"},
                       {"from": (soon + timedelta(days=12)).isoformat(), "note": "Conference in Ashgabat"}]
    raw["campaigns"] = [{"code": "insta", "name": "Instagram, spring"}, {"code": "flyer", "name": "Flyer at the school"}]
    store.save(raw)
    auth = Auth()
    Path(link_file).write_text(f"http://127.0.0.1:{PORT}/admin/login?t={auth.new_link_token()}\n", encoding="utf-8")
    db = demo_db(tmp / "demo.db", store.resolved()["timezone"])
    engine = Engine(store.resolved(), db, owners=[])          # so the Bookings page shows its buttons; nothing is sent
    store.on_saved = engine.reload                            # as in `python -m bot`
    app = AdminApp(store, auth, site_dir=tmp / "site", uploads_dir=tmp / "uploads", db=db, engine=engine).app()
    web.run_app(app, host="127.0.0.1", port=PORT, print=None)


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else "admin-login.txt")
