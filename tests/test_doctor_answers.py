"""The doctor answers website patients from Telegram (issue #41): answer mode for one patient only, delivered or
waiting in the outbox, follow-ups back to the doctor, timeouts, owner only, nothing private reaches the patient."""
import asyncio
import copy
from datetime import datetime, timedelta

import pytest

from bot.channels.webchat import WebChatChannel, hash_token, reply_json
from bot.config import ConfigError, load_clinic, resolve, validate
from bot.core import Engine, Incoming
from bot.core.messages import Reply
from bot.storage import Storage
from helpers import dispatcher_for

OWNER = ("telegram", "900")


class Clock(Engine):
    at = datetime(2030, 1, 7, 10, 0)   # Monday, open

    def now(self):
        return self.at


class Doctor:
    """Stands in for the Telegram channel: records what is sent there."""
    name = "telegram"

    def __init__(self):
        self.out = []

    async def send(self, out):
        self.out.append(out)


def setup():
    raw = copy.deepcopy(load_clinic())
    raw.pop("features", None)
    raw["package"] = "standard"
    c = resolve(raw)
    validate(c)
    e = Clock(c, Storage(":memory:"), owners=[OWNER])
    d = dispatcher_for(e)
    tg = Doctor()
    d.add(tg)
    return e, WebChatChannel(e, d), tg, d


def web(chat, body, token=None):
    return asyncio.run(chat.handle(token, body, "10.0.0.1"))


def doctor(e, d, **kw):
    """The doctor does something in Telegram; messages for patients go through the dispatcher like in the bot."""
    turn = e.handle(Incoming("telegram", "900", "900", lang_hint="en", **kw))
    asyncio.run(d.send_all(turn.pushes))
    return turn


def ask(chat, text="Can I eat after braces are fitted?"):
    token = web(chat, {"text": text, "lang": "en"}).token
    web(chat, {"action": "askq"}, token)
    web(chat, {"text": "+000 000 0000"}, token)
    return token


def inbox(e, token):
    return [m for _, m in e.db.outbox_after("webchat", hash_token(token), 0)]


def acts(turn, i=-1):
    return [b.action for row in turn.replies[i].buttons for b in row]


# ---------- question -> answer -> patient reads it ----------
def test_offline_patient_reads_the_answer_at_the_next_visit():
    e, chat, tg, d = setup()
    token = ask(chat)
    assert acts_of(tg.out[0]) == ["ans:1", "rq:1"]
    turn = doctor(e, d, action="ans:1")
    assert "#1" in turn.replies[0].text and "braces" in turn.replies[0].text and acts(turn) == ["ansx"]
    turn = doctor(e, d, text="Yes, after two hours. Soft food first.")
    assert "next visit" in turn.replies[0].text and acts(turn) == ["endc:1"]       # waiting, and the doctor is told
    [msg] = inbox(e, token)
    assert msg["from"] == "doctor" and "Soft food first." in msg["html"] and e.doctor_name("en") in msg["html"]
    assert "900" not in str(msg)                                                    # no Telegram id
    assert e.db.open_requests() == []                                               # answered = done
    # the answer mode ended with the message: the doctor's next text goes nowhere
    turn = doctor(e, d, text="note to self")
    assert turn.pushes == [] and len(inbox(e, token)) == 1


def acts_of(out):
    return [b.action for row in out.reply.buttons for b in row]


def test_patient_with_the_chat_open_gets_it_and_the_doctor_is_told_sent():
    e, chat, tg, d = setup()
    token = ask(chat)
    chat.streams[hash_token(token)] += 1                                            # the widget's stream is open
    doctor(e, d, action="ans:1")
    turn = doctor(e, d, text="Yes.")
    assert "Sent to #1" in turn.replies[0].text and len(inbox(e, token)) == 1


def test_doctor_can_stop_answering_without_sending():
    e, chat, tg, d = setup()
    token = ask(chat)
    doctor(e, d, action="ans:1")
    assert "nothing was sent" in doctor(e, d, action="ansx").replies[0].text
    assert doctor(e, d, text="hello").pushes == [] and inbox(e, token) == []


# ---------- two patients ----------
def test_two_patients_at_the_same_time_get_only_their_own_answer():
    e, chat, tg, d = setup()
    a = ask(chat, "Question from A")
    b = ask(chat, "Question from B")
    doctor(e, d, action="ans:1")
    turn = doctor(e, d, action="ans:2")                                             # changed his mind: B first
    assert "Question from B" in turn.replies[0].text
    doctor(e, d, text="Answer for B")
    doctor(e, d, action="ans:1")
    doctor(e, d, text="Answer for A")
    assert ["Answer for A" in m["html"] for m in inbox(e, a)] == [True]
    assert ["Answer for B" in m["html"] for m in inbox(e, b)] == [True]
    # follow-ups come back marked with the right number
    tg.out.clear()
    web(chat, {"text": "Thanks! And sport?"}, a)
    web(chat, {"text": "From B again"}, b)
    assert ["#1" in o.reply.text and "sport" in o.reply.text for o in tg.out[:1]] == [True]
    assert "#2" in tg.out[1].reply.text and "From B again" in tg.out[1].reply.text
    assert acts_of(tg.out[0]) == ["ans:1", "endc:1"]


