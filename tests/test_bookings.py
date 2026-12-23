"""Admin v2.4 (issue #54): the Bookings page. Actions go through the engine and storage the Telegram flow uses."""
import asyncio
import re
from datetime import date, datetime, timedelta

import pytest
from aiohttp import CookieJar
from aiohttp.test_utils import TestClient, TestServer

from bot import stats
from bot.admin.auth import Auth
from bot.admin.store import SettingsStore
from bot.core import Engine
from bot.storage import Storage
from bot.web import views
from bot.web.bookings import DAYS_SHOWN, ActionError, Desk, parse_day, status_of
from bot.web.server import AdminApp

T = lambda key: key  # noqa: E731
NOW = datetime(2026, 12, 22, 12, 0)          # Tuesday noon, clinic time
TODAY = NOW.replace(hour=0)
WEEKDAYS = ["Mo", "Tu", "We", "Th", "Fr", "Sa", "Su"]


def book(db, start, *, name="Demo Patient", user=None, channel="telegram", campaign=None, minutes=30, lang="en"):
    return db.book(user_key=user or f"u{start:%d%H%M}", channel=channel, chat_key=f"chat-{start:%d%H%M}", lang=lang,
                   service_id="consult", start=start, end=start + timedelta(minutes=minutes), name=name, phone="+99360000000",
                   now=NOW - timedelta(days=5), campaign=campaign)


@pytest.fixture
def world(tmp_path):
    store = SettingsStore(path=tmp_path / "doctor.json")
    c = store.resolved()
    db = Storage(":memory:")
    engine = Engine(c, db, owners=[("telegram", "900")])
    engine.now = lambda: NOW
    ids = {
        "past": book(db, TODAY.replace(hour=9), name="Past Demo"),
        "soon": book(db, TODAY.replace(hour=15), name="Soon Demo", channel="webchat", campaign="insta", lang="ru"),
        "tomorrow": book(db, TODAY + timedelta(days=1, hours=10), name="Tomorrow Demo"),
        "next_week": book(db, TODAY + timedelta(days=9, hours=10), name="Later Demo"),
    }
    sent = []

    async def send(outs):
        sent.extend(outs)
        return len(outs)
    return dict(store=store, c=c, db=db, engine=engine, ids=ids, sent=sent, send=send, tmp=tmp_path,
                desk=Desk(db, engine, send))


def run(coro):
    return asyncio.run(coro)


# ---------- list ----------
def test_list_shows_today_and_the_next_7_days(world):
    days = world["desk"].days(world["c"], "en", NOW.date(), NOW)
    assert len(days) == DAYS_SHOWN == 8 and days[0]["day"] == NOW.date() and days[-1]["day"] == NOW.date() + timedelta(days=7)
    today = days[0]["items"]
    assert [(r["time"], r["name"], r["status"]) for r in today] == [("09:00", "Past Demo", "to_mark"), ("15:00", "Soon Demo", "not_confirmed")]
    assert today[1]["channel"] == "webchat" and today[1]["campaign"] == "insta" and today[1]["end"] == "15:30"
    assert [r["name"] for r in days[1]["items"]] == ["Tomorrow Demo"]
    assert all(not d["items"] for d in days[2:])                    # the booking in 9 days is on another page
    later = world["desk"].days(world["c"], "en", NOW.date() + timedelta(days=7), NOW)
    assert [r["name"] for d in later for r in d["items"]] == ["Later Demo"]


def test_status_and_actions_per_row(world):
    db, ids = world["db"], world["ids"]
    rows = {k: db.get(v) for k, v in ids.items()}
    assert status_of(rows["past"], NOW) == "to_mark" and status_of(rows["soon"], NOW) == "not_confirmed"
    items = {r["name"]: r["actions"] for d in world["desk"].days(world["c"], "en", NOW.date(), NOW) for r in d["items"]}
    assert items == {"Past Demo": ["visited", "no_show"], "Soon Demo": ["confirm", "cancel"], "Tomorrow Demo": ["confirm", "cancel"]}


