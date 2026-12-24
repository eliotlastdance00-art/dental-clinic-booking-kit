"""Closing a day that has bookings (#87): the doctor sees who is booked, patients are told, the others are on a call list."""
import asyncio
import re
from datetime import date, datetime, timedelta

import pytest
from aiohttp import CookieJar
from aiohttp.test_utils import TestClient, TestServer

from bot import closing
from bot.admin.auth import Auth
from bot.admin.store import SettingsStore
from bot.channels import Undeliverable
from bot.config import load_clinic
from bot.core import Engine, Incoming
from bot.core.engine import MESSAGE_LIMIT, MOVES_MAX
from bot.storage import FMT, PANEL, Storage
from bot.web.bookings import Desk
from bot.web.server import AdminApp
from helpers import dispatcher_for

NOW = datetime(2030, 1, 7, 9, 0)                 # Monday
DAY = date(2030, 1, 9)
AT = datetime(2030, 1, 9, 10, 0)
NEW = datetime(2030, 1, 10, 15, 0)
ME, OTHER, SITE = "telegram:5", "telegram:6", "webchat:w1"


def book(db, start=AT, user=ME, name="Ann", lang="en", **kw):
    channel, _, chat = user.partition(":")
    return db.book(**{**dict(user_key=user, channel=channel, chat_key=chat, lang=lang, service_id="consult", start=start,
                             end=start + timedelta(minutes=30), name=name, phone="+99361234567", now=NOW - timedelta(days=3)), **kw})


def by_phone(db, start, name="Phone Patient"):
    return book(db, start, PANEL, name, channel=PANEL, chat_key="", confirmed=True)


class World:
    def __init__(self, db=None, clinic=None):
        self.db = db or Storage(":memory:")
        self.e = Engine(clinic or load_clinic(), self.db, owners=[("telegram", "900")])
        self.at(NOW)
        for user in (ME, OTHER, SITE):
            self.db.set_lang(user, "en")

    def at(self, now):
        self.e.now = lambda: now

    def tap(self, action=None, user=ME, text=None):
        channel, _, chat = user.partition(":")
        return self.e.handle(Incoming(channel=channel, user=chat, chat=chat, action=action, text=text))

    def doctor(self, action=None, text=None):
        return self.tap(action, "telegram:900", text)

    def close(self, what="tell", day=DAY):
        return self.doctor(f"blk:{day}:{what}")

    def states(self):
        return {c.row["name"]: c.state for c in closing.cases(self.e.c, self.db, self.e.now())}


def actions(turn):
    return [b.action for r in turn.replies for row in r.buttons for b in row]


def said(turn):
    return "\n".join(r.text for r in turn.replies)


@pytest.fixture
def w():
    return World()


# ---------- the doctor closes a day in the bot ----------
def test_before_closing_the_doctor_sees_who_is_booked(w):
    book(w.db)
    turn = w.doctor(text="/block 2030-01-09")
    assert "10:00" in said(turn) and "Ann" in said(turn) and "+99361234567" in said(turn)
    assert actions(turn) == ["blk:2030-01-09:tell", "blk:2030-01-09:only", "blk:2030-01-09:no"]
    assert not w.db.is_blocked(DAY) and turn.pushes == []


def test_a_day_without_bookings_ahead_closes_at_once(w):
    book(w.db, NOW - timedelta(minutes=30))                       # has begun already
    turn = w.doctor(text="/block 2030-01-07")
    assert w.db.is_blocked(NOW.date()) and actions(turn) == []


def test_one_button_closes_the_day_and_tells_everyone_in_their_language(w):
    mine, other = book(w.db), book(w.db, AT + timedelta(hours=1), OTHER, "Bob", "ru")
    turn = w.close()
    assert w.db.is_blocked(DAY)
    a, b = turn.pushes
    assert (a.chat, a.appt, a.until) == ("5", mine, AT) and (b.chat, b.appt) == ("6", other)
    assert "not working" in a.reply.text and "10:00" in a.reply.text and "не работает" in b.reply.text
    assert [x.action for row in a.reply.buttons for x in row] == [f"mv:{mine}", f"cxl:{mine}"]
    assert w.states() == {"Ann": "told", "Bob": "told"} and w.db.get(mine)["status"] == "booked"


def test_pressing_twice_tells_nobody_twice(w):
    book(w.db)
    w.close()
    assert w.close().pushes == []


