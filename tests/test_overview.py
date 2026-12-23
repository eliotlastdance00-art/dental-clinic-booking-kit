"""Admin v2.3 (issue #53): the Overview page. Numbers come only from the database, seeded here."""
import asyncio
import re
from datetime import datetime, timedelta

import pytest
from aiohttp import CookieJar
from aiohttp.test_utils import TestClient, TestServer

from bot import stats
from bot.admin.auth import Auth
from bot.admin.store import SettingsStore
from bot.storage import Storage
from bot.web import views
from bot.web.overview import first_name, overview
from bot.web.server import AdminApp

T = lambda key: key  # noqa: E731  texts are their keys, so the tests read the structure
NOW = datetime(2026, 12, 22, 10, 0)            # a Tuesday, 10:00 clinic time
WEEKDAYS = ["Mo", "Tu", "We", "Th", "Fr", "Sa", "Su"]


@pytest.fixture
def clinic(tmp_path):
    c = SettingsStore(path=tmp_path / "doctor.json").resolved()
    c["campaigns"] = [{"code": "insta", "name": "Instagram spring"}, {"code": "flyer", "name": "Flyer"}]
    return c


def book(db, start, *, name="Demo Patient", service="consult", minutes=30, campaign=None, user=None):
    return db.book(user_key=user or f"u{start:%d%H%M}", channel="telegram", chat_key="1", lang="en", service_id=service,
                   start=start, end=start + timedelta(minutes=minutes), name=name, phone="+99360000000",
                   now=NOW - timedelta(days=40), campaign=campaign)


def ask(db, text, *, at=NOW - timedelta(hours=2), kind="question", phone="+99361111111", channel="webchat", user="q"):
    return db.add_request(user_key=user, channel=channel, chat_key=user, lang="en", kind=kind, now=at, text=text, phone=phone)


def seeded():
    db = Storage(":memory:")
    day = NOW.replace(hour=0)
    book(db, day.replace(hour=9), name="Aýna Demo")                       # this morning (already past)
    book(db, day.replace(hour=11), name="Merdan Test Demo", campaign="insta")
    cancelled = book(db, day.replace(hour=12), name="Gone Demo")
    db.cancel_by_owner(cancelled, NOW)
    book(db, day.replace(hour=15), name="Jeren", service="diagnostics", minutes=60)
    book(db, day + timedelta(days=1, hours=10), name="Tomorrow Demo", campaign="insta")
    book(db, day - timedelta(days=3, hours=-9), name="Past Demo", campaign="insta")
    book(db, day - timedelta(days=45, hours=-9), name="Old Demo")             # outside 30 days
    ask(db, "Do braces hurt?", user="q1")
    ask(db, "<b>Is Saturday open?</b>", phone="", channel="telegram", user="q2")
    ask(db, "stopped", kind="unfinished", user="q3")                      # not a question
    done = ask(db, "answered already", user="q4")
    db.db.execute("UPDATE requests SET status = 'done' WHERE id = ?", (done,))
    ask(db, "older than 30 days", at=NOW - timedelta(days=31), user="q5")  # still open, but not in the 30-day count
    for i, code in enumerate(["insta", "insta", "insta", "fb"]):
        db.campaign_arrive(f"a{i}", code, NOW - timedelta(days=i + 1))
    db.campaign_arrive("old", "insta", NOW - timedelta(days=60))
    for i in range(4):
        db.add_web_token(f"t{i}", NOW - timedelta(days=i))
    db.add_web_token("t-old", NOW - timedelta(days=31))
    return db


# ---------- data ----------
def test_today_lists_booked_appointments_with_first_names_only(clinic):
    data = overview(seeded(), clinic, NOW, "en")
    assert data["has_db"]
    assert [(r["time"], r["name"]) for r in data["today"]] == [("09:00", "Aýna"), ("11:00", "Merdan"), ("15:00", "Jeren")]
    assert data["today"][2]["service"] == next(s["name"]["en"] for s in clinic["services"] if s["id"] == "diagnostics")
    assert first_name("  ") == "—" and first_name(None) == "—"


