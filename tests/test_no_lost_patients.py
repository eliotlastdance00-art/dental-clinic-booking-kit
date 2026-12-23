"""Nothing gets lost (issue #36): a question typed outside a booking, and a booking left half-way, reach the doctor
exactly once; the patient is reminded once; closed hours collect requests into one message at opening time."""
import asyncio
import copy
from datetime import datetime, timedelta

import pytest

from bot.channels.webchat import WebChatChannel, hash_token
from bot.config import ConfigError, load_clinic, resolve, validate
from bot.core import Engine, Incoming
from bot.storage import Storage
from helpers import dispatcher_for

OWNER = ("telegram", "900")
MON_10 = datetime(2030, 1, 7, 10, 0)    # Monday, open
SUN_10 = datetime(2030, 1, 6, 10, 0)    # Sunday, closed; opens Monday 09:00


class Clock(Engine):
    at = MON_10

    def now(self):
        return self.at


def engine(at=MON_10, **requests):
    c = copy.deepcopy(load_clinic())
    if requests:
        c["requests"] = requests
    e = Clock(c, Storage(":memory:"), owners=[OWNER])
    e.at = at
    return e


def tg(e, user, **kw):
    return e.handle(Incoming("telegram", user, user, lang_hint="en", **kw))


def to_doctor(outs):
    return [o for o in outs if (o.channel, o.chat) == OWNER]


def ask(e, user="5", text="Do you treat children?", phone="+000 000 0000"):
    first = tg(e, user, text=text)
    second = tg(e, user, action="askq")
    return first, second, tg(e, user, text=phone)


def labels(turn, i=0):
    return [b.action for row in turn.replies[i].buttons for b in row]


# ---------- free-text questions ----------
def test_a_question_reaches_the_doctor_exactly_once_while_open():
    e = engine()
    first, second, last = ask(e)
    assert "askq" in labels(first) and "book" in labels(first)            # the menu is still there
    assert second.replies[0].ask_phone
    assert "with the doctor" in last.replies[0].text and "today" in last.replies[0].text
    sent = to_doctor(last.pushes)
    assert len(sent) == 1 and "Do you treat children?" in sent[0].reply.text and "+0000000000" in sent[0].reply.text
    assert [b.action for row in sent[0].reply.buttons for b in row] == ["ans:1", "rq:1"]
    e.at += timedelta(hours=3)
    assert to_doctor(e.tick()) == []                                     # not again


def test_a_question_at_night_waits_for_one_message_at_opening_time():
    e = engine(SUN_10)
    *_, last = ask(e)
    assert last.pushes == []
    assert "Mon 7 Jan" in last.replies[0].text and "09:00" in last.replies[0].text
    ask(e, user="6", text="Is parking free?")
    assert to_doctor(e.tick()) == []                                     # still closed
    e.at = datetime(2030, 1, 7, 9, 0)
    sent = to_doctor(e.tick())
    assert len(sent) == 1 and "2 new" in sent[0].reply.text
    assert "children" in sent[0].reply.text and "parking" in sent[0].reply.text
    e.at += timedelta(minutes=1)
    assert to_doctor(e.tick()) == []


def test_lunch_break_counts_as_closed():
    e = engine(datetime(2030, 1, 7, 13, 30))
    *_, last = ask(e)
    assert last.pushes == [] and "14:00" in last.replies[0].text


def test_patient_can_cancel_the_question():
    e = engine()
    tg(e, "5", text="hello")
    tg(e, "5", action="askq")
    tg(e, "5", action="abort")
    assert e.db.open_requests() == [] and to_doctor(e.tick()) == []


def test_bad_phone_is_asked_again_and_html_is_escaped():
    e = engine()
    tg(e, "5", text="<b>hi</b>")
    tg(e, "5", action="askq")
    assert tg(e, "5", text="abc").replies[0].ask_phone
    sent = to_doctor(tg(e, "5", text="+000 000 0000").pushes)
    assert "&lt;b&gt;hi&lt;/b&gt;" in sent[0].reply.text