def test_date_picker_accepts_only_sane_dates():
    today = date(2026, 12, 22)
    assert parse_day("2026-12-25", today) == date(2026, 12, 25)
    assert parse_day("2026-13-40", today) == today and parse_day(None, today) == today and parse_day("x", today) == today
    assert parse_day("2030-01-01", today) == today                  # more than a year away


# ---------- actions ----------
def test_confirm(world):
    run(world["desk"].act(world["ids"]["soon"], "confirm", NOW))
    assert world["db"].get(world["ids"]["soon"])["confirmed"] == 1
    with pytest.raises(ActionError, match="bk_gone"):
        run(world["desk"].act(world["ids"]["soon"], "confirm", NOW))     # already confirmed: nothing to do
    with pytest.raises(ActionError, match="bk_gone"):
        run(world["desk"].act(world["ids"]["past"], "confirm", NOW))     # started already


def test_visited_and_no_show_count_in_stats(world):
    db, ids = world["db"], world["ids"]
    run(world["desk"].act(ids["past"], "no_show", NOW))
    assert db.get(ids["past"])["attended"] == 0
    s = stats.compute(db.appointments_between(TODAY, TODAY + timedelta(days=1)), world["c"], NOW)
    assert s["completed"] == 0                                         # a no-show is not a visit
    run(world["desk"].undo(db.recent_changes(1)[0]["id"], NOW))
    run(world["desk"].act(ids["past"], "visited", NOW))
    assert db.get(ids["past"])["attended"] == 1
    with pytest.raises(ActionError, match="bk_gone"):
        run(world["desk"].act(ids["soon"], "visited", NOW))             # not started yet


def test_cancel_uses_the_engine_and_tells_the_patient(world):
    db, ids = world["db"], world["ids"]
    db.add_waitlist(user_key="w1", channel="telegram", chat_key="w1", lang="en", service_id="consult", day=NOW.date(), now=NOW)
    run(world["desk"].act(ids["soon"], "cancel", NOW, reason="  The doctor  is <ill>  "))
    assert db.get(ids["soon"])["status"] == "cancelled"
    patient, waiting = world["sent"]
    assert (patient.channel, patient.chat) == ("webchat", "chat-221500")
    assert "Причина: The doctor is &lt;ill&gt;" in patient.reply.text          # patient's language, escaped, spaces tidied
    assert "отменила" in patient.reply.text
    assert waiting.chat == "w1"                                        # the freed time goes to the waiting list, as in Telegram
    log = db.recent_changes(1)[0]
    assert (log["action"], log["reason"]) == ("cancel", "The doctor is <ill>")


def test_cancel_without_reason_and_too_long_reason(world):
    with pytest.raises(ActionError, match="bk_reason_long"):
        run(world["desk"].act(world["ids"]["tomorrow"], "cancel", NOW, reason="x" * 201))
    assert world["db"].get(world["ids"]["tomorrow"])["status"] == "booked" and not world["sent"]
    run(world["desk"].act(world["ids"]["tomorrow"], "cancel", NOW))
    assert "Reason" not in world["sent"][0].reply.text


def test_telegram_cancel_still_works_the_same_way(world):
    row, outs = world["engine"].doctor_cancel(world["ids"]["tomorrow"])
    assert row["name"] == "Tomorrow Demo" and "cancelled your appointment" in outs[0].reply.text
    assert world["engine"].doctor_cancel(world["ids"]["tomorrow"]) == (None, [])


# ---------- undo ----------
def test_undo_confirm_and_only_the_newest_change(world):
    db, desk, ids = world["db"], world["desk"], world["ids"]
    run(desk.act(ids["soon"], "confirm", NOW))
    run(desk.act(ids["soon"], "cancel", NOW))
    first, second = sorted(r["id"] for r in db.recent_changes())
    with pytest.raises(ActionError, match="bk_undo_gone"):
        run(desk.undo(first, NOW))                                     # the cancel came later
    run(desk.undo(second, NOW))
    assert db.get(ids["soon"])["status"] == "booked"
    assert "is back on" not in world["sent"][-1].reply.text and "снова в силе" in world["sent"][-1].reply.text
    run(desk.undo(first, NOW))
    assert db.get(ids["soon"])["confirmed"] == 0
    with pytest.raises(ActionError, match="bk_undo_gone"):
        run(desk.undo(first, NOW))                                     # once only