def test_a_booking_made_while_the_doctor_was_reading_is_told_too(w):
    book(w.db)
    w.doctor(text="/block 2030-01-09")
    book(w.db, AT + timedelta(hours=2), OTHER, "Bob")
    assert {o.chat for o in w.close().pushes} == {"5", "6"}


def test_closing_without_telling_can_be_made_up_for_later(w):
    book(w.db)
    turn = w.close("only")
    assert w.db.is_blocked(DAY) and turn.pushes == [] and w.states() == {"Ann": "not_told"}
    again = w.doctor(text="/block 2030-01-09")
    assert "already closed" in said(again) and actions(again) == ["blk:2030-01-09:tell"]
    assert len(w.close().pushes) == 1


def test_the_doctor_can_leave_the_day_open(w):
    book(w.db)
    turn = w.close("no")
    assert not w.db.is_blocked(DAY) and turn.pushes == [] and "open" in said(turn)


def test_only_the_doctor_closes_days(w):
    book(w.db)
    turn = w.tap("blk:2030-01-09:tell")
    assert not w.db.is_blocked(DAY) and turn.pushes == []


@pytest.mark.parametrize("arg", ["2030-01-09", "2030-01-09:", "x:tell", "2030-01-09:drop"])
def test_a_broken_button_closes_nothing(w, arg):
    book(w.db)
    assert w.doctor(f"blk:{arg}").pushes == [] and not w.db.is_blocked(DAY)


def test_a_full_day_fits_into_telegrams_messages(w):
    for i in range(40):
        book(w.db, datetime(2030, 1, 9, 9) + timedelta(minutes=10 * i), f"telegram:{100 + i}", f"Patient {i} " + "x" * 48,
             end=datetime(2030, 1, 9, 9) + timedelta(minutes=10 * i + 10))
    turn = w.doctor(text="/block 2030-01-09")
    assert len(turn.replies) > 1 and all(len(r.text) <= MESSAGE_LIMIT for r in turn.replies)
    assert all(f"Patient {i} " in said(turn) for i in range(40))
    assert [bool(r.buttons) for r in turn.replies] == [False] * (len(turn.replies) - 1) + [True]


# ---------- who has to be called ----------
def test_a_patient_without_a_chat_is_listed_for_a_call(w):
    by_phone(w.db, AT)
    ask = w.doctor(text="/block 2030-01-09")
    assert actions(ask) == ["blk:2030-01-09:only", "blk:2030-01-09:no"] and "call" in said(ask)       # nobody to tell
    turn = w.close("only")
    assert "Phone Patient" in said(turn) and "call" in said(turn) and w.states() == {"Phone Patient": "no_chat"}


def test_a_website_patient_is_told_and_listed_for_a_call(w):
    book(w.db, user=SITE)
    assert [o.channel for o in w.close().pushes] == ["webchat"]
    assert w.states() == {"Ann": "site_only"}                      # sees it only when they open the website again


def test_a_message_that_does_not_arrive_puts_the_patient_on_the_call_list(w):
    book(w.db)

    class Blocked:
        name = "telegram"

        async def send(self, out):
            raise Undeliverable("blocked")
    d = dispatcher_for(w.e)
    d.add(Blocked())
    asyncio.run(d.send_all(w.close().pushes))
    assert w.states() == {"Ann": "not_delivered"}


# ---------- the patient answers ----------
def test_the_patient_chooses_another_time(w):
    appt = book(w.db)
    w.close()
    first = w.tap(f"mv:{appt}")
    assert "not working" in said(first) and "stays yours" not in said(first)
    w.tap("other")
    w.tap("day:2030-01-10")
    ask = w.tap("time:15:00")
    assert actions(ask) == [f"mvok:{appt}:2030-01-10T15:00", "other"]           # there is no old time to keep
    done = w.tap(f"mvok:{appt}:2030-01-10T15:00")
    assert w.db.get(appt)["start"] == "2030-01-10T15:00" and w.states() == {}
    assert any(o.chat == "900" and "Ann" in o.reply.text for o in done.pushes)


def test_the_patient_cancels(w):
    appt = book(w.db)
    w.close()
    w.tap(f"cxl:{appt}")
    assert w.db.get(appt)["status"] == "cancelled" and w.states() == {}


