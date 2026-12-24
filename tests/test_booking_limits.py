"""Limits on open bookings (issue #42): per patient, per phone number, per website address and day; atomic; friendly
refusal; the doctor cancels false bookings quickly."""
import asyncio
import copy
import threading
from datetime import date, datetime, timedelta

import pytest

from bot.channels.webchat import WebChatChannel, hash_token
from bot.config import ConfigError, load_clinic, validate
from bot.core import Engine, Incoming
from bot.storage import BookingLimit, Storage, phone_key
from helpers import dispatcher_for

OWNER = ("telegram", "900")


class Clock(Engine):
    def now(self):
        return datetime(2030, 1, 7, 9, 0)   # Monday 09:00


def clinic(**booking):
    c = copy.deepcopy(load_clinic())
    c["booking"].update(booking)
    return c


def engine(db=None, **booking):
    return Clock(clinic(**booking), db or Storage(":memory:"), owners=[OWNER])


def tg(e, user, **kw):
    return e.handle(Incoming("telegram", user, user, lang_hint="en", **kw))


def book_tg(e, user, at, phone="+993 61 234567", name="Ann"):
    """A whole booking on Telegram. Returns the last turn."""
    tg(e, user, action="svc:consult")
    turn = tg(e, user, action=f"early:{at}")
    if "name" not in turn.replies[0].text.lower():
        return turn
    tg(e, user, text=name)
    tg(e, user, text=phone)
    return tg(e, user, action="confirm")


def times(n, start="2030-01-07T10:00"):
    t = datetime.strptime(start, "%Y-%m-%dT%H:%M")
    return [(t + timedelta(minutes=30 * i)).strftime("%Y-%m-%dT%H:%M") for i in range(n)]


def booked(e):
    return [r for r in e.db.all_appointments() if r["status"] == "booked"]


# ---------- per patient ----------
def test_one_patient_cannot_fill_the_calendar_on_telegram():
    e = engine()
    for at in times(3):
        assert "booked" in book_tg(e, "5", at).replies[0].text
    turn = book_tg(e, "5", times(4)[3])
    assert "most bookings" in turn.replies[0].text and e.c["phone"] in turn.replies[0].text
    assert len(booked(e)) == 3
    # the next attempt is refused before the patient chooses a time
    turn = tg(e, "5", action="book")
    assert "most bookings" in turn.replies[0].text and not any(b.action and b.action.startswith("svc:") for row in turn.replies[0].buttons for b in row)


def test_the_limit_is_a_setting_and_a_family_can_book_several_visits():
    e = engine(max_open_per_patient=5, max_open_per_phone=5)
    for i, at in enumerate(times(5)):
        assert "booked" in book_tg(e, "5", at, name=f"Child {i}").replies[0].text
    assert len(booked(e)) == 5
    with pytest.raises(ConfigError, match="max_open_per_patient"):
        validate(clinic(max_open_per_patient=0))
    with pytest.raises(ConfigError, match="max_per_address_day"):
        validate(clinic(max_per_address_day="10"))


def test_cancelling_frees_a_place_and_past_visits_do_not_count():
    db = Storage(":memory:")
    e = engine(db)
    # two visits in the past (made last week) do not count
    for day in (1, 2):
        start = datetime(2030, 1, day, 10, 0)
        db.book(user_key="telegram:5", channel="telegram", chat_key="5", lang="en", service_id="consult", start=start,
                end=start + timedelta(minutes=30), name="Ann", phone="+99361234567", now=datetime(2029, 12, 30, 8, 0))
    for at in times(3):
        assert "booked" in book_tg(e, "5", at).replies[0].text
    assert "most bookings" in book_tg(e, "5", "2030-01-08T10:00").replies[0].text
    first = db.upcoming_for_user("telegram:5", e.now())[0]
    tg(e, "5", action=f"cxl:{first['id']}")
    assert "booked" in book_tg(e, "5", "2030-01-08T10:00").replies[0].text


