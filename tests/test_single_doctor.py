"""One doctor per site: specialty presets, config overrides and the booking flow without a doctor step."""
import asyncio
import copy
import json
from datetime import date, datetime
from types import SimpleNamespace

import pytest

from bot.app import NAME, PHONE, WHEN, CONFIRM, ClinicBot
from bot.config import ROOT, ConfigError, list_specialties, load_clinic, resolve, validate
from bot.storage import Storage

RAW = json.loads((ROOT / "config" / "clinic.json").read_text(encoding="utf-8"))
SPECIALTIES = ["general", "implantologist", "orthodontist", "pediatric", "surgeon"]


# ---------- presets ----------
def test_all_dental_specialties_are_available():
    assert list_specialties("dental") == SPECIALTIES


@pytest.mark.parametrize("specialty", SPECIALTIES)
def test_each_preset_makes_a_valid_site_in_three_languages(specialty):
    c = resolve({**RAW, "specialty": specialty})
    validate(c)   # every service, symptom, FAQ and title has en/ru/tk, symptoms point to real services
    assert c["services"] and c["symptoms"] and len(c["faq"]) >= 3
    assert c["doctor"]["title"]["tk"] and c["theme"]
    ids = [s["id"] for s in c["services"]]
    assert len(ids) == len(set(ids))
    assert any(sym["urgent"] for sym in c["symptoms"])         # every specialty has an urgent path


def test_doctor_settings_override_the_preset():
    own = [{"id": "consult", "duration": 45, "price": 120, "name": {"en": "Consult", "ru": "Консультация", "tk": "Maslahat"},
            "description": {"en": "x", "ru": "x", "tk": "x"}}]
    c = resolve({**RAW, "services": own, "symptoms": [], "doctor": {**RAW["doctor"], "title": {"en": "Kids orthodontist", "ru": "Детский ортодонт", "tk": "Çaga ortodonty"}}})
    validate(c)
    assert [s["price"] for s in c["services"]] == [120]
    assert c["doctor"]["title"]["en"] == "Kids orthodontist"
    assert c["symptoms"] == []


def test_unknown_specialty_lists_the_options():
    with pytest.raises(ConfigError, match="orthodontist"):
        resolve({**RAW, "specialty": "astronaut"})
    with pytest.raises(ConfigError, match="simple ids"):
        resolve({**RAW, "specialty": "../secrets"})


def test_demo_is_one_orthodontist():
    c = load_clinic()
    assert c["specialty"] == "orthodontist" and "doctors" not in c
    assert c["name"] == "Dr. Leyla Karayeva"


# ---------- booking flow (fake Telegram objects) ----------
class Chat:
    id = 5

    def __init__(self):
        self.sent = []

    async def send_message(self, text, parse_mode=None, reply_markup=None):
        self.sent.append((text, reply_markup))


class Message:
    def __init__(self, chat, text=None, contact=None):
        self.chat, self.text, self.contact = chat, text, contact

    async def reply_text(self, text, reply_markup=None, parse_mode=None):
        await self.chat.send_message(text, reply_markup=reply_markup)
        return self

    async def delete(self):
        pass


class Query:
    def __init__(self, data):
        self.data = data

    async def answer(self):
        pass

    async def edit_message_text(self, text, parse_mode=None, reply_markup=None):
        raise RuntimeError("send a new message instead, so the test can read it")


def upd(chat, text=None, data=None):
    return SimpleNamespace(effective_user=SimpleNamespace(id=5, language_code="en", full_name="Ann"), effective_chat=chat,
                           effective_message=None, message=Message(chat, text) if text is not None else None,
                           callback_query=Query(data) if data else None)


class Bot(ClinicBot):
    def now(self):
        return datetime(2030, 1, 7, 9, 0)   # Monday 09:00


def buttons(markup):
    return [b.callback_data for row in markup.inline_keyboard for b in row]


def run(coro):
    return asyncio.run(coro)