def test_the_limit_of_moves_does_not_stop_a_patient_the_doctor_sent_away(w):
    appt = book(w.db)
    for i in range(MOVES_MAX):
        w.db.log_change(appt, "move", {"start": "x", "moved_to": "y"}, NOW)
    w.close()
    assert "other" in actions(w.tap(f"mv:{appt}"))


def test_nothing_says_that_the_old_time_stays(w):
    appt = book(w.db)
    w.close()
    mine = w.tap("my")
    assert "not working" in said(mine) and f"mv:{appt}" in actions(mine)
    w.tap(f"mv:{appt}")
    gave_up = w.tap("abort")
    assert "not working" in said(gave_up) and f"mv:{appt}" in actions(gave_up)


def test_no_free_time_asks_to_call(w):
    appt = book(w.db)
    w.close()
    w.e.free_for = lambda st, day: []
    turn = w.tap(f"mv:{appt}")
    assert w.e.c["phone"] in said(turn) and "stays as it is" not in said(turn)


def test_an_old_will_come_button_does_not_confirm_a_visit_on_a_closed_day(w):
    appt = book(w.db)
    w.close()
    turn = w.tap(f"att:{appt}")
    assert "not working" in said(turn) and f"mv:{appt}" in actions(turn) and not w.db.get(appt)["confirmed"]


# ---------- reminders ----------
def test_the_reminder_repeats_that_the_doctor_is_not_working(w):
    appt = book(w.db, confirmed=True)
    w.close()
    w.at(AT - timedelta(hours=24))
    out = [o for o in w.e.tick() if o.chat == "5"]
    assert len(out) == 1 and "not working" in out[0].reply.text and out[0].reply.buttons[0][0].action == f"mv:{appt}"


def test_a_reminder_does_not_repeat_what_was_just_said(w):
    book(w.db)
    w.at(AT - timedelta(hours=25))
    w.close()
    w.at(AT - timedelta(hours=24))
    assert [o for o in w.e.tick() if o.chat == "5"] == []
    w.at(AT - timedelta(hours=2))
    assert len([o for o in w.e.tick() if o.chat == "5"]) == 1


def test_a_waiting_reminder_is_not_sent_after_the_day_was_closed(w):
    book(w.db)
    d = dispatcher_for(w.e)
    w.at(AT - timedelta(hours=24))
    d.collect(w.e.tick)
    assert len(d.queue.due_chats()) == 1
    w.close()
    assert d.queue.due_chats() == []


def test_when_nobody_was_told_reminders_go_out_as_before(w):
    appt = book(w.db)
    w.close("only")
    w.at(AT - timedelta(hours=24))
    out = [o for o in w.e.tick() if o.chat == "5"]
    assert f"att:{appt}" in [b.action for row in out[0].reply.buttons for b in row]


def test_an_unanswered_booking_ends_with_its_time(w):
    appt = book(w.db)
    w.close()
    w.at(AT - timedelta(minutes=1))
    w.e.tick()
    assert w.db.get(appt)["status"] == "booked"
    w.at(AT)
    w.e.tick()
    assert w.db.get(appt)["status"] == "cancelled"
    w.at(AT + timedelta(hours=3))
    assert [o for o in w.e.tick() if o.chat == "5"] == []           # no "how was your visit?"


def test_bookings_nobody_was_told_about_stay(w):
    appt = book(w.db)
    w.close("only")
    w.at(AT + timedelta(minutes=5))
    w.e.tick()
    assert w.db.get(appt)["status"] == "booked"


# ---------- the doctor changes their mind ----------
def test_a_patient_who_comes_anyway_is_confirmed_by_the_doctor(w):
    appt = book(w.db)
    w.close()
    asyncio.run(Desk(w.db, w.e).act(appt, "confirm", NOW))
    assert w.states() == {}
    w.at(AT - timedelta(hours=24))
    assert "not working" not in "".join(o.reply.text for o in w.e.tick())
    w.at(AT)
    w.e.tick()
    assert w.db.get(appt)["status"] == "booked"


def test_opening_the_day_again_lists_who_was_told(w):
    appt = book(w.db)
    w.close()
    turn = w.doctor(text="/unblock 2030-01-09")
    assert "Ann" in said(turn) and "call" in said(turn) and w.states() == {"Ann": "reopened"}
    w.at(AT - timedelta(hours=24))
    out = [o for o in w.e.tick() if o.chat == "5"]
    assert f"att:{appt}" in [b.action for row in out[0].reply.buttons for b in row]
    w.tap(f"att:{appt}")
    assert w.states() == {}                                        # answered: they come