def test_urgent_call_backs_still_go_at_once_at_night():
    e = engine(SUN_10)
    tg(e, "5", action="callme")
    turn = tg(e, "5", text="+000 000 0000")
    assert len(to_doctor(turn.pushes)) == 1


# ---------- unfinished bookings ----------
def half_booking(e, user="5"):
    tg(e, user, action="svc:consult")
    tg(e, user, action="early:2030-01-08T10:00")
    tg(e, user, text="Ann")                                              # stops at the phone step


def test_an_abandoned_booking_reaches_the_doctor_once_and_the_patient_once():
    e = engine()
    half_booking(e)
    e.at += timedelta(minutes=30)
    assert e.tick() == []                                                # not yet
    e.at += timedelta(minutes=31)
    out = e.tick()
    patient = [o for o in out if o.chat == "5"]
    assert len(patient) == 1 and "did not finish" in patient[0].reply.text
    assert [b.action for row in patient[0].reply.buttons for b in row] == ["book_svc:consult"]
    sent = to_doctor(out)
    assert len(sent) == 1 and "Unfinished booking #1" in sent[0].reply.text and "phone number" in sent[0].reply.text
    for _ in range(3):
        e.at += timedelta(hours=2)
        assert e.tick() == []                                            # never a second reminder or alert


def test_no_reminder_after_cancel():
    e = engine()
    half_booking(e)
    tg(e, "5", text="/cancel")
    e.at += timedelta(hours=2)
    assert e.tick() == [] and e.db.open_requests() == []


def test_finishing_the_booking_later_closes_the_note():
    e = engine()
    half_booking(e)
    e.at += timedelta(hours=2)
    e.tick()
    assert len(e.db.open_requests()) == 1
    tg(e, "5", action="book_svc:consult")
    tg(e, "5", action="early:2030-01-08T10:00")
    tg(e, "5", text="Ann")
    tg(e, "5", text="+000 000 0000")
    tg(e, "5", action="confirm")
    assert e.db.open_requests() == []


def test_abandoned_at_night_goes_into_the_morning_message():
    e = engine(datetime(2030, 1, 6, 20, 0))
    half_booking(e)
    e.at += timedelta(hours=2)
    out = e.tick()
    assert len([o for o in out if o.chat == "5"]) == 1 and to_doctor(out) == []
    e.at = datetime(2030, 1, 7, 9, 0)
    sent = to_doctor(e.tick())
    assert len(sent) == 1 and "1 new" in sent[0].reply.text and "Unfinished booking" in sent[0].reply.text


# ---------- the doctor ----------
def test_requests_command_and_done_button():
    e = engine()
    ask(e)
    ask(e, user="6", text="Is parking free?")
    listed = tg(e, "900", text="/requests")
    assert "Open requests: 2" in listed.replies[0].text and labels(listed) == ["ans:1", "rq:1", "ans:2", "rq:2"]
    assert "only for the doctor" in tg(e, "5", text="/requests").replies[0].text
    stranger = tg(e, "5", action="rq:1")                                 # a patient cannot close it
    assert "Marked done" not in stranger.replies[0].text and len(e.db.open_requests()) == 2
    assert "Marked done" in tg(e, "900", action="rq:1").replies[0].text
    assert "already" in tg(e, "900", action="rq:1").replies[0].text
    assert [r["id"] for r in e.db.open_requests()] == [2]
    tg(e, "900", action="rq:2")
    assert "No open requests" in tg(e, "900", text="/requests").replies[0].text


def test_doctor_typing_text_is_not_offered_to_send_it_to_himself():
    e = engine()
    turn = tg(e, "900", text="hello")
    assert "askq" not in labels(turn)


def test_old_requests_are_deleted_after_the_set_time():
    e = engine(keep_days=2)
    ask(e)
    e.at += timedelta(days=1)
    e.tick()
    assert e.db.get_request(1) is not None
    e.at += timedelta(days=1, minutes=1)
    e.tick()
    assert e.db.get_request(1) is None