def test_next_free_time_skips_notice_and_booked_slots(clinic):
    data = overview(seeded(), clinic, NOW, "en")
    # 60 minutes notice -> 11:00 at the earliest; 11:00 is booked, so 11:30
    assert data["next_free"]["at"] == datetime(2026, 12, 22, 11, 30)
    assert data["next_free"]["service"] == clinic["services"][0]["name"]["en"]


def test_waiting_lists_only_open_questions(clinic):
    data = overview(seeded(), clinic, NOW, "en")
    assert [q["text"] for q in data["questions"]] == ["Do braces hurt?", "<b>Is Saturday open?</b>", "older than 30 days"]
    assert data["questions_total"] == 3


def test_last_30_days_counts_only_stored_rows(clinic):
    db = seeded()
    data = overview(db, clinic, NOW, "en")
    since = NOW - timedelta(days=30)
    s = stats.compute(db.appointments_between(since, NOW + timedelta(days=clinic["booking"]["days_ahead"] + 1)), clinic, NOW)
    assert data["period"] == {"days": 30, "visitors": 4, "questions": 3, "bookings": s["booked"], "visits": s["completed"]}
    # questions: two open and one answered; not the unfinished booking and not the one from 31 days ago
    assert (s["booked"], s["completed"]) == (5, 2)            # the old one and the cancelled one are out; 9:00 today and 3 days ago are visits
    assert data["ads"] == [
        {"code": "insta", "name": "Instagram spring", "chats": 3, "bookings": 3, "visits": 1},
        {"code": "flyer", "name": "Flyer", "chats": 0, "bookings": 0, "visits": 0},
        {"code": "fb", "name": "fb", "chats": 1, "bookings": 0, "visits": 0}]        # a code no longer configured still shows


def test_without_a_database_nothing_is_made_up(clinic):
    data = overview(None, clinic, NOW, "en")
    assert data["has_db"] is False and data["today"] == [] and data["questions"] == [] and data["ads"] == []
    assert data["next_free"] is None and data["period"]["bookings"] == 0
    html = views.dashboard(T, data, plan="standard", health=None, versions=0, csrf="x", now=NOW, weekdays=WEEKDAYS)
    assert html.count("ov_no_db") == 3 and "ov_next_free" not in html


# ---------- page ----------
def render(data, **kw):
    return views.dashboard(T, data, plan="standard", health={"status": "ok"}, versions=2, csrf="tok", now=NOW,
                           weekdays=WEEKDAYS, **kw)


def test_page_shows_the_sections_in_order_with_links(clinic):
    html = render(overview(seeded(), clinic, NOW, "en"), bot="demo_clinic_bot")
    heads = re.findall(r'<h2 id="(ov-\w+)">', html)
    assert heads == ["ov-today", "ov-wait", "ov-last"]
    assert "Tu 22.12" in html and ">11:30<" not in html and "ov_today_word, 11:30" in html
    assert '<span class="badge">3</span>' in html
    assert 'href="https://t.me/demo_clinic_bot"' in html and 'href="tel:+99361111111"' in html
    assert "&lt;b&gt;Is Saturday open?&lt;/b&gt;" in html and "<b>Is Saturday open?" not in html     # patient text is escaped
    assert "ov_ch_webchat" in html and "ov_ch_telegram" in html
    rows = re.findall(r'<tr><th scope="row">([^<]+) <span class="hint">(\w+)</span></th><td>(\d+)</td><td>(\d+)</td><td>(\d+)</td></tr>', html)
    assert rows == [("Instagram spring", "insta", "3", "3", "1"), ("Flyer", "flyer", "0", "0", "0"), ("fb", "fb", "1", "0", "0")]
    foot = re.search(r'<footer class="ov__foot">.*</footer>', html, re.S).group(0)
    assert "plan_label: <b>Standard</b>" in foot and "versions: <b>2</b>" in foot and 'action="/admin/undo"' in foot
    assert html.index("ov-last") < html.index("ov__foot")                  # plan and versions at the bottom


def test_without_a_bot_name_the_page_says_which_command_to_send(clinic):
    html = render(overview(seeded(), clinic, NOW, "en"))
    assert "t.me/" not in html and "ov_answer_cmd" in html and "ov_answer_hint" not in html