def test_undo_cancel_needs_the_time_still_free(world):
    db, desk, ids = world["db"], world["desk"], world["ids"]
    run(desk.act(ids["tomorrow"], "cancel", NOW))
    book(db, TODAY + timedelta(days=1, hours=10), name="New Patient", user="other")
    with pytest.raises(ActionError, match="bk_undo_taken"):
        run(desk.undo(db.recent_changes(1)[0]["id"], NOW))
    assert db.get(ids["tomorrow"])["status"] == "cancelled"


def test_without_engine_the_page_is_read_only(world):
    desk = Desk(world["db"], None, None)
    assert not desk.can_edit
    assert all(not r["actions"] for d in desk.days(world["c"], "en", NOW.date(), NOW) for r in d["items"])
    with pytest.raises(ActionError, match="bk_read_only"):
        run(desk.act(world["ids"]["soon"], "confirm", NOW))
    assert world["db"].get(world["ids"]["soon"])["confirmed"] == 0


# ---------- page ----------
def test_view_rows_forms_and_cancel_without_javascript(world):
    desk = world["desk"]
    html = views.bookings(T, desk.days(world["c"], "en", NOW.date(), NOW), desk.changes(world["c"], "en"), first=NOW.date(),
                          today=NOW.date(), csrf="tok", weekdays=WEEKDAYS, has_db=True, can_edit=True, reason_max=200)
    assert len(re.findall(r'<section class="card bk__day[ "]', html)) == 8
    assert "Tu 22.12 · bk_today_word" in html and "bk_none" in html
    soon = re.search(rf'<li class="bk bk--not_confirmed" id="b{world["ids"]["soon"]}">.*?</li>', html, re.S).group(0)
    assert "15:00–15:30" in soon and "ov_ch_webchat · bk_ad <b>insta</b>" in soon and 'href="tel:+99360000000"' in soon
    assert soon.count('name="csrf" value="tok"') == 2 and soon.count('name="from" value="2026-12-22"') == 2
    assert '<details class="bk__cancel"><summary' in soon and 'name="reason" maxlength="200"' in soon
    assert 'href="/admin/bookings?from=2026-12-15"' in html and 'href="/admin/bookings?from=2026-12-29"' in html
    assert 'href="/admin/bookings">bk_today' not in html                # already on today


def test_view_read_only_and_no_database():
    html = views.bookings(T, [], [], first=date(2026, 12, 22), today=date(2026, 12, 22), csrf="x", weekdays=WEEKDAYS,
                          has_db=False, can_edit=False, reason_max=200)
    assert "ov_no_db" in html and "bk__day" not in html


# ---------- routes ----------
def client(world, scenario, **kw):
    site = world["tmp"] / "site"
    site.mkdir(exist_ok=True)
    (site / "index.html").write_text("<h1>public</h1>", encoding="utf-8")
    auth = Auth()
    opts = dict(db=world["db"], engine=world["engine"], send=world["send"]) | kw
    app = AdminApp(world["store"], auth, site_dir=site, uploads_dir=world["tmp"] / "u", clock=lambda: NOW, **opts).app()

    async def go():
        async with TestClient(TestServer(app), cookie_jar=CookieJar(unsafe=True)) as c:
            await c.get(f"/admin/login?t={auth.new_link_token()}", allow_redirects=False)
            page = await (await c.get("/admin/bookings")).text()
            return await scenario(c, re.search(r'name="csrf" value="([^"]+)"', page).group(1), page)
    return asyncio.run(go())


