"""Messages that cannot be sent right away wait in the database and are tried again (#81)."""
import asyncio
import json
from datetime import datetime, timedelta
from types import SimpleNamespace

import pytest
from telegram import error as tg

from bot.channels import ChannelDown, Dispatcher, Undeliverable
from bot.channels.telegram import TelegramChannel
from bot.core.health import Health
from bot.core.messages import Button, Outbound, Reply
from bot.send_queue import KEEP, MAX_TRIES, SendQueue
from bot.storage import Storage
from tests.test_plans_health import At, book, clinic

NOW = datetime(2030, 1, 7, 9, 0)
CHAT = "990000555"


class Messenger:
    """A channel that fails with `error` while it is set."""
    name = "telegram"

    def __init__(self, error=None):
        self.error, self.got = error, []

    async def send(self, out):
        if self.error:
            raise self.error
        self.got.append(out)

    @property
    def texts(self):
        return [o.reply.text for o in self.got]


class Clinic:
    """The engine, its database and one messenger, with a clock the test moves."""

    def __init__(self, error=None, path=":memory:", owners=()):
        self.db = Storage(path)
        self.engine = At(clinic("standard"), self.db, list(owners), now=NOW)
        self.tg = Messenger(error)
        self.d = Dispatcher(SendQueue(self.db, self.engine.now))
        self.d.add(self.tg)

    def tick(self, minutes=1, times=1):
        for _ in range(times):
            self.engine._now += timedelta(minutes=minutes)
            self.d.collect(self.engine.tick)
            asyncio.run(self.d.deliver())

    def send(self, *texts, chat=CHAT, **kw):
        return asyncio.run(self.d.send_all([Outbound("telegram", chat, Reply(t), **kw) for t in texts]))

    @property
    def messages(self):
        return Health(self.engine, jobs_expected=False).report()["messages"]

    @property
    def problems(self):
        return Health(self.engine, jobs_expected=False).report()["problems"]


# ---------- trying again ----------
def test_a_reminder_made_while_telegram_is_down_arrives_once():
    c = Clinic(ChannelDown("NetworkError"))
    book(c.db, NOW + timedelta(hours=24))
    c.tick(times=5)
    assert c.tg.got == [] and c.messages["waiting"] == 1
    c.tg.error = None
    c.tick(times=60)
    assert len(c.tg.got) == 1 and c.messages == {"waiting": 0, "failed": 0, "refused": 0}


def test_a_waiting_message_survives_a_restart(tmp_path):
    before = Clinic(ChannelDown("NetworkError"), path=tmp_path / "c.db")
    reply = Reply("Hi <b>Ann</b>", [[Button("Yes", "att:1"), Button("Map", url="https://example.org")]], sender="doctor")
    asyncio.run(before.d.send_all([Outbound("telegram", CHAT, reply)]))
    before.db.db.close()
    after = Clinic(path=tmp_path / "c.db")
    after.tick(minutes=5)
    assert [(o.chat, o.reply) for o in after.tg.got] == [(CHAT, reply)]


def test_messages_to_one_chat_keep_their_order():
    c = Clinic(ChannelDown("NetworkError"))
    c.send("cancelled")
    c.tg.error = None
    assert c.send("back again") == 0                 # the older message goes first
    c.tick(minutes=5)
    assert c.tg.texts == ["cancelled", "back again"]


def test_one_broken_message_does_not_hold_up_other_chats():
    c = Clinic(RuntimeError("odd"))
    c.send("odd one", chat="1")
    c.tg.error = None
    assert c.send("fine", chat="2") == 1


def test_a_round_stops_at_the_first_sign_that_the_messenger_is_down():
    c = Clinic(ChannelDown("TimedOut"))
    calls = []

    async def send(out):
        calls.append(out.chat)
        raise ChannelDown("TimedOut")
    c.tg.send = send
    asyncio.run(c.d.send_all([Outbound("telegram", str(i), Reply("x")) for i in range(20)]))
    assert calls == ["0"]                            # not twenty timeouts in a row
    c.tick()
    assert calls == ["0", "1"]                       # another chat is tried next: message 0 may be the cause


