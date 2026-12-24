"""The doctor adds a booking for a patient who called (#85)."""
import json
import re
from datetime import date, timedelta

import pytest

from bot import usage
from bot.config import ROOT
from bot.core import Incoming
from bot.core.health import Health
from bot.storage import PANEL
from bot.web.bookings import ActionError, AddError, Desk
from test_bookings import NOW, TODAY, book, client, run, world  # noqa: F401  (world is a fixture)

DAY = TODAY + timedelta(days=1)          # Wednesday
FORM = {"service": "consult", "day": f"{DAY:%Y-%m-%d}", "time": "11:00", "name": "Phone Demo", "phone": "+993 61 11 22 33"}


def add(world, **changes):
    return world["desk"].add({**FORM, **changes}, NOW)


def times(world, service="consult", day=DAY.date()):
    return [f"{t:%H:%M}" for t in world["engine"].free_list(service, day)]


# ---------- the time is taken everywhere ----------
def test_a_time_the_doctor_added_is_no_longer_offered(world):
    assert "11:00" in times(world)
    row = world["db"].get(add(world))
    assert (row["name"], row["phone"], row["start"], row["channel"], row["chat_key"]) == ("Phone Demo", "+99361112233", f"{DAY:%Y-%m-%d}T11:00", PANEL, "")
    assert "11:00" not in times(world) and "11:00" not in [f"{t:%H:%M}" for t in world["desk"].free("consult", DAY.date(), NOW)]
    e = world["engine"]                                                 # the bot and the website chat ask this same engine
    for channel in ("telegram", "webchat"):
        tap = lambda **kw: e.handle(Incoming(channel=channel, user="5", chat="5", **kw))  # noqa: E731, B023
        tap(action="lang:en")
        tap(action="svc:consult")
        offered = [b.action for r in tap(action=f"day:{DAY:%Y-%m-%d}").replies for x in r.buttons for b in x]
        assert "time:11:00" not in offered and "time:12:00" in offered


def test_the_doctor_may_book_at_once(world):
    world["engine"].c["booking"]["min_notice_minutes"] = 24 * 60        # patients have to ask a day ahead
    today = [f"{t:%H:%M}" for t in world["desk"].free("consult", NOW.date(), NOW)]
    assert times(world, day=NOW.date()) == [] and min(today) == "12:00" and "15:00" not in today


@pytest.mark.parametrize("changes, errors", [
    ({"time": "10:00"}, {"time": "time_taken"}), ({"time": "11:07"}, {"time": "time_taken"}), ({"time": "x"}, {"time": "time_taken"}),
    ({"day": "2026-12-01"}, {"time": "time_taken"}), ({"time": ""}, {"time": "time_pick"}), ({"service": "nothing"}, {"service": "service_gone"}),
    ({"name": " x ", "phone": "12"}, {"name": "name_short", "phone": "phone"}),
])
def test_only_a_free_time_and_a_whole_form_are_accepted(world, changes, errors):
    with pytest.raises(AddError) as x:
        add(world, **changes)
    assert x.value.errors == errors and len(world["db"].all_appointments()) == 4       # only those that were there


def test_pressing_the_button_twice_adds_one_booking(world):
    assert add(world) == add(world) and len(world["db"].recent_changes()) == 1
    with pytest.raises(AddError):
        add(world, name="Someone Else")


def test_the_next_free_day(world):
    desk, sunday = world["desk"], date(2026, 12, 27)
    world["db"].add_block(sunday + timedelta(days=1), NOW)
    assert desk.next_free("consult", sunday, NOW) == sunday + timedelta(days=2)          # Monday is closed by the doctor
    c = world["engine"].c
    c["hours"] = {d: None for d in c["hours"]}
    assert desk.next_free("consult", sunday, NOW) is None


# ---------- no chat, no messages ----------
def test_a_patient_without_a_chat_gets_no_messages(world):
    e, db = world["engine"], world["db"]
    for old in world["ids"].values():
        db.set_fields(old, {"attended": 0})
        db.db.execute("UPDATE appointments SET status = 'cancelled' WHERE id = ?", (old,))
    appt = add(world, day=f"{TODAY + timedelta(days=3):%Y-%m-%d}")
    start = e.starts(db.get(appt))
    for at in (start - timedelta(hours=24), start - timedelta(hours=2), start + timedelta(hours=4), start + timedelta(days=400)):
        e.now = lambda at=at: at
        assert [o for o in e.tick() if o.channel == PANEL] == []
        assert db.overdue_reminders(at, [24, 2]) == 0
    assert not Health(e, jobs_expected=False).report()["overdue_reminders"]
    assert usage.report(db, NOW)["current"]["reminders"] == 0