def test_route_lists_and_moves_between_days(world):
    async def s(c, csrf, page):
        later = await (await c.get("/admin/bookings?from=2026-12-29")).text()
        return page, later
    page, later = client(world, s)
    assert "Soon Demo" in page and "Later Demo" not in page and "Bookings" in page
    assert "Later Demo" in later and "Soon Demo" not in later
    assert '<a href="/admin/bookings" aria-current=page>' in page              # in the menu, marked


def test_route_action_redirects_with_a_message_and_logs(world):
    async def s(c, csrf, page):
        r = await c.post("/admin/bookings/action", data={"csrf": csrf, "appt": str(world["ids"]["soon"]), "do": "cancel",
                                                         "reason": "Ill", "from": "2026-12-22"}, allow_redirects=False)
        follow = await (await c.get(r.headers["Location"])).text()
        return r, follow
    r, follow = client(world, s)
    assert r.status == 303 and r.headers["Location"] == f"/admin/bookings?from=2026-12-22&done=cancel#b{world['ids']['soon']}"
    assert "The patient has been told" in follow and "Recent changes" in follow and "Reason for the patient: Ill" in follow
    assert len(world["sent"]) == 1 and world["db"].get(world["ids"]["soon"])["status"] == "cancelled"


def test_route_rejects_a_bad_csrf_token(world):
    async def s(c, csrf, page):
        r = await c.post("/admin/bookings/action", data={"csrf": "wrong", "appt": str(world["ids"]["soon"]), "do": "cancel"},
                         allow_redirects=False)
        u = await c.post("/admin/bookings/undo", data={"change": "1"}, allow_redirects=False)
        return r.status, u.status
    assert client(world, s) == (403, 403)
    assert world["db"].get(world["ids"]["soon"])["status"] == "booked" and not world["sent"]


def test_route_errors_come_back_as_messages(world):
    async def s(c, csrf, page):
        gone = await c.post("/admin/bookings/action", data={"csrf": csrf, "appt": "999", "do": "confirm"}, allow_redirects=False)
        bad = await c.post("/admin/bookings/action", data={"csrf": csrf, "appt": "x", "do": "confirm"}, allow_redirects=False)
        undo = await c.post("/admin/bookings/undo", data={"csrf": csrf, "change": "77"}, allow_redirects=False)
        shown = await (await c.get(gone.headers["Location"])).text()
        return gone.headers["Location"], bad.status, undo.headers["Location"], shown
    gone, bad, undo, shown = client(world, s)
    assert gone.endswith("err=bk_gone#b999") and bad == 400 and undo.endswith("err=bk_undo_gone")
    assert "has changed in the meantime" in shown


def test_route_without_engine_is_read_only(world):
    async def s(c, csrf, page):
        r = await c.post("/admin/bookings/action", data={"csrf": csrf, "appt": str(world["ids"]["soon"]), "do": "confirm"},
                         allow_redirects=False)
        return page, r.headers["Location"]
    page, loc = client(world, s, engine=None, send=None)
    assert "Read only" in page and "/admin/bookings/action" not in page and loc.endswith("err=bk_read_only#b%d" % world["ids"]["soon"])
    assert world["db"].get(world["ids"]["soon"])["confirmed"] == 0


def test_route_without_database(world):
    async def s(c, csrf, page):
        return page
    assert "once the bot is running" in client(world, s, db=None, engine=None, send=None)


def test_booking_texts_exist_in_every_language():
    import json
    from bot.config import ROOT
    load = lambda lang: json.loads((ROOT / "locales" / f"{lang}.json").read_text(encoding="utf-8"))  # noqa: E731
    en = load("en")
    keys = {k for k in en["admin"] if k.startswith("bk_")} | {"nav_bookings"}
    assert len(keys) >= 40
    for lang in ("ru", "tk"):
        d = load(lang)
        assert keys <= {k for k, v in d["admin"].items() if v}, lang
        assert {"appt_cancel_reason", "appt_restored_by_doctor"} <= set(d["bot"]), lang