def test_too_many_messages_pauses_the_whole_messenger():
    c = Clinic(ChannelDown("RetryAfter", retry_after=600))
    c.send("a", chat="1")
    c.tg.error = None
    assert c.send("b", chat="2") == 0
    c.tick(minutes=9)
    assert c.tg.got == []
    c.tick(minutes=2)
    assert sorted(c.tg.texts) == ["a", "b"]


def test_two_rounds_at_the_same_time_send_a_message_once():
    c = Clinic()
    got = []

    async def slow(out):
        await asyncio.sleep(0.01)
        got.append(out.reply.text)
    c.tg.send = slow

    async def both():
        await asyncio.gather(c.d.send_all([Outbound("telegram", CHAT, Reply("a"))]),
                             c.d.send_all([Outbound("telegram", CHAT, Reply("b"))]), c.d.deliver())
    asyncio.run(both())
    assert got == ["a", "b"]


def test_a_failed_tick_leaves_nothing_marked_as_sent(monkeypatch):
    c = Clinic()
    book(c.db, NOW + timedelta(hours=24))
    real = c.engine.plan_notice
    monkeypatch.setattr(c.engine, "plan_notice", lambda now: 1 / 0)
    with pytest.raises(ZeroDivisionError):
        c.d.collect(c.engine.tick)
    monkeypatch.setattr(c.engine, "plan_notice", real)
    c.tick()
    assert len(c.tg.got) == 1


# ---------- not useful any more ----------
def test_a_reminder_is_dropped_when_the_next_one_is_due_and_after_the_visit_began():
    c = Clinic(ChannelDown("NetworkError"))
    book(c.db, NOW + timedelta(hours=24))
    c.tick(minutes=1)
    c.tick(minutes=22 * 60)                          # two hours before the visit: only the newer reminder waits
    assert c.messages["waiting"] == 1
    c.tick(minutes=2 * 60)                           # the visit began
    c.tg.error = None
    c.tick(minutes=10)
    assert c.tg.got == [] and c.messages["waiting"] == 0 and c.messages["failed"] > 0


def test_no_reminder_for_a_visit_that_was_cancelled_meanwhile():
    c = Clinic(ChannelDown("NetworkError"))
    appt = book(c.db, NOW + timedelta(hours=24))
    c.tick()
    _, outs = c.engine.doctor_cancel(appt)
    c.tg.error = None
    c.d.put(outs)
    c.tick(minutes=10)
    assert len(c.tg.got) == 1 and "cancel" in c.tg.texts[0].lower()
    assert c.messages["failed"] == 0


def test_an_offer_for_a_freed_time_ends_when_that_time_passes():
    c = Clinic()
    start = NOW + timedelta(hours=26)
    appt = book(c.db, start)
    c.db.add_waitlist(user_key="telegram:2", channel="telegram", chat_key="2", lang="en", service_id="checkup",
                      day=start.date(), now=NOW)
    _, outs = c.engine.doctor_cancel(appt)
    assert [(o.chat, o.until) for o in outs] == [("1", start), ("2", start)]