def test_the_doctor_is_told_to_call_the_patient_after_cancelling(world):
    db, desk = world["db"], world["desk"]
    db.add_waitlist(user_key="w1", channel="telegram", chat_key="w1", lang="en", service_id="consult", day=DAY.date(), now=NOW)
    appt = add(world)
    assert run(desk.act(appt, "cancel", NOW)) == "cancel_call"
    assert [o.chat for o in world["sent"]] == ["w1"]                    # the freed time is still offered
    assert "11:00" in times(world)
    world["sent"].clear()
    run(desk.undo(db.recent_changes(1)[0]["id"], NOW))
    assert db.get(appt)["status"] == "booked" and world["sent"] == []
    assert run(desk.act(world["ids"]["soon"], "cancel", NOW)) == "cancel"


def test_cancelling_it_in_telegram_does_not_promise_a_message(world):
    e, appt = world["engine"], add(world)
    owner = lambda **kw: e.handle(Incoming(channel="telegram", user="900", chat="900", **kw))  # noqa: E731
    ask = owner(text=f"/drop {appt}").replies[0].text
    assert "will get a message" not in ask and "Call the patient" in ask and "+99361112233" in ask
    done = owner(action=f"ocxy:{appt}")
    assert "Call the patient" in done.replies[0].text and done.pushes == []
    assert "will get a message" in owner(text=f"/drop {world['ids']['tomorrow']}").replies[0].text


# ---------- undo and the list ----------
def test_adding_can_be_undone(world):
    db, desk = world["db"], world["desk"]
    appt = add(world)
    change = desk.changes(world["c"], "en")[0]
    assert change["action"] == "add" and change["can_undo"]
    run(desk.undo(change["id"], NOW))
    assert db.get(appt)["status"] == "cancelled" and "11:00" in times(world) and world["sent"] == []
    late = add(world)
    world["engine"].now = lambda: NOW + timedelta(days=2)
    with pytest.raises(ActionError, match="bk_undo_past"):              # the visit began: mark it as a no-show instead
        run(desk.undo(db.recent_changes(1)[0]["id"], NOW + timedelta(days=2)))
    assert db.get(late)["status"] == "booked"


def test_the_list_shows_who_added_it_and_that_nobody_reminds(world):
    appt = add(world)

    async def s(c, csrf, page):
        return await (await c.get("/admin/bookings")).text()
    page = client(world, s)
    row = re.search(rf'<li class="bk bk--confirmed" id="b{appt}">.*?</li>', page, re.S).group(0)
    assert "added by the doctor" in row and "no reminder" in row
    assert "Cancel and tell the patient" not in row and 'name="reason"' not in row and "call the patient" in row.lower()
    assert re.search(r"Added</b>: \w+ 23.12 11:00 · Phone Demo", page) and 'href="/admin/bookings/new"' in page


def test_the_button_opens_the_day_that_is_shown(world):
    async def s(c, csrf, page):
        return await (await c.get("/admin/bookings?from=2026-12-29")).text(), await (await c.get("/admin/bookings/new")).text()
    later, new = client(world, s)
    assert 'href="/admin/bookings/new?day=2026-12-29"' in later
    assert 'name="day" value="2026-12-22"' in new                        # the first day with a free time


def test_someone_who_called_and_came_is_not_asked_to_come_again(world):
    db = world["db"]
    old = db.get(world["ids"]["past"])
    later = NOW + timedelta(days=200)
    assert [r["id"] for r in db.due_recalls(later, {"consult": 6}) if r["id"] == old["id"]] == [old["id"]]
    add(world, phone=old["phone"])
    assert [r for r in db.due_recalls(later, {"consult": 6}) if r["id"] == old["id"]] == []


def test_a_booking_by_the_doctor_is_not_counted_as_made_by_a_patient(world):
    add(world)
    assert usage.report(world["db"], NOW)["current"]["bookings"] == 0