def test_empty_states_say_what_to_do_next(clinic):
    clinic["campaigns"] = []
    html = render(overview(Storage(":memory:"), clinic, NOW, "en"))
    assert 'ov_no_bookings <a href="/admin/campaigns">ov_share_ad</a>' in html
    assert 'ov_no_questions <a href="/admin/chat">ov_chat_settings</a>' in html
    assert 'ov_no_ads <a href="/admin/campaigns">ov_make_ad</a>' in html
    assert "badge" not in html and "<table" not in html
    assert re.findall(r'<div class="stat"><span class="hint">(\w+)</span><b>(\d+)</b></div>', html) == [
        ("ov_web_chats", "0"), ("ov_questions", "0"), ("ov_bookings", "0"), ("ov_visits", "0")]


def test_no_free_time_points_to_working_hours(clinic):
    clinic["hours"] = {d: None for d in clinic["hours"]}
    html = render(overview(Storage(":memory:"), clinic, NOW, "en"))
    assert 'ov_no_free <a href="/admin/hours">ov_check_hours</a>' in html


def test_long_lists_are_cut_and_counted(clinic):
    db = Storage(":memory:")
    for i in range(13):
        ask(db, "x" * 400, user=f"p{i}")
    data = overview(db, clinic, NOW, "en")
    html = render(data)
    assert len(data["questions"]) == 10 and "ov_more" in html
    assert "x" * 221 not in html and "x" * 220 + "…" in html


# ---------- route ----------
def client_run(tmp_path, scenario, **kw):
    site = tmp_path / "site"
    site.mkdir(exist_ok=True)
    (site / "index.html").write_text("<h1>public</h1>", encoding="utf-8")
    store = SettingsStore(path=tmp_path / "doctor.json")
    auth = Auth()
    app = AdminApp(store, auth, site_dir=site, uploads_dir=tmp_path / "u", clock=lambda: NOW, **kw).app()

    async def go():
        async with TestClient(TestServer(app), cookie_jar=CookieJar(unsafe=True)) as client:
            await client.get(f"/admin/login?t={auth.new_link_token()}", allow_redirects=False)
            return await scenario(client)
    return asyncio.run(go())


async def get_overview(client):
    r = await client.get("/admin/")
    return r.status, await r.text()


def test_route_reads_the_database(tmp_path):
    status, html = client_run(tmp_path, get_overview, db=seeded())
    assert status == 200
    assert ">Merdan<" in html and "Test Demo" not in html                   # first name only
    assert "Do braces hurt?" in html and 'class="badge">3<' in html
    assert "Last 30 days" in html                                           # English texts from the locale


def test_route_without_database_does_not_crash(tmp_path):
    status, html = client_run(tmp_path, get_overview)
    assert status == 200 and "once the bot is running" in html


def test_a_broken_database_still_shows_the_page(tmp_path):
    class Broken:
        def appointments_between(self, *a):
            raise RuntimeError("disk")
    status, html = client_run(tmp_path, get_overview, db=Broken())
    assert status == 200 and "once the bot is running" in html


def test_web_only_opens_an_existing_database_and_never_creates_one(tmp_path, monkeypatch):
    from bot.__main__ import _existing_db
    path = tmp_path / "data" / "clinic.db"
    monkeypatch.setenv("DB_PATH", str(path))
    assert _existing_db() is None and not path.exists()
    Storage(path).add_web_token("t", NOW)
    db = _existing_db()
    assert db is not None and db.web_visitors_since(NOW - timedelta(days=1)) == 1


def test_overview_texts_exist_in_every_language():
    import json
    from bot.config import ROOT
    keys = {k for k in json.loads((ROOT / "locales" / "en.json").read_text(encoding="utf-8"))["admin"] if k.startswith("ov_")}
    assert len(keys) >= 25
    for lang in ("ru", "tk"):
        admin = json.loads((ROOT / "locales" / f"{lang}.json").read_text(encoding="utf-8"))["admin"]
        assert keys <= {k for k, v in admin.items() if v}, lang