def test_other_messages_are_kept_for_a_few_days():
    c = Clinic(ChannelDown("NetworkError"))
    c.send("How was your visit?")
    c.tick(minutes=KEEP.total_seconds() // 60 - 60)
    assert c.messages["waiting"] == 1
    c.tick(minutes=61)
    assert c.messages == {"waiting": 0, "failed": 1, "refused": 0}


# ---------- never tried again ----------
def test_a_refused_message_is_not_tried_again_and_forgets_the_patient():
    c = Clinic(Undeliverable("Forbidden"))
    c.send("Dear Ann")
    c.tg.error = None
    c.tick(minutes=60, times=3)
    assert c.tg.got == [] and c.messages == {"waiting": 0, "failed": 0, "refused": 1}
    assert c.problems == []                          # a patient may block the bot: nothing for the provider to repair
    rows = [dict(r) for r in c.db.db.execute("SELECT * FROM send_queue")]
    assert CHAT not in json.dumps(rows) and "Ann" not in json.dumps(rows)


def test_an_unknown_error_is_given_up_after_a_number_of_tries():
    c = Clinic(RuntimeError("odd"))
    c.send("x", until=NOW + timedelta(days=30))
    c.tick(minutes=61, times=MAX_TRIES)
    assert c.messages == {"waiting": 0, "failed": 1, "refused": 0}


def test_a_channel_that_does_not_exist_refuses():
    c = Clinic()
    assert asyncio.run(c.d.send_all([Outbound("gone", CHAT, Reply("x"))])) == 0
    assert c.messages["refused"] == 1


# ---------- the health report ----------
def test_health_names_late_and_failed_messages_but_no_patient():
    c = Clinic(ChannelDown("NetworkError"))
    c.send("Dear Ann")
    c.tick(minutes=5)
    assert c.problems == []                          # a short break is normal
    c.tick(minutes=10)
    assert c.problems == ["1 message(s) could not be sent yet"]
    c.tick(minutes=KEEP.total_seconds() // 60)
    assert c.problems == ["1 message(s) never arrived in the last 24 hours"]
    c.tick(minutes=25 * 60)
    assert c.problems == [] and c.db.db.execute("SELECT COUNT(*) FROM send_queue").fetchone()[0] == 0


def test_an_outage_is_logged_once_not_every_minute(caplog):
    c = Clinic(ChannelDown("NetworkError"))
    c.send("x")
    c.tick(times=30)
    assert len([r for r in caplog.records if r.levelname == "WARNING"]) == 1
    assert CHAT not in caplog.text


# ---------- Telegram ----------
@pytest.mark.parametrize("error, expected", [
    (tg.Forbidden("bot was blocked by the user"), Undeliverable), (tg.BadRequest("Chat not found"), Undeliverable),
    (tg.NetworkError("connect"), ChannelDown), (tg.TimedOut(), ChannelDown), (tg.RetryAfter(30), ChannelDown),
    (tg.InvalidToken(), ChannelDown),
    (tg.BadRequest("Can't parse entities"), tg.BadRequest)])     # our own mistake: it must show up as failed
def test_telegram_errors(error, expected):
    async def fail(*a, **kw):
        raise error
    c = Clinic()
    ch = TelegramChannel(c.engine, c.d)
    ch.bot = SimpleNamespace(send_message=fail)
    with pytest.raises(expected) as e:
        asyncio.run(ch.send(Outbound("telegram", CHAT, Reply("x"))))
    if expected is not tg.BadRequest:
        assert str(e.value) == type(error).__name__  # only the kind of error, never the messenger's own text
    if isinstance(error, tg.RetryAfter):
        assert e.value.retry_after == 30


def test_messages_to_others_are_kept_when_the_answer_to_the_patient_fails(monkeypatch):
    c = Clinic()
    ch = TelegramChannel(c.engine, c.d)
    c.d.add(c.tg)
    turn = SimpleNamespace(replies=[], pushes=[Outbound("telegram", "7", Reply("New booking"))], close_keyboard=False)
    monkeypatch.setattr(c.engine, "handle", lambda inc: turn)

    async def fail(update, turn):
        raise tg.NetworkError("down")
    monkeypatch.setattr(ch, "render", fail)
    user, chat = SimpleNamespace(id=1, language_code="en", full_name="Ann"), SimpleNamespace(id=1, type="private")
    update = SimpleNamespace(effective_user=user, effective_chat=chat, callback_query=None,
                             effective_message=SimpleNamespace(contact=None, text="hi"))
    with pytest.raises(tg.NetworkError):
        asyncio.run(ch.on_update(update, None))
    c.tick()
    assert "New booking" in c.tg.texts


def test_the_morning_summary_is_only_for_that_morning():
    c = Clinic(owners=[("telegram", "7")])
    assert [o.until for o in c.engine.morning_summary()] == [datetime(2030, 1, 8)]