# ---------- the page ----------
def test_the_page_adds_a_booking(world):
    async def s(c, csrf, page):
        empty = await (await c.get(f"/admin/bookings/new?day={DAY:%Y-%m-%d}")).text()
        r = await c.post("/admin/bookings/new", data={**FORM, "csrf": csrf, "op": "add"}, allow_redirects=False)
        return empty, r, await (await c.get(r.headers["Location"])).text()
    empty, r, after = client(world, s)
    assert 'type="radio" id="t1100" name="time" value="11:00"' in empty and 'value="10:00"' not in empty       # 10:00 is booked
    assert re.search(r'<option value="consult" selected>', empty) and "no reminder" in empty
    new = world["db"].recent_changes(1)[0]["appt_id"]
    assert r.status == 303 and r.headers["Location"] == f"/admin/bookings?from={DAY:%Y-%m-%d}&done=add#b{new}"
    assert "Booking added" in after and "Phone Demo" in after


def test_another_day_or_service_keeps_what_was_typed(world):
    async def s(c, csrf, page):
        other = {**FORM, "csrf": csrf, "op": "times", "day": "2026-12-24", "name": "Half <typed>", "phone": "", "time": "11:00"}
        shown = await (await c.post("/admin/bookings/new", data=other)).text()
        jump = await (await c.post("/admin/bookings/new", data={**other, "op": "day:2026-12-29"})).text()
        return shown, jump
    shown, jump = client(world, s)
    assert 'value="2026-12-24"' in shown and 'value="Half &lt;typed&gt;"' in shown and 'aria-invalid="true"' not in shown
    assert re.search(r'value="11:00" checked', shown)
    assert 'id="day" name="day" value="2026-12-29"' in jump
    assert len(world["db"].all_appointments()) == 4


def test_mistakes_come_back_next_to_the_field(world):
    async def s(c, csrf, page):
        post = lambda **kw: c.post("/admin/bookings/new", data={**FORM, "csrf": csrf, "op": "add", **kw})  # noqa: E731
        phone = await post(phone="abc")
        taken = await post(time="10:00")
        return phone.status, await phone.text(), taken.status, await taken.text()
    s1, phone, s2, taken = client(world, s)
    assert (s1, s2) == (400, 400)
    assert re.search(r'name="phone" value="abc" aria-invalid="true"', phone) and 'value="Phone Demo"' in phone
    assert "is not free any more" in taken and 'value="10:00"' not in taken
    assert len(world["db"].all_appointments()) == 4


def test_a_day_without_free_time_offers_the_next_one(world):
    world["db"].add_block(DAY.date(), NOW)

    async def s(c, csrf, page):
        return await (await c.get(f"/admin/bookings/new?day={DAY:%Y-%m-%d}")).text()
    page = client(world, s)
    assert 'name="time"' not in page and "No free time" in page and 'name="op" value="day:2026-12-24"' in page


def test_without_the_bot_nothing_can_be_added(world):
    async def s(c, csrf, page):
        r = await c.post("/admin/bookings/new", data={**FORM, "csrf": csrf, "op": "add"}, allow_redirects=False)
        g = await c.get("/admin/bookings/new", allow_redirects=False)
        return page, r, g
    page, r, g = client(world, s, engine=None, send=None)
    assert "/admin/bookings/new" not in page
    assert r.headers["Location"].endswith("err=bk_read_only") and g.headers["Location"].endswith("err=bk_read_only")
    with pytest.raises(ActionError, match="bk_read_only"):
        run(Desk(world["db"], None).add(FORM, NOW))
    assert len(world["db"].all_appointments()) == 4


def test_a_foreign_form_is_refused(world):
    async def s(c, csrf, page):
        return (await c.post("/admin/bookings/new", data={**FORM, "csrf": "wrong", "op": "add"}, allow_redirects=False)).status
    assert client(world, s) == 403


def test_the_texts_exist_in_every_language():
    texts = [json.loads((ROOT / "locales" / f"{x}.json").read_text(encoding="utf-8")) for x in ("en", "ru", "tk")]
    for t in texts:
        assert {k for k in texts[0]["admin"] if k.startswith(("add_", "bk_"))} <= {k for k, v in t["admin"].items() if v}
        assert all(t["admin"][f"err_{k}"] for k in ("time_taken", "time_pick", "service_gone", "name_short", "phone"))
        assert t["bot"]["owner_cancel_ask_call"] and t["bot"]["owner_cancel_done_call"]