def test_booking_without_a_doctor_step():
    db = Storage(":memory:")
    db.set_lang(5, "en")
    bot, chat, ctx = Bot(load_clinic(), db, owner_chat_id=None), Chat(), SimpleNamespace(user_data={})

    run(bot.book_start(upd(chat, text="/start"), ctx))
    assert "svc:consult" in buttons(chat.sent[-1][1]) and not any(b.startswith("doc:") for b in buttons(chat.sent[-1][1]))

    assert run(bot.pick_service(upd(chat, data="svc:consult"), ctx)) == WHEN
    text, markup = chat.sent[-1]
    assert "When would you like to come?" in text
    assert buttons(markup)[:2] == ["early:2030-01-07T10:00", "other"]   # 60 min notice -> 10:00 today

    assert run(bot.pick_earliest(upd(chat, data="early:2030-01-07T10:00"), ctx)) == NAME
    assert run(bot.got_name(upd(chat, text="Ann Smith"), ctx)) == PHONE
    assert run(bot.got_phone(upd(chat, text="+993 61 234567"), ctx)) == CONFIRM
    summary = chat.sent[-1][0]
    assert "Dr. Leyla Karayeva" in summary and "10:00" in summary

    run(bot.confirm(upd(chat, data="confirm"), ctx))
    assert "booked" in chat.sent[-1][0]
    rows = db.day_schedule(date(2030, 1, 7))
    assert [(r["start"], r["service_id"], r["name"]) for r in rows] == [("2030-01-07T10:00", "consult", "Ann Smith")]


def test_other_day_skips_closed_days():
    db = Storage(":memory:")
    db.set_lang(5, "en")
    db.add_block(date(2030, 1, 8), datetime(2030, 1, 1))
    bot, chat, ctx = Bot(load_clinic(), db, owner_chat_id=None), Chat(), SimpleNamespace(user_data={})
    run(bot.pick_service(upd(chat, data="svc:consult"), ctx))
    run(bot.pick_other_day(upd(chat, data="other"), ctx))
    days = [b for b in buttons(chat.sent[-1][1]) if b.startswith("day:")]
    assert "day:2030-01-07" in days and "day:2030-01-08" not in days


def test_welcome_names_the_doctor_in_each_language():
    db = Storage(":memory:")
    bot = Bot(load_clinic(), db, owner_chat_id=None)
    assert "Dr. Leyla Karayeva</b>, Orthodontist" in bot.welcome_text("en")
    assert "Dr. Leýla Karaýewa</b>, Ortodont" in bot.welcome_text("tk")
    assert "Д-р Лейла Караева</b>, Ортодонт" in bot.welcome_text("ru")


def test_database_from_the_multi_doctor_version_still_works(tmp_path):
    import sqlite3
    path = tmp_path / "old.db"
    Storage(path)   # create the schema
    con = sqlite3.connect(path)
    con.execute("INSERT INTO appointments (user_id, chat_id, lang, service_id, doctor_id, start, end, name, phone, created_at) "
                "VALUES (1, 1, 'en', 'consult', 'leyla', '2030-01-07T10:00', '2030-01-07T10:30', 'Old', '+1', '2030-01-01T08:00')")
    con.execute("INSERT INTO blocks (day, doctor_id, created_at) VALUES ('2030-01-09', 'murat', '2030-01-01T08:00')")
    con.commit(); con.close()
    db = Storage(path)
    assert db.busy(date(2030, 1, 7)) == [(datetime(2030, 1, 7, 10, 0), datetime(2030, 1, 7, 10, 30))]
    assert db.is_blocked(date(2030, 1, 9))          # an old per-doctor block now closes the day
    assert db.book(user_id=2, chat_id=2, lang="en", service_id="consult", start=datetime(2030, 1, 7, 10, 0),
                   end=datetime(2030, 1, 7, 10, 30), name="New", phone="+2", now=datetime(2030, 1, 1)) is None