# ---------- the conversation ----------
def test_patient_messages_go_to_the_doctor_and_booking_buttons_still_work():
    e, chat, tg, d = setup()
    token = ask(chat)
    doctor(e, d, action="ans:1")
    doctor(e, d, text="Yes.")
    vid = hash_token(token)
    assert e.in_conversation(f"webchat:{vid}")                                      # the AI agent (#38) stays silent
    tg.out.clear()
    res = web(chat, {"text": "Great, thank you"}, token)
    assert res.replies[0]["html"] == "Sent to the doctor." and len(res.replies) == 1   # no bot help text
    assert len(tg.out) == 1 and "Great, thank you" in tg.out[0].reply.text
    res = web(chat, {"action": "svc:consult"}, token)                               # booking still works
    assert any(a and a.startswith("early:") for row in res.replies[0]["buttons"] for a in [b.get("action") for b in row])


def test_doctor_ends_the_conversation():
    e, chat, tg, d = setup()
    token = ask(chat)
    doctor(e, d, action="ans:1")
    doctor(e, d, text="Yes.")
    turn = doctor(e, d, action="endc:1")
    assert "ended" in turn.replies[0].text
    assert "ended the chat" in inbox(e, token)[-1]["html"]
    tg.out.clear()
    res = web(chat, {"text": "one more thing"}, token)
    assert tg.out == [] and "askq" in [b.get("action") for row in res.replies[0]["buttons"] for b in row]


def test_conversation_times_out():
    e, chat, tg, d = setup()
    token = ask(chat)
    doctor(e, d, action="ans:1")
    doctor(e, d, text="Yes.")
    e.at += timedelta(minutes=20)
    web(chat, {"text": "ok"}, token)                                                # writing keeps it open
    e.at += timedelta(minutes=20)
    assert not [o for o in e.tick() if (o.channel, o.chat) == OWNER]
    e.at += timedelta(minutes=11)
    ended = [o for o in e.tick() if (o.channel, o.chat) == OWNER]
    assert len(ended) == 1 and "no messages for 30 minutes" in ended[0].reply.text
    tg.out.clear()
    res = web(chat, {"text": "hello?"}, token)
    assert tg.out == [] and "askq" in [b.get("action") for row in res.replies[0]["buttons"] for b in row]


def test_answer_mode_times_out_so_nothing_goes_to_a_patient_by_mistake():
    e, chat, tg, d = setup()
    token = ask(chat)
    doctor(e, d, action="ans:1")
    e.at += timedelta(minutes=11)
    turn = doctor(e, d, text="Message meant for my assistant")
    assert turn.pushes == [] and inbox(e, token) == []
    assert "not sent" in turn.replies[0].text and acts(turn) == ["ans:1"]
    assert len(e.db.open_requests()) == 1


# ---------- only the owner ----------
def test_only_the_owner_can_answer_or_end():
    e, chat, tg, d = setup()
    victim = ask(chat)
    other = web(chat, {"text": "/start", "lang": "en"}).token
    for action in ["ans:1", "endc:1", "ansx"]:
        res = web(chat, {"action": action}, other)
        assert "answering" not in res.replies[0]["html"]
    web(chat, {"text": "my secret reply"}, other)
    assert inbox(e, victim) == []
    stranger = e.handle(Incoming("telegram", "77", "77", lang_hint="en", action="ans:1"))
    assert "answering" not in stranger.replies[0].text
    turn = e.handle(Incoming("telegram", "77", "77", lang_hint="en", text="hi"))
    assert turn.pushes == [] and inbox(e, victim) == []


def test_telegram_patients_get_answers_too():
    e, chat, tg, d = setup()
    p = lambda **kw: e.handle(Incoming("telegram", "5", "5", lang_hint="en", **kw))
    p(text="Do you work on Sunday?")
    p(action="askq")
    p(text="+000 000 0000")
    doctor(e, d, action="ans:1")
    tg.out.clear()
    turn = doctor(e, d, text="No, Monday to Saturday.")
    assert [(o.channel, o.chat) for o in tg.out] == [("telegram", "5")] and tg.out[0].reply.sender == "doctor"
    assert "Sent to #1" in turn.replies[0].text                                     # Telegram always delivers


def test_doctor_marker_only_on_doctor_messages():
    assert reply_json(Reply("hi", sender="doctor"))["from"] == "doctor"
    assert "from" not in reply_json(Reply("hi"))


@pytest.mark.parametrize("bad", [{"answer_minutes": 0}, {"chat_minutes": 2}])
def test_answer_settings_are_checked(bad):
    c = copy.deepcopy(load_clinic())
    c["requests"] = bad
    with pytest.raises(ConfigError, match="requests"):
        validate(c)