@pytest.mark.parametrize("bad", [{"keep_days": 0}, {"abandoned_after_minutes": 1}, {"keep_days": "30"}, {"keep_days": True}])
def test_request_settings_are_checked(bad):
    c = copy.deepcopy(load_clinic())
    c["requests"] = bad
    with pytest.raises(ConfigError, match="requests"):
        validate(c)


def test_reminder_waits_for_the_set_time():
    e = engine(abandoned_after_minutes=120)
    half_booking(e)
    e.at += timedelta(hours=1)
    assert e.tick() == []
    e.at += timedelta(hours=1, minutes=1)
    assert len(to_doctor(e.tick())) == 1


# ---------- website chat ----------
class Sent:
    name = "telegram"

    def __init__(self):
        self.out = []

    async def send(self, out):
        self.out.append(out)


def test_website_questions_and_unfinished_bookings_reach_the_doctor():
    raw = copy.deepcopy(load_clinic())
    raw.pop("features", None)
    raw["package"] = "standard"
    c = resolve(raw)
    validate(c)
    e = Clock(c, Storage(":memory:"), owners=[OWNER])
    d = dispatcher_for(e)
    doctor = Sent()
    d.add(doctor)
    chat = WebChatChannel(e, d)
    run = lambda body, token=None: asyncio.run(chat.handle(token, body, "10.0.0.1"))
    token = run({"text": "Do you work on Saturday?", "lang": "en"}).token
    run({"action": "askq"}, token)
    run({"text": "+000 000 0000"}, token)
    assert len(doctor.out) == 1 and "website chat" in doctor.out[0].reply.text and "Saturday" in doctor.out[0].reply.text

    other = run({"action": "svc:consult", "lang": "en"}).token
    run({"action": "early:2030-01-08T10:00"}, other)
    e.at += timedelta(hours=2)
    out = e.tick()
    vid = hash_token(other)
    assert [(o.channel, o.chat) for o in out if o.channel == "webchat"] == [("webchat", vid)]
    sent = to_doctor(out)
    assert len(sent) == 1 and "website chat" in sent[0].reply.text and "entering the name" in sent[0].reply.text
    assert all(other not in str(dict(r)) for r in e.db.open_requests())    # only the hash is stored


# ---------- long lists fit Telegram's limit (4096 characters per message) ----------
def parts_ok(replies, ids):
    seen = []
    for r in replies:
        assert len(r.text) < 4096
        in_text = [i for i in ids if f"#{i}</b>" in r.text]
        assert [b.action for row in r.buttons for b in row] == [a for i in in_text for a in (f"ans:{i}", f"rq:{i}")]   # own buttons
        seen += in_text
    assert seen == ids                                                    # every request, once, never cut in two


def test_twelve_long_night_questions_reach_the_doctor_in_parts():
    e = engine(SUN_10)
    for n in range(12):
        ask(e, user=str(100 + n), text=f"Q{n} " + "x" * 496)               # 500 characters each
    e.at = datetime(2030, 1, 7, 9, 0)
    sent = to_doctor(e.tick())
    assert len(sent) > 1 and "12 new" in sent[0].reply.text
    parts_ok([o.reply for o in sent], list(range(1, 13)))
    assert e.db.unnotified_requests() == []
    listed = tg(e, "900", text="/requests")
    assert len(listed.replies) > 1 and "Open requests: 12" in listed.replies[0].text
    parts_ok(listed.replies, list(range(1, 13)))


def test_only_booking_sessions_are_read_and_old_sessions_are_forgotten():
    e = engine(keep_days=2)
    half_booking(e, "5")
    tg(e, "6", action="callme")                                           # waiting for a phone, not a booking
    tg(e, "7", text="hello")                                              # a question not sent
    e.at += timedelta(hours=2)
    assert [k for k, _ in e.db.stale_sessions(e.at, ("day", "time", "name", "phone", "confirm"))] == ["telegram:5"]
    e.tick()
    assert e.db.stale_sessions(e.at, ("day", "time", "name", "phone", "confirm")) == []   # reminded ones are skipped
    e.at += timedelta(days=2, minutes=1)
    e.tick()
    assert e.db.db.execute("SELECT COUNT(*) FROM sessions").fetchone()[0] == 0
