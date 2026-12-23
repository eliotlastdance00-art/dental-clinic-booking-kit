import copy
import json
import re
import string
from datetime import date, datetime, timedelta

import pytest

from bot.config import ROOT, ConfigError, load_clinic, validate
from bot.slots import bookable_days, candidate_starts, free_starts
from bot.storage import Storage
from helpers import dispatcher_for, general_clinic

CLINIC = general_clinic()
MONDAY = date(2030, 1, 7)   # a Monday
SUNDAY = date(2030, 1, 13)


# ---------------- config ----------------
def test_default_config_is_valid():
    validate(CLINIC)
    validate(load_clinic())   # the bundled demo (orthodontist)


@pytest.mark.parametrize("mutate, message", [
    (lambda c: c["hours"].update(mon=["18:00", "09:00"]), "opening time"),
    (lambda c: c["doctor"]["name"].pop(c["default_language"]), "doctor.name"),   # #52: only the main language is required
    (lambda c: c["doctor"].update(practising_since=1700), "practising_since"),
    (lambda c: c["services"][0]["name"].pop(c["default_language"]), "main language"),
    (lambda c: c.update(timezone="Mars/Base"), "timezone"),
    (lambda c: c["services"].append(copy.deepcopy(c["services"][0])), "duplicate service"),
    (lambda c: c["hours"].pop("sun"), "hours.sun"),
])
def test_bad_config_is_rejected(mutate, message):
    c = copy.deepcopy(CLINIC)
    mutate(c)
    with pytest.raises(ConfigError, match=message):
        validate(c)


# ---------------- locales ----------------
def _locale(lang):
    return json.loads((ROOT / "locales" / f"{lang}.json").read_text(encoding="utf-8"))


def _fields(s):
    return {f for _, f, _, _ in string.Formatter().parse(s) if f}


@pytest.mark.parametrize("lang", CLINIC["languages"])
def test_locales_have_same_keys_and_placeholders(lang):
    base, other = _locale("en"), _locale(lang)
    assert len(other["weekdays_short"]) == 7 and len(other["months_short"]) == 12
    for section in ("site", "bot", "admin", "setup"):
        assert set(base[section]) == set(other[section]), f"{lang}.{section} keys differ from en"
        for key, value in base[section].items():
            assert _fields(value) == _fields(other[section][key]), f"{lang}.{section}.{key} placeholders differ"


def test_site_uses_only_existing_keys():
    used = set()
    for f in (ROOT / "site" / "js").rglob("*.js"):
        used |= set(re.findall(r"""\bt\(["']([a-z0-9_]+)["']""", f.read_text(encoding="utf-8")))
    missing = used - set(_locale("en")["site"])
    assert used and not missing, f"site uses unknown keys: {missing}"


# ---------------- slots ----------------
def test_candidates_respect_hours_breaks_and_duration():
    starts = [s.strftime("%H:%M") for s in candidate_starts(CLINIC, MONDAY, 60)]
    assert starts[0] == "09:00" and starts[-1] == "17:00"
    assert "12:30" not in starts and "13:00" not in starts  # would overlap the 13:00-14:00 break
    assert "12:00" in starts and "14:00" in starts


def test_closed_day_has_no_slots():
    assert candidate_starts(CLINIC, SUNDAY, 30) == []
    assert SUNDAY not in bookable_days(CLINIC, MONDAY)


def test_free_starts_skip_busy_and_too_soon():
    now = datetime(2030, 1, 7, 9, 10)  # min notice 60 min -> earliest 10:10
    busy = [(datetime(2030, 1, 7, 11, 0), datetime(2030, 1, 7, 12, 0))]
    starts = [s.strftime("%H:%M") for s in free_starts(CLINIC, MONDAY, 30, busy, now)]
    assert starts[0] == "10:30"
    assert "11:00" not in starts and "11:30" not in starts and "12:00" in starts
    # a 60-minute service cannot start at 10:30 because it would run into the 11:00 booking
    long_starts = [s.strftime("%H:%M") for s in free_starts(CLINIC, MONDAY, 60, busy, now)]
    assert "10:30" not in long_starts


def test_bookable_days_window():
    days = bookable_days(CLINIC, MONDAY)
    assert days[0] == MONDAY
    assert max(days) <= MONDAY + timedelta(days=CLINIC["booking"]["days_ahead"])


# ---------------- storage ----------------
def _book(db, start, minutes=30, user=1, now=datetime(2030, 1, 1, 8, 0)):
    return db.book(user_key=f"telegram:{user}", channel="telegram", chat_key=str(user), lang="en", service_id="checkup",
                   start=start, end=start + timedelta(minutes=minutes), name="Test", phone="+99361234567", now=now)


def test_no_double_booking():
    db = Storage(":memory:")
    t = datetime(2030, 1, 7, 10, 0)
    assert _book(db, t) is not None
    assert _book(db, t, user=2) is None                          # exact clash
    assert _book(db, t + timedelta(minutes=15), user=2) is None  # partial overlap
    assert _book(db, t + timedelta(minutes=30), user=2) is not None  # back-to-back is fine


def test_cancel_only_own_future_appointment():
    db = Storage(":memory:")
    appt = _book(db, datetime(2030, 1, 7, 10, 0))
    now = datetime(2030, 1, 6, 12, 0)
    assert db.cancel(appt, "telegram:999", now) is None
    assert db.cancel(appt, "telegram:1", now) is not None
    assert db.busy(MONDAY) == []                        # slot is free again
    assert db.upcoming_for_user("telegram:1", now) == []


def test_reminders_due_once_and_skip_late_bookings():
    db = Storage(":memory:")
    start = datetime(2030, 1, 7, 10, 0)
    early = _book(db, start, now=datetime(2030, 1, 1, 8, 0))
    late = _book(db, start + timedelta(hours=1), now=datetime(2030, 1, 7, 9, 0))  # booked 2h before
    due = db.due_reminders(datetime(2030, 1, 6, 10, 0), [24, 2])
    assert [(r["id"], h) for r, h in due] == [(early, 24)]
    for r, h in due:
        db.mark_reminded(r["id"], h)
    assert db.due_reminders(datetime(2030, 1, 6, 10, 0), [24, 2]) == []
    due2 = db.due_reminders(datetime(2030, 1, 7, 9, 0), [24, 2])
    ids = sorted((r["id"], h) for r, h in due2)
    assert (early, 2) in ids and all(i != late for i, _ in ids)  # late booking: 24h and 2h already passed at booking time


def test_language_is_remembered():
    db = Storage(":memory:")
    assert db.get_lang("telegram:5") is None
    db.set_lang("telegram:5", "tk")
    db.set_lang("telegram:5", "ru")
    assert db.get_lang("telegram:5") == "ru" and db.get_lang("webchat:5") is None


# ---------------- bot wiring ----------------
def test_phone_cleaning():
    from bot.core import Engine
    assert Engine.clean_phone("+993 61 23-45-67") == "+99361234567"
    assert Engine.clean_phone("hello") is None
    assert Engine.clean_phone("12") is None
    assert Engine.clean_phone("+993 61 <b>") is None


def test_bot_registers_handlers_without_network():
    from telegram.ext import Application
    from bot.channels.telegram import TelegramChannel
    from bot.core import Engine
    app = Application.builder().token("123456:TEST").build()
    engine = Engine(CLINIC, Storage(":memory:"))
    TelegramChannel(engine, dispatcher_for(engine)).register(app, run_jobs=False)
    assert sum(len(h) for h in app.handlers.values()) == 2   # buttons + messages; the engine does the routing
