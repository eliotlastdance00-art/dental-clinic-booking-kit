"""Tests for currency, holidays, smart booking, waiting list, feedback, recall, stats and background jobs."""
import copy
from datetime import date, datetime, timedelta

import pytest

from bot.core import Engine
from bot.config import ConfigError, load_clinic, validate
from bot.money import convert, fmt, price_text
from bot.slots import bookable_days, earliest_slot, free_times, is_holiday
from bot.stats import compute, to_csv
from bot.storage import Storage
from helpers import general_clinic

CLINIC = general_clinic()
CUR = CLINIC["currency"]
NO_BUSY = lambda day: []
NOT_BLOCKED = lambda day: False


def book(db, start, service="checkup", user=1, minutes=30, created=datetime(2030, 1, 1, 8, 0)):
    return db.book(user_key=f"telegram:{user}", channel="telegram", chat_key=str(user), lang="en", service_id=service, start=start,
                   end=start + timedelta(minutes=minutes), name="Ann", phone="+99361234567", now=created)


# ---------- currency ----------
def test_prices_in_manat_with_usd_and_eur():
    assert CUR["base"] == "TMT" and CUR["display"] == ["TMT", "USD", "EUR"]
    assert convert(175, "USD", CUR) == pytest.approx(50)
    assert fmt(1750, "TMT") == "1 750 TMT" and fmt(50, "USD") == "$50" and fmt(46, "EUR") == "€46"
    assert price_text(175, CUR) == "175 TMT (≈ $50 · €46)"
    assert price_text(175, CUR, approx=False) == "175 TMT"


@pytest.mark.parametrize("mutate, message", [
    (lambda c: c["currency"]["rates"].pop("EUR"), "currency.rates.EUR"),
    (lambda c: c.update(holidays=["13-40"]), "MM-DD"),
    (lambda c: c["symptoms"][0]["services"].append("nope"), "symptom"),
    (lambda c: c["services"][0].update(recall_months=0), "recall_months"),
])
def test_new_config_rules(mutate, message):
    c = copy.deepcopy(CLINIC)
    mutate(c)
    with pytest.raises(ConfigError, match=message):
        validate(c)


# ---------- holidays & smart slots ----------
def test_public_holidays_are_closed():
    new_year = date(2030, 1, 1)  # a Tuesday, normally open
    assert is_holiday(CLINIC, new_year)
    assert new_year not in bookable_days(CLINIC, date(2029, 12, 31))


def test_earliest_slot_respects_notice_and_busy():
    now = datetime(2030, 1, 7, 9, 0)  # Monday 09:00, notice 60 min
    busy = lambda day: [(datetime(2030, 1, 7, 10, 0), datetime(2030, 1, 7, 10, 30))]
    assert earliest_slot(CLINIC, "cleaning", busy, NOT_BLOCKED, now) == datetime(2030, 1, 7, 10, 30)


def test_closed_day_is_skipped():
    now = datetime(2030, 1, 7, 18, 0)                      # Monday evening
    blocked = lambda day: day == date(2030, 1, 8)          # doctor is away on Tuesday
    assert free_times(CLINIC, date(2030, 1, 8), "checkup", NO_BUSY, blocked, now) == []
    assert earliest_slot(CLINIC, "checkup", NO_BUSY, blocked, now) == datetime(2030, 1, 9, 9, 0)


# ---------- storage: blocks, waitlist, attendance, feedback, recall ----------
def test_closed_days():
    db = Storage(":memory:")
    day, now = date(2030, 1, 8), datetime(2030, 1, 1)
    assert db.add_block(day, now) and not db.add_block(day, now)
    assert db.is_blocked(day) and not db.is_blocked(date(2030, 1, 9))
    assert [r["day"] for r in db.blocks_from(date(2030, 1, 1))] == ["2030-01-08"]
    assert db.remove_block(day) and not db.is_blocked(day)


def test_waitlist_matching():
    db = Storage(":memory:")
    day, now = date(2030, 1, 8), datetime(2030, 1, 1)
    kw = dict(channel="telegram", lang="en", service_id="checkup", day=day, now=now)
    assert db.add_waitlist(user_key="telegram:1", chat_key="1", **kw)
    assert not db.add_waitlist(user_key="telegram:1", chat_key="1", **kw)   # no duplicates
    db.add_waitlist(user_key="webchat:2", chat_key="w2", **{**kw, "channel": "webchat"})
    assert [w["user_key"] for w in db.waiting_for(day)] == ["telegram:1", "webchat:2"]
    assert db.waiting_for(date(2030, 1, 9)) == []


def test_attendance_and_rating_once():
    db = Storage(":memory:")
    a = book(db, datetime(2030, 1, 7, 10, 0))
    assert db.confirm_attendance(a, "telegram:99", datetime(2030, 1, 6)) is None
    assert db.confirm_attendance(a, "telegram:1", datetime(2030, 1, 6)) is not None and db.get(a)["confirmed"] == 1
    assert db.set_rating(a, "telegram:1", 5) is not None and db.set_rating(a, "telegram:1", 1) is None


