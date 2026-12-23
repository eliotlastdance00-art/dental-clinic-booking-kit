"""Monthly usage counts (#72): right month, survives a restart, never blocks a booking, never holds patient data."""
import asyncio
import copy
import json
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import pytest

from bot import usage
from bot.channels.webchat import WebChatChannel
from bot.config import load_clinic, resolve
from bot.core import Engine, Incoming
from bot.core.health import Health
from bot.storage import Storage
from bot.web import views
from bot.web.overview import overview
from helpers import dispatcher_for

MON_10 = datetime(2030, 1, 7, 10, 0)


class Clock(Engine):
    at = MON_10

    def now(self):
        return self.at


def engine(db=None, at=MON_10):
    e = Clock(copy.deepcopy(load_clinic()), db or Storage(":memory:"), owners=[("telegram", "900")])
    e.at = at
    return e


def book(e, user="5"):
    """A whole booking as a patient makes it, by pressing buttons and typing name and phone."""
    def send(**kw):
        return e.handle(Incoming("telegram", user, user, lang_hint="en", **kw))

    def press(turn, prefix):
        found = [b.action for r in turn.replies for row in r.buttons or [] for b in row if b.action.startswith(prefix)]
        assert found, (prefix, [r.text for r in turn.replies])
        return send(action=found[0])
    turn = press(send(action=f"book_svc:{e.c['services'][0]['id']}"), "early:")
    send(text="Zohra Testova")
    turn = send(text="+99365123456")
    return press(turn, "confirm")


def current(e):
    return usage.report(e.db, e.now())["current"]


def test_a_booking_is_counted_once_and_stays_counted_when_cancelled():
    e = engine()
    book(e)
    assert current(e) == {"bookings": 1, "chats": 0, "reminders": 0, "recalls": 0}
    e.db.cancel_by_owner(1, e.now())
    assert current(e)["bookings"] == 1


def test_reminders_and_recalls_are_counted():
    e = engine()
    sid = "retention"
    svc = {**e.c["services"][0], "id": sid, "recall_months": 6}
    e.reload({**e.c, "services": [*e.c["services"], svc]})

    def add(user, start, made):
        e.db.book(user_key=f"telegram:{user}", channel="telegram", chat_key=user, lang="en", service_id=sid, start=start,
                  end=start + timedelta(minutes=30), name="Ann", phone=user, now=made)
    add("5", MON_10 + timedelta(hours=1), MON_10 - timedelta(days=3))
    add("6", MON_10 - timedelta(days=200), MON_10 - timedelta(days=201))
    sent = [o.chat for o in e.tick()]
    got = current(e)
    assert got["reminders"] == sent.count("5") > 0 and got["recalls"] == 1 and got["bookings"] == 0
    e.tick()
    assert current(e) == got                                    # nothing is sent or counted twice


def test_website_chat_visitors_are_counted():
    e = engine()
    chat = WebChatChannel(e, dispatcher_for(e))
    for i in range(3):
        token, _ = chat.new_visitor(f"203.0.113.{i}")
    asyncio.run(chat.handle(token, {"text": "hi"}, "203.0.113.2"))       # a known visitor is not a new chat
    assert current(e)["chats"] == 3


def test_months_and_the_turn_of_the_year(tmp_path):
    path = tmp_path / "clinic.db"
    db = Storage(path)
    for at in (datetime(2029, 12, 31, 23, 59), datetime(2030, 1, 1, 0, 0), datetime(2030, 1, 31, 23, 59)):
        usage.count(db, "bookings", at)
    db.db.close()
    db = Storage(path)                                                    # a restart keeps the numbers
    jan = usage.report(db, datetime(2030, 1, 15))
    assert (jan["current"]["bookings"], jan["previous_month"], jan["previous"]["bookings"]) == (2, "2029-12", 1)
    dec = usage.report(db, datetime(2029, 12, 31))
    assert dec["current"]["bookings"] == 1 and dec["previous"] is None    # not counted yet is not zero
    assert usage.report(db, datetime(2030, 3, 1))["previous"]["bookings"] == 0


def test_the_month_is_the_clinics_month(monkeypatch):
    c = resolve({**load_clinic(), "timezone": "Asia/Ashgabat"})
    e = Engine(c, Storage(":memory:"), [])

    class Fixed(datetime):
        @classmethod
        def now(cls, tz=None):
            return datetime(2030, 1, 31, 20, 30, tzinfo=ZoneInfo("UTC")).astimezone(tz)      # 01:30 on 1 February in Ashgabat
    monkeypatch.setattr("bot.core.engine.datetime", Fixed)
    usage.count(e.db, "bookings", e.now())
    assert e.db.usage_of("2030-02") == {"bookings": 1}


def test_a_failing_counter_does_not_stop_a_booking(caplog):
    e = engine()
    e.db.db.execute("DROP TABLE usage")
    turn = book(e)
    assert e.db.get(1)["status"] == "booked" and turn.replies
    assert "Could not count bookings" in caplog.text and usage.report(e.db, e.now()) is None


def test_the_report_has_counts_only():
    e = engine()
    book(e)
    text = json.dumps(Health(e, jobs_expected=False).report(), ensure_ascii=False)
    assert '"bookings": 1' in text
    for private in ("Zohra", "Testova", "65123456", "telegram:5"):
        assert private not in text
    assert set(usage.report(e.db, e.now())["current"]) == set(usage.KINDS)


@pytest.mark.parametrize("counted_before", [True, False])
def test_the_overview_shows_both_months(counted_before):
    e = engine()
    if counted_before:
        usage.count(e.db, "reminders", datetime(2029, 12, 5))
    book(e)
    html = views.dashboard(lambda k, **kw: k, overview(e.db, e.c, e.now(), "en"), plan="basic", health=None, versions=0, csrf="x",
                           now=e.now(), weekdays=["Mo", "Tu", "We", "Th", "Fr", "Sa", "Su"])
    assert "01.2030" in html and "12.2029" in html
    assert f'use_bookings</th><td>1</td><td>{"0" if counted_before else "—"}</td>' in html


def test_the_overview_without_a_database_has_no_counts():
    assert overview(None, load_clinic(), MON_10, "en")["usage"] is None