def test_the_new_day_can_be_closed_too(w):
    appt = book(w.db)
    w.close()
    w.tap(f"mv:{appt}")
    w.tap(f"mvok:{appt}:2030-01-10T15:00")
    assert [o.appt for o in w.close(day=NEW.date()).pushes] == [appt]


def test_telling_is_not_one_of_the_changes_to_undo(w):
    book(w.db)
    w.close()
    assert w.db.recent_changes() == []


# ---------- the admin panel ----------
WEEK = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")


@pytest.fixture
def panel(tmp_path):
    site = tmp_path / "site"
    site.mkdir()
    (site / "index.html").write_text("x", encoding="utf-8")
    db, sent, auth = Storage(":memory:"), [], Auth()
    store = SettingsStore(path=tmp_path / "doctor.json")
    world = World(db, store.resolved())
    store.on_saved = world.e.reload

    async def send(outs):
        sent.extend(outs)
        return len(outs)

    def app(engine=world.e):
        return AdminApp(store, auth, site_dir=site, uploads_dir=tmp_path / "u", db=db, clock=lambda: NOW, engine=engine, send=send).app()

    def visit(steps, engine=world.e):
        async def go():
            async with TestClient(TestServer(app(engine)), cookie_jar=CookieJar(unsafe=True)) as c:
                await c.get(f"/admin/login?t={auth.new_link_token()}", allow_redirects=False)
                csrf = re.search(r'name="csrf" value="([^"]+)"', await (await c.get("/admin/hours")).text()).group(1)
                return await steps(c, csrf)
        return asyncio.run(go())

    def save(engine=world.e, **changes):
        """Press Save on the Hours page: (status, where it leads, page)."""
        async def steps(c, csrf):
            r = await c.post("/admin/hours", data={**hours(), **changes, "csrf": csrf}, allow_redirects=False)
            return r.status, r.headers.get("Location", ""), await r.text()
        return visit(steps, engine)
    return dict(w=world, db=db, sent=sent, store=store, visit=visit, save=save)


def hours():
    return ({f"{d}_open": "09:00" for d in WEEK} | {f"{d}_close": "18:00" for d in WEEK}
            | {"sun_closed": "on", "break_same": "on", "break_start": "13:00", "break_end": "14:00"})


def test_the_hours_page_shows_who_is_booked_before_it_saves(panel):
    book(panel["db"], name="Ann <b>")
    by_phone(panel["db"], AT + timedelta(hours=1))
    before = panel["store"].load_raw()
    status, _, page = panel["save"](off_from="2030-01-09", off_to="2030-01-10", off_note="Congress")
    assert status == 200 and "Ann &lt;b&gt;" in page and "Phone Patient" in page and "Call: no chat" in page
    assert "Not told" not in page                                   # of course not: the day is still open
    assert re.findall(r'name="closing" value="(\w+)"', page) == ["tell", "only", "back"]
    assert 'name="off_from" value="2030-01-09"' in page and 'name="off_note" value="Congress"' in page       # nothing is lost
    assert panel["store"].load_raw() == before and panel["sent"] == []


def test_closing_and_telling_from_the_hours_page(panel):
    appt = book(panel["db"])
    status, to, _ = panel["save"](off_from="2030-01-09", closing="tell")
    assert status == 303 and to == "/admin/bookings?from=2030-01-09&done=told"
    assert panel["store"].load_raw()["days_off"] == [{"from": "2030-01-09"}]
    assert [o.appt for o in panel["sent"]] == [appt] and panel["w"].states() == {"Ann": "told"}


def test_closing_from_the_hours_page_without_telling(panel):
    book(panel["db"])
    status, to, _ = panel["save"](off_from="2030-01-09", closing="only")
    assert (status, to) == (303, "/admin/hours?saved=1") and panel["sent"] == [] and panel["w"].states() == {"Ann": "not_told"}


def test_going_back_keeps_what_was_typed(panel):
    book(panel["db"])
    before = panel["store"].load_raw()
    status, _, page = panel["save"](off_from="2030-01-09", off_note="Congress", closing="back")
    assert status == 200 and 'id="off-from-0" name="off_from" value="2030-01-09"' in page and 'value="Congress"' in page
    assert panel["store"].load_raw() == before