def test_feedback_window():
    db = Storage(":memory:")
    a = book(db, datetime(2030, 1, 7, 10, 0))     # ends 10:30
    assert db.due_feedback(datetime(2030, 1, 7, 12, 0), 2) == []
    assert [r["id"] for r in db.due_feedback(datetime(2030, 1, 7, 12, 30), 2)] == [a]
    assert db.due_feedback(datetime(2030, 1, 12, 12, 0), 2) == []   # too old to ask


def test_recall_after_six_months_unless_patient_came_back():
    db = Storage(":memory:")
    a = book(db, datetime(2030, 1, 7, 10, 0), user=1)
    b = book(db, datetime(2030, 1, 7, 11, 0), user=2)
    book(db, datetime(2030, 3, 1, 10, 0), user=2)    # patient 2 already came back
    months = {"checkup": 6}
    assert db.due_recalls(datetime(2030, 6, 1), months) == []
    due = db.due_recalls(datetime(2030, 7, 10), months)
    assert [r["id"] for r in due] == [a]
    assert db.get(b)["recall_sent"] == 1


# ---------- stats & export ----------
def test_stats_and_csv():
    db = Storage(":memory:")
    a = book(db, datetime(2030, 1, 7, 10, 0), service="cleaning", minutes=60)
    book(db, datetime(2030, 1, 7, 12, 0), service="checkup", user=2)
    c = book(db, datetime(2030, 1, 9, 10, 0), service="checkup", user=3)
    db.cancel(c, "telegram:3", datetime(2030, 1, 8))
    db.set_rating(a, "telegram:1", 4)
    s = compute(db.all_appointments(), CLINIC, datetime(2030, 1, 8))
    assert s["booked"] == 2 and s["cancelled"] == 1 and s["completed"] == 2
    assert s["revenue"] == 160 + 70 and s["avg_rating"] == 4.0
    csv_bytes = to_csv(db.all_appointments())
    assert csv_bytes.startswith("﻿".encode()) and b"cleaning" in csv_bytes


# ---------- background jobs ----------
class FixedClock(Engine):
    def __init__(self, *a, now, **kw):
        super().__init__(*a, **kw)
        self._now = now

    def now(self):
        return self._now


def test_tick_sends_confirm_reminder_feedback_and_recall():
    db = Storage(":memory:")
    a = book(db, datetime(2030, 1, 8, 10, 0), user=11)                 # tomorrow -> 24h reminder with buttons
    book(db, datetime(2030, 1, 7, 8, 0), user=12)                      # finished this morning -> feedback
    c = book(db, datetime(2029, 6, 1, 10, 0), user=13, created=datetime(2029, 5, 1))  # 7 months ago -> recall
    db.mark_feedback_sent(c)
    engine = FixedClock(CLINIC, db, now=datetime(2030, 1, 7, 10, 30))
    by_chat = {o.chat: o.reply for o in engine.tick()}
    r11 = by_chat["11"]
    assert "Will you come?" in r11.text and r11.buttons[0][0].action == f"att:{a}"
    assert "rate" in by_chat["12"].text and len(by_chat["12"].buttons[0]) == 5
    assert "6 months" in by_chat["13"].text and by_chat["13"].buttons[0][0].action == "book_svc:checkup"
    assert engine.tick() == []                                          # nothing is sent twice


def test_reminder_goes_back_to_the_channel_of_the_booking():
    db = Storage(":memory:")
    db.book(user_key="webchat:abc", channel="webchat", chat_key="abc", lang="ru", service_id="checkup",
            start=datetime(2030, 1, 8, 10, 0), end=datetime(2030, 1, 8, 10, 30), name="A", phone="+1", now=datetime(2030, 1, 1))
    out = FixedClock(CLINIC, db, now=datetime(2030, 1, 7, 10, 30)).tick()
    assert [(o.channel, o.chat) for o in out] == [("webchat", "abc")] and "Вы придёте?" in out[0].reply.text


def test_cancellation_notifies_waitlist():
    db = Storage(":memory:")
    day = date(2030, 1, 8)
    appt = book(db, datetime(2030, 1, 8, 10, 0), user=1)
    db.add_waitlist(user_key="telegram:7", channel="telegram", chat_key="7", lang="tk", service_id="checkup", day=day, now=datetime(2030, 1, 2))
    engine = FixedClock(CLINIC, db, now=datetime(2030, 1, 5, 9, 0))
    row = db.cancel(appt, "telegram:1", engine.now())
    out = engine.offer_freed_slot(row)
    assert len(out) == 1 and out[0].chat == "7" and "boşady" in out[0].reply.text
    assert engine.offer_freed_slot(row) == []                          # each waiting patient is told once


def test_owner_stats_text_renders_in_owner_language():
    db = Storage(":memory:")
    book(db, datetime(2030, 1, 6, 10, 0))
    engine = FixedClock(CLINIC, db, owners=[("telegram", "1")], now=datetime(2030, 1, 7, 9, 0))
    s = engine.stats_text(30)
    assert "Bookings: 1" in s and "70 TMT" in s
