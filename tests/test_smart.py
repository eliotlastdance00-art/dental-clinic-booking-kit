"""Tests for currency, holidays, smart booking, waiting list, feedback, recall, stats and background jobs."""
import asyncio
import copy
from datetime import date, datetime, timedelta

import pytest

from bot.app import ANY, ClinicBot
from bot.config import ConfigError, load_clinic, validate
from bot.money import convert, fmt, price_text
from bot.slots import bookable_days, earliest_slot, free_by_time, is_holiday
from bot.stats import compute, to_csv
from bot.storage import Storage

CLINIC = load_clinic()
CUR = CLINIC["currency"]
NO_BUSY = lambda doctor, day: []
NOT_BLOCKED = lambda doctor, day: False


def book(db, start, service="checkup", doctor="leyla", user=1, minutes=30, created=datetime(2030, 1, 1, 8, 0)):
    return db.book(user_id=user, chat_id=user, lang="en", service_id=service, doctor_id=doctor, start=start,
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
    busy = lambda d, day: [(datetime(2030, 1, 7, 10, 0), datetime(2030, 1, 7, 10, 30))] if d == "leyla" else []
    t, doc = earliest_slot(CLINIC, "cleaning", ["leyla"], busy, NOT_BLOCKED, now)
    assert (t, doc) == (datetime(2030, 1, 7, 10, 30), "leyla")


def test_any_doctor_spreads_load_and_skips_blocked():
    day = date(2030, 1, 7)
    now = datetime(2030, 1, 6, 12, 0)
    busy = lambda d, _: [(datetime(2030, 1, 7, 15, 0), datetime(2030, 1, 7, 16, 0))] if d == "leyla" else []
    free = free_by_time(CLINIC, day, "checkup", ["leyla", "murat"], busy, NOT_BLOCKED, now)
    assert free[datetime(2030, 1, 7, 9, 0)] == "murat"        # both free -> less busy doctor
    assert free[datetime(2030, 1, 7, 15, 0)] == "murat"       # leyla busy -> murat
    blocked = lambda d, _: d == "murat"
    free2 = free_by_time(CLINIC, day, "checkup", ["leyla", "murat"], busy, blocked, now)
    assert set(free2.values()) == {"leyla"} and datetime(2030, 1, 7, 15, 0) not in free2


# ---------- storage: blocks, waitlist, attendance, feedback, recall ----------
def test_blocks_per_doctor_and_whole_clinic():
    db = Storage(":memory:")
    day, now = date(2030, 1, 8), datetime(2030, 1, 1)
    assert db.add_block(day, "murat", now) and not db.add_block(day, "murat", now)
    assert db.is_blocked("murat", day) and not db.is_blocked("leyla", day)
    db.add_block(day, None, now)
    assert db.is_blocked("leyla", day)
    assert db.remove_block(day, None) and not db.is_blocked("leyla", day)


def test_waitlist_matching():
    db = Storage(":memory:")
    day, now = date(2030, 1, 8), datetime(2030, 1, 1)
    kw = dict(chat_id=1, lang="en", service_id="checkup", day=day, now=now)
    assert db.add_waitlist(user_id=1, doctor_id=None, **kw)
    assert not db.add_waitlist(user_id=1, doctor_id=None, **kw)   # no duplicates
    db.add_waitlist(user_id=2, doctor_id="murat", **kw)
    assert [w["user_id"] for w in db.waiting_for(day, "leyla")] == [1]
    assert [w["user_id"] for w in db.waiting_for(day, "murat")] == [1, 2]


def test_attendance_and_rating_once():
    db = Storage(":memory:")
    a = book(db, datetime(2030, 1, 7, 10, 0))
    assert db.confirm_attendance(a, 99, datetime(2030, 1, 6)) is None
    assert db.confirm_attendance(a, 1, datetime(2030, 1, 6)) is not None and db.get(a)["confirmed"] == 1
    assert db.set_rating(a, 1, 5) is not None and db.set_rating(a, 1, 1) is None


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
    db.cancel(c, 3, datetime(2030, 1, 8))
    db.set_rating(a, 1, 4)
    s = compute(db.all_appointments(), CLINIC, datetime(2030, 1, 8))
    assert s["booked"] == 2 and s["cancelled"] == 1 and s["completed"] == 2
    assert s["revenue"] == 160 + 70 and s["avg_rating"] == 4.0
    csv_bytes = to_csv(db.all_appointments())
    assert csv_bytes.startswith("﻿".encode()) and b"cleaning" in csv_bytes


# ---------- background jobs (fake Telegram) ----------
class FakeBot:
    def __init__(self):
        self.sent = []

    async def send_message(self, chat_id, text, parse_mode=None, reply_markup=None):
        self.sent.append((chat_id, text, reply_markup))


class FakeContext:
    def __init__(self):
        self.bot = FakeBot()


class FixedClock(ClinicBot):
    def __init__(self, *a, now, **kw):
        super().__init__(*a, **kw)
        self._now = now

    def now(self):
        return self._now


def test_tick_sends_confirm_reminder_feedback_and_recall():
    db = Storage(":memory:")
    a = book(db, datetime(2030, 1, 8, 10, 0), user=11)                 # tomorrow -> 24h reminder with buttons
    b = book(db, datetime(2030, 1, 7, 8, 0), user=12)                  # finished this morning -> feedback
    c = book(db, datetime(2029, 6, 1, 10, 0), user=13, created=datetime(2029, 5, 1))  # 7 months ago -> recall
    db.mark_feedback_sent(c)
    bot = FixedClock(CLINIC, db, owner_chat_id=None, now=datetime(2030, 1, 7, 10, 30))
    ctx = FakeContext()
    asyncio.run(bot.tick(ctx))
    by_chat = {chat: (text, markup) for chat, text, markup in ctx.bot.sent}
    text, markup = by_chat[11]
    assert "Will you come?" in text and markup.inline_keyboard[0][0].callback_data == f"att:{a}"
    assert "rate" in by_chat[12][0] and len(by_chat[12][1].inline_keyboard[0]) == 5
    assert "6 months" in by_chat[13][0] and by_chat[13][1].inline_keyboard[0][0].callback_data == "book_svc:checkup"
    ctx2 = FakeContext()
    asyncio.run(bot.tick(ctx2))
    assert ctx2.bot.sent == []                                          # nothing is sent twice


def test_cancellation_notifies_waitlist():
    db = Storage(":memory:")
    day = date(2030, 1, 8)
    appt = book(db, datetime(2030, 1, 8, 10, 0), user=1)
    db.add_waitlist(user_id=7, chat_id=7, lang="tk", service_id="checkup", doctor_id=None, day=day, now=datetime(2030, 1, 2))
    bot = FixedClock(CLINIC, db, owner_chat_id=None, now=datetime(2030, 1, 5, 9, 0))
    row = db.cancel(appt, 1, bot.now())
    ctx = FakeContext()
    asyncio.run(bot.offer_freed_slot(ctx, row))
    assert len(ctx.bot.sent) == 1 and ctx.bot.sent[0][0] == 7 and "boşady" in ctx.bot.sent[0][1]
    asyncio.run(bot.offer_freed_slot(ctx, row))
    assert len(ctx.bot.sent) == 1                                       # each waiting patient is told once


def test_owner_stats_text_renders_in_owner_language():
    db = Storage(":memory:")
    book(db, datetime(2030, 1, 6, 10, 0))
    bot = FixedClock(CLINIC, db, owner_chat_id=1, now=datetime(2030, 1, 7, 9, 0))
    s = bot.stats_text(30)
    assert "Bookings: 1" in s and "70 TMT" in s
