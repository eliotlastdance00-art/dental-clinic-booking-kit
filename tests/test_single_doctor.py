"""One doctor per site: specialty presets, config overrides and the booking flow without a doctor step."""
import json
from datetime import date, datetime

import pytest

from bot.config import ROOT, ConfigError, list_specialties, load_clinic, resolve, validate
from bot.core import Engine, Incoming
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


# ---------- booking flow through the engine (no messenger needed) ----------
class Clock(Engine):
    def now(self):
        return datetime(2030, 1, 7, 9, 0)   # Monday 09:00


def actions(reply):
    return [b.action for row in reply.buttons for b in row]


def say(engine, **kw):
    return engine.handle(Incoming(channel="telegram", user="5", chat="5", lang_hint="en", display_name="Ann", **kw))


def test_booking_without_a_doctor_step():
    db = Storage(":memory:")
    db.set_lang("telegram:5", "en")
    engine = Clock(load_clinic(), db, owners=[("telegram", "900")])

    turn = say(engine, text="/start")
    assert "Dr. Leyla Karayeva" in turn.replies[0].text
    turn = say(engine, action="book")
    assert "svc:consult" in actions(turn.replies[0]) and not any(a.startswith("doc:") for a in actions(turn.replies[0]))

    turn = say(engine, action="svc:consult")
    assert "When would you like to come?" in turn.replies[0].text
    assert actions(turn.replies[0])[:2] == ["early:2030-01-07T10:00", "other"]   # 60 min notice -> 10:00 today

    turn = say(engine, action="early:2030-01-07T10:00")
    assert "name" in turn.replies[0].text.lower()
    turn = say(engine, text="Ann Smith")
    assert turn.replies[0].ask_phone
    turn = say(engine, phone="+993 61 234567")        # shared with the "share contact" button
    assert turn.close_keyboard and "Dr. Leyla Karayeva" in turn.replies[0].text and "10:00" in turn.replies[0].text

    turn = say(engine, action="confirm")
    assert "booked" in turn.replies[0].text
    assert [(p.channel, p.chat) for p in turn.pushes] == [("telegram", "900")] and "Ann Smith" in turn.pushes[0].reply.text
    rows = db.day_schedule(date(2030, 1, 7))
    assert [(r["start"], r["service_id"], r["name"], r["user_key"]) for r in rows] == [
        ("2030-01-07T10:00", "consult", "Ann Smith", "telegram:5")]


def test_conversation_survives_a_restart():
    db = Storage(":memory:")
    db.set_lang("telegram:5", "en")
    say(Clock(load_clinic(), db), action="svc:consult")
    say(Clock(load_clinic(), db), action="early:2030-01-07T10:00")
    turn = say(Clock(load_clinic(), db), text="Ann Smith")      # a new engine (bot restarted) continues the booking
    assert turn.replies[0].ask_phone


def test_other_day_skips_closed_days():
    db = Storage(":memory:")
    db.set_lang("telegram:5", "en")
    db.add_block(date(2030, 1, 8), datetime(2030, 1, 1))
    engine = Clock(load_clinic(), db)
    say(engine, action="svc:consult")
    days = [a for a in actions(say(engine, action="other").replies[0]) if a.startswith("day:")]
    assert "day:2030-01-07" in days and "day:2030-01-08" not in days


def test_doctor_commands_only_for_the_doctor():
    db = Storage(":memory:")
    engine = Clock(load_clinic(), db, owners=[("telegram", "900")])
    patient = say(engine, text="/stats")
    assert patient.replies[0].text == "This command is only for the doctor."
    doctor = engine.handle(Incoming(channel="telegram", user="900", chat="900", text="/block 2030-01-09"))
    assert "Closed" in doctor.replies[0].text and db.is_blocked(date(2030, 1, 9))
    export = engine.handle(Incoming(channel="telegram", user="900", chat="900", text="/export"))
    assert export.replies[0].file[0].endswith(".csv")


def test_unknown_button_falls_back_to_the_menu():
    engine = Clock(load_clinic(), Storage(":memory:"))
    turn = say(engine, action="svc:does-not-exist")
    assert actions(turn.replies[0])[0].startswith("svc:")            # back to the service list
    turn = say(engine, action="time:10:00")                           # stale button from an old message
    assert actions(turn.replies[0])[0].startswith("svc:")


def test_welcome_names_the_doctor_in_each_language():
    engine = Clock(load_clinic(), Storage(":memory:"))
    assert "Dr. Leyla Karayeva</b>, Orthodontist" in engine.welcome_text("en")
    assert "Dr. Leýla Karaýewa</b>, Ortodont" in engine.welcome_text("tk")
    assert "Д-р Лейла Караева</b>, Ортодонт" in engine.welcome_text("ru")


def test_database_from_the_multi_doctor_version_still_works(tmp_path):
    import sqlite3
    path = tmp_path / "old.db"
    Storage(path)   # create the schema
    con = sqlite3.connect(path)
    con.execute("INSERT INTO appointments (user_id, chat_id, lang, service_id, doctor_id, start, end, name, phone, created_at) "
                "VALUES (1, 1, 'en', 'consult', 'leyla', '2030-01-07T10:00', '2030-01-07T10:30', 'Old', '+1', '2030-01-01T08:00')")
    con.execute("INSERT INTO blocks (day, doctor_id, created_at) VALUES ('2030-01-09', 'murat', '2030-01-01T08:00')")
    con.execute("PRAGMA user_version = 0")          # that version did not number its databases
    con.commit(); con.close()
    db = Storage(path)
    assert db.busy(date(2030, 1, 7)) == [(datetime(2030, 1, 7, 10, 0), datetime(2030, 1, 7, 10, 30))]
    assert db.is_blocked(date(2030, 1, 9))          # an old per-doctor block now closes the day
    assert [r["user_key"] for r in db.upcoming_for_user("telegram:1", datetime(2030, 1, 1))] == ["telegram:1"]   # migrated
    assert db.book(user_key="telegram:2", channel="telegram", chat_key="2", lang="en", service_id="consult", start=datetime(2030, 1, 7, 10, 0),
                   end=datetime(2030, 1, 7, 10, 30), name="New", phone="+2", now=datetime(2030, 1, 1)) is None