# ---------- per phone number ----------
@pytest.mark.parametrize("raw, key", [("+993 61 234567", "99361234567"), ("0099361234567", "99361234567"),
                                      ("(993) 61-23-45-67", "99361234567")])
def test_phone_numbers_have_one_form(raw, key):
    assert phone_key(raw) == key


def _web(e):
    d = dispatcher_for(e)
    return WebChatChannel(e, d, new_per_ip=1000)


def book_web(chat, token, at, phone, ip="10.0.0.1"):
    async def go():
        t = token
        res = None
        for body in [{"action": "svc:consult", "lang": "en"}, {"action": f"early:{at}"}, {"text": "Ann"}, {"text": phone}, {"action": "confirm"}]:
            res = await chat.handle(t, body, ip)
            t = res.token
        return res
    return asyncio.run(go())


def test_same_phone_with_a_new_website_token_is_still_limited():
    e = engine()
    chat = _web(e)
    for at in times(3):
        assert "booked" in book_web(chat, None, at, "+993 61 234567").replies[0]["html"]
    res = book_web(chat, None, "2030-01-08T10:00", "0099361234567")      # a new visitor, the same number written another way
    html = res.replies[0]["html"]
    assert "most bookings" in html
    assert "10:00" not in html and "Ann" not in html                      # nothing about the other bookings
    assert len(booked(e)) == 3


def test_same_phone_on_telegram_and_on_the_website_share_the_limit():
    e = engine()
    chat = _web(e)
    for at in times(2):
        book_tg(e, "5", at)
    assert "booked" in book_web(chat, None, times(3)[2], "99361234567").replies[0]["html"]
    assert "most bookings" in book_web(chat, None, "2030-01-08T10:00", "+99361234567").replies[0]["html"]


# ---------- per website address and day ----------
def test_bookings_per_address_and_day_on_the_website():
    e = engine(max_per_address_day=2)
    chat = _web(e)
    phones = ["+99361000001", "+99361000002", "+99361000003", "+99361000004"]
    ats = times(4)
    assert "booked" in book_web(chat, None, ats[0], phones[0]).replies[0]["html"]
    assert "booked" in book_web(chat, None, ats[1], phones[1]).replies[0]["html"]
    assert "most bookings" in book_web(chat, None, ats[2], phones[2]).replies[0]["html"]          # third from the same address
    assert "booked" in book_web(chat, None, ats[2], phones[2], ip="10.0.0.2").replies[0]["html"]  # another address is fine
    rows = booked(e)
    assert len(rows) == 3 and "10.0.0.1" not in str([tuple(r) for r in e.db.all_appointments()])  # the address is not stored


def test_telegram_has_no_address_limit():
    e = engine(max_per_address_day=1)
    for i, at in enumerate(times(3)):
        assert "booked" in book_tg(e, str(10 + i), at, phone=f"+9936100000{i}").replies[0].text