def test_a_weekday_closed_for_good_counts_too(panel):
    book(panel["db"])
    book(panel["db"], AT + timedelta(days=7), OTHER, "Bob")
    status, _, page = panel["save"](wed_closed="on")
    assert status == 200 and "Ann" in page and "Bob" in page


def test_only_newly_closed_days_ask(panel):
    book(panel["db"])
    panel["save"](off_from="2030-01-09", closing="only")
    assert panel["save"](off_from="2030-01-09", mon_open="10:00")[0] == 303         # closed before: the doctor has decided
    assert panel["save"](off_from="2030-01-09", thu_closed="on")[0] == 303          # nobody is booked on Thursdays


def test_telling_from_the_hours_page_leaves_other_closed_days_alone(panel):
    book(panel["db"])
    book(panel["db"], NEW, OTHER, "Bob")
    panel["save"](off_from="2030-01-09", closing="only")
    panel["save"](off_from="2030-01-09", off_to="2030-01-10", closing="tell")
    assert [o.chat for o in panel["sent"]] == ["6"] and panel["w"].states() == {"Ann": "not_told", "Bob": "told"}


def test_without_the_bot_days_can_be_closed_but_nobody_told(panel):
    book(panel["db"])
    page = panel["save"](engine=None, off_from="2030-01-09")[2]
    assert re.findall(r'name="closing" value="(\w+)"', page) == ["only", "back"] and "bot is not running" in page
    status, to, _ = panel["save"](engine=None, off_from="2030-01-09", closing="tell")
    assert status == 200 and panel["sent"] == [] and panel["store"].load_raw().get("days_off", []) == []      # asked again, not half done


def test_the_bookings_page_lists_closed_days_and_tells(panel):
    appt = book(panel["db"])
    by_phone(panel["db"], AT + timedelta(hours=1))
    panel["db"].add_block(DAY, NOW)                                 # closed in the bot

    async def steps(c, csrf):
        first = await (await c.get("/admin/bookings?from=2030-02-01")).text()                    # whatever days are shown
        refused = await c.post("/admin/bookings/tell", data={"day": "2030-01-09"}, allow_redirects=False)
        r = await c.post("/admin/bookings/tell", data={"day": "2030-01-09", "csrf": csrf}, allow_redirects=False)
        again = await c.post("/admin/bookings/tell", data={"day": "2030-01-09", "csrf": csrf}, allow_redirects=False)
        bad = await c.post("/admin/bookings/tell", data={"day": "soon", "csrf": csrf}, allow_redirects=False)
        return first, refused.status, r.headers["Location"], await (await c.get(r.headers["Location"])).text(), again.headers["Location"], bad.status
    first, refused, to, after, again, bad = panel["visit"](steps)
    assert again == "/admin/bookings?from=2030-01-09"               # nobody was told now, so the page does not say so
    assert "Bookings on closed days" in first and "Not told" in first and "Call: no chat" in first and 'action="/admin/bookings/tell"' in first
    assert f'href="/admin/bookings?from=2030-01-09#b{appt}"' in first
    assert (refused, bad) == (403, 400) and to == "/admin/bookings?from=2030-01-09&done=told"
    assert [o.appt for o in panel["sent"]] == [appt] and "no answer yet" in after and 'action="/admin/bookings/tell"' not in after


def test_without_closed_days_the_page_has_no_such_list(panel):
    book(panel["db"])

    async def steps(c, csrf):
        return await (await c.get("/admin/bookings")).text()
    assert "Bookings on closed days" not in panel["visit"](steps)


# ---------- the rule itself ----------
def test_bookings_on_holidays_are_found(w):
    book(w.db)
    c = {**w.e.c, "holidays_dated": [{"date": "2030-01-09", "id": "added-later"}]}
    assert [(x.row["name"], x.state) for x in closing.cases(c, w.db, NOW)] == [("Ann", "not_told")]


def test_past_and_cancelled_bookings_are_not_listed(w):
    book(w.db, NOW - timedelta(hours=1))
    w.db.cancel_by_owner(book(w.db, NOW + timedelta(hours=1), OTHER), NOW)
    w.db.add_block(NOW.date(), NOW)
    assert w.states() == {}


def test_the_time_format_is_the_databases(w):
    appt = book(w.db)
    w.close()
    assert w.db.told() == {appt: True} and w.db.get(appt)["start"] == AT.strftime(FMT)