# ---------- atomic ----------
def test_two_quick_requests_cannot_both_pass_the_limit(tmp_path):
    path = tmp_path / "clinic.db"
    Storage(path)                                       # create the schema
    now = datetime(2030, 1, 7, 9, 0)
    results, barrier = [], threading.Barrier(2)

    def attempt(i):
        db = Storage(path)                              # its own connection, as two processes would have
        barrier.wait()
        start = datetime(2030, 1, 7, 10 + i, 0)
        try:
            results.append(db.book(user_key="telegram:5", channel="telegram", chat_key="5", lang="en", service_id="consult",
                                   start=start, end=start + timedelta(minutes=30), name="Ann", phone="+1", now=now,
                                   limits={"patient": 1, "phone": 1}))
        except BookingLimit:
            results.append("limit")

    threads = [threading.Thread(target=attempt, args=(i,)) for i in range(2)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert sorted(results, key=str).count("limit") == 1 and len(results) == 2
    assert len(Storage(path).upcoming_for_user("telegram:5", now)) == 1


# ---------- waiting list ----------
def test_waiting_list_bookings_follow_the_same_limit():
    db = Storage(":memory:")
    e = engine(db)
    for at in times(3):
        book_tg(e, "5", at)
    db.add_waitlist(user_key="telegram:5", channel="telegram", chat_key="5", lang="en", service_id="consult",
                    day=date(2030, 1, 8), now=e.now())
    wl = db.waiting_for(date(2030, 1, 8))[0]
    turn = tg(e, "5", action=f"wlb:{wl['id']}")
    stamp = next(b.action for row in turn.replies[0].buttons for b in row if b.action and b.action.startswith("time:"))
    tg(e, "5", action=stamp)
    tg(e, "5", text="Ann")
    tg(e, "5", text="+99361234567")
    assert "most bookings" in tg(e, "5", action="confirm").replies[0].text
    assert len(booked(e)) == 3


# ---------- the doctor cancels false bookings ----------
def test_the_doctor_cancels_a_false_booking_from_the_alert():
    e = engine()
    turn = book_tg(e, "5", "2030-01-07T10:00")
    alert = turn.pushes[0]
    assert (alert.channel, alert.chat) == OWNER
    cancel = alert.reply.buttons[0][0].action
    appt_id = int(cancel.split(":")[1])
    # a patient cannot use the doctor's buttons
    tg(e, "5", action=f"ocxy:{appt_id}")
    assert e.db.get(appt_id)["status"] == "booked"
    ask = e.handle(Incoming(*OWNER, OWNER[1], action=cancel))
    assert "Cancel this booking?" in ask.replies[0].text and "Ann" in ask.replies[0].text
    keep = e.handle(Incoming(*OWNER, OWNER[1], action=f"okeep:{appt_id}"))
    assert "New booking" in keep.replies[0].text and e.db.get(appt_id)["status"] == "booked"
    done = e.handle(Incoming(*OWNER, OWNER[1], action=f"ocxy:{appt_id}"))
    assert "Cancelled" in done.replies[0].text and e.db.get(appt_id)["status"] == "cancelled"
    to_patient = [p for p in done.pushes if (p.channel, p.chat) == ("telegram", "5")]
    assert len(to_patient) == 1 and "clinic cancelled your appointment" in to_patient[0].reply.text
    again = e.handle(Incoming(*OWNER, OWNER[1], action=f"ocxy:{appt_id}"))
    assert "already cancelled" in again.replies[0].text and not again.pushes


def test_drop_command_and_ids_in_today():
    e = engine()
    book_tg(e, "5", "2030-01-07T10:00")
    appt_id = booked(e)[0]["id"]
    today = e.handle(Incoming(*OWNER, OWNER[1], text="/today")).replies[0].text
    assert f"#{appt_id} 10:00" in today
    assert "Usage: /drop" in e.handle(Incoming(*OWNER, OWNER[1], text="/drop")).replies[0].text
    ask = e.handle(Incoming(*OWNER, OWNER[1], text=f"/drop #{appt_id}"))
    assert ask.replies[0].buttons[0][0].action == f"ocxy:{appt_id}"
    assert "only for the doctor" in tg(e, "5", text=f"/drop {appt_id}").replies[0].text


def test_old_databases_get_the_phone_form(tmp_path):
    path = tmp_path / "old.db"
    db = Storage(path)
    start = datetime(2030, 1, 8, 10, 0)
    db.book(user_key="telegram:5", channel="telegram", chat_key="5", lang="en", service_id="consult", start=start,
            end=start + timedelta(minutes=30), name="Ann", phone="+993 61 234567", now=datetime(2030, 1, 7, 8, 0))
    db.db.execute("UPDATE appointments SET phone_key = NULL")
    db.db.execute("PRAGMA user_version = 0")          # old versions did not number their databases
    assert Storage(path).all_appointments()[0]["phone_key"] == "99361234567"


def test_website_visitor_ids_stay_hashed():
    e = engine()
    chat = _web(e)
    res = book_web(chat, None, "2030-01-07T10:00", "+99361234567")
    row = booked(e)[0]
    assert row["chat_key"] == hash_token(res.token) and row["origin"] and len(row["origin"]) == 32
