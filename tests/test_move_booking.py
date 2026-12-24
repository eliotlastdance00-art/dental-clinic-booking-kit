"""The patient moves a booking to another time (#86)."""
import json
import threading
from datetime import date, datetime, timedelta

import pytest

from bot.config import ROOT, load_clinic
from bot.core import Engine, Incoming
from bot.core.engine import MOVES_MAX
from bot.send_queue import SendQueue
from bot.storage import PANEL, Storage
from bot.web.bookings import ActionError, Desk
from helpers import dispatcher_for

NOW = datetime(2030, 1, 7, 9, 0)                 # Monday
OLD, NEW = datetime(2030, 1, 9, 10, 0), datetime(2030, 1, 10, 15, 0)
ME, OTHER = "telegram:5", "telegram:6"


def book(db, start=OLD, user=ME, minutes=30, service="consult", now=NOW - timedelta(days=3), **kw):
    channel, _, chat = user.partition(":")
    return db.book(**{**dict(user_key=user, channel=channel, chat_key=chat, lang="en", service_id=service, start=start,
                             end=start + timedelta(minutes=minutes), name="Ann", phone="+99361234567", now=now), **kw})


class Chat:
    """One engine and what patients press in it."""

    def __init__(self, db=None):
        self.db = db or Storage(":memory:")
        self.e = Engine(load_clinic(), self.db, owners=[("telegram", "900")])
        self.at(NOW)
        for user in (ME, OTHER):
            self.db.set_lang(user, "en")

    def at(self, now):
        self.e.now = lambda: now

    def tap(self, action=None, user=ME, text=None):
        channel, _, chat = user.partition(":")
        return self.e.handle(Incoming(channel=channel, user=chat, chat=chat, action=action, text=text))

    def move(self, appt, to=NEW, user=ME):
        """Every step up to the question; returns the last answer."""
        self.tap(f"mv:{appt}", user)
        self.tap("other", user)
        self.tap(f"day:{to:%Y-%m-%d}", user)
        return self.tap(f"time:{to:%H:%M}", user)


def actions(turn):
    return [b.action for r in turn.replies for row in r.buttons for b in row]


def yes(appt, to=NEW):
    return f"mvok:{appt}:{to:%Y-%m-%dT%H:%M}"


@pytest.fixture
def chat():
    return Chat()


# ---------- the whole way ----------
def test_a_booking_moves_in_one_step(chat):
    appt = book(chat.db)
    assert f"mv:{appt}" in actions(chat.tap("my"))
    ask = chat.move(appt)
    assert "10:00" in ask.replies[0].text and "15:00" in ask.replies[0].text and actions(ask) == [yes(appt), "abort"]
    assert chat.db.get(appt)["start"] == "2030-01-09T10:00" and ask.pushes == []         # nothing changes before the answer
    done = chat.tap(yes(appt))
    row = chat.db.get(appt)
    assert (row["start"], row["end"], row["status"]) == ("2030-01-10T15:00", "2030-01-10T15:30", "booked")
    assert "15:00" in done.replies[0].text and len(chat.db.all_appointments()) == 1
    assert [o.chat for o in done.pushes] == ["900"]
    alert = done.pushes[0].reply
    assert "9 Jan" in alert.text and "10:00" in alert.text and "15:00" in alert.text and "Ann" in alert.text
    assert alert.buttons[0][0].action == f"ocx:{appt}"
    assert OLD in chat.e.free_list("consult", OLD.date()) and NEW not in chat.e.free_list("consult", NEW.date())


def test_the_nearest_time_is_one_tap_away(chat):
    appt = book(chat.db)
    first = chat.tap(f"mv:{appt}")
    assert "stays yours" in first.replies[0].text and actions(first) == ["early:2030-01-07T10:00", "other", "my"]
    assert actions(chat.tap("early:2030-01-07T10:00")) == [yes(appt, datetime(2030, 1, 7, 10, 0)), "abort"]


def test_its_own_time_does_not_stand_in_the_way(chat):
    appt = book(chat.db, minutes=60, service="diagnostics")
    chat.tap(f"mv:{appt}")
    chat.tap("other")
    offered = actions(chat.tap("day:2030-01-09"))
    assert "time:10:30" in offered and "time:09:30" in offered and "time:10:00" not in offered      # 10:00 is what it has now
    later = OLD + timedelta(minutes=30)
    chat.tap("time:10:30")
    chat.tap(yes(appt, later))
    assert chat.db.get(appt)["start"] == "2030-01-09T10:30" and chat.db.get(appt)["end"] == "2030-01-09T11:30"


# ---------- nobody loses a booking ----------
def test_someone_else_takes_the_wanted_time_first(chat):
    appt = book(chat.db)
    chat.move(appt)
    assert book(chat.db, NEW, OTHER)
    turn = chat.tap(yes(appt))
    assert "just taken" in turn.replies[0].text and "time:15:30" in actions(turn) and turn.pushes == []
    assert chat.db.get(appt)["start"] == "2030-01-09T10:00" and len(chat.db.upcoming_for_user(OTHER, NOW)) == 1
    chat.tap("time:15:30")                                                              # and goes on from there
    chat.tap(yes(appt, NEW + timedelta(minutes=30)))
    assert chat.db.get(appt)["start"] == "2030-01-10T15:30"


def test_moving_and_booking_the_same_time_at_once(tmp_path):
    for n in range(8):
        path = tmp_path / f"{n}.db"
        appt = book(Storage(path))
        barrier, got = threading.Barrier(2), {}

        def run(what, work, path=path, barrier=barrier, got=got):
            db = Storage(path)
            barrier.wait()
            got[what] = work(db)
        jobs = [threading.Thread(target=run, args=("move", lambda db, a=appt: db.move(a, ME, NEW, NEW + timedelta(minutes=30), NOW))),
                threading.Thread(target=run, args=("book", lambda db: book(db, NEW, OTHER)))]
        for j in jobs:
            j.start()
        for j in jobs:
            j.join()
        rows = [r for r in Storage(path).all_appointments() if r["status"] == "booked"]
        assert bool(got["move"]) != bool(got["book"])                                   # exactly one gets the time
        mine = [r["start"] for r in rows if r["user_key"] == ME]
        assert mine == (["2030-01-10T15:00"] if got["move"] else ["2030-01-09T10:00"])
        assert len([r for r in rows if r["start"] == "2030-01-10T15:00"]) == 1


def test_only_the_patients_own_coming_booking_can_move(chat):
    db = chat.db
    theirs, past = book(db, user=OTHER), book(db, NOW - timedelta(days=3))
    phoned = book(db, OLD + timedelta(hours=2), PANEL + ":", channel=PANEL, chat_key="")
    gone = book(db, OLD + timedelta(hours=4))
    db.cancel(gone, ME, NOW)
    for appt in (theirs, past, phoned, gone, 999):
        before = [tuple(r) for r in db.all_appointments()]
        assert "early:2030-01-07T10:00" not in actions(chat.tap(f"mv:{appt}"))
        chat.tap(yes(appt))
        assert [tuple(r) for r in db.all_appointments()] == before
    mine = book(db, OLD + timedelta(hours=5))
    for bad in ("mvok:x", f"mvok:{mine}", f"mvok:{mine}:x", f"mvok:{mine}:2030-01-13T10:00", f"mvok:{mine}:2030-01-10T15:07", "mv:x"):
        chat.tap(bad)                                                                   # Sunday, not on the grid, not a date
    assert db.get(mine)["start"] == "2030-01-09T15:00"


def test_a_service_that_is_gone_cannot_be_moved_but_cancelled(chat):
    appt = book(chat.db, service="old-service")
    assert [a for a in actions(chat.tap("my")) if a != "menu"] == [f"cxl:{appt}"]
    assert actions(chat.tap(f"mv:{appt}")) == actions(chat.tap("my"))


# ---------- changing one's mind ----------
def test_stopping_keeps_the_booking_and_says_so(chat):
    appt = book(chat.db)
    for stop in (dict(action="abort"), dict(text="/cancel")):
        chat.move(appt)
        turn = chat.tap(**stop)
        assert "stays" in turn.replies[0].text and "10:00" in turn.replies[0].text and "Booking cancelled" not in turn.replies[0].text
        assert chat.db.get(appt)["status"] == "booked" and chat.db.get_session(ME) == {}


def test_back_goes_one_step_and_the_move_goes_on(chat):
    appt = book(chat.db)
    chat.tap(f"mv:{appt}")
    chat.tap("other")
    chat.tap("day:2030-01-10")
    assert "day:2030-01-11" in actions(chat.tap("back"))
    assert "other" in actions(chat.tap("back"))
    chat.tap("other")
    chat.tap("day:2030-01-11")
    assert actions(chat.tap("time:09:00")) == [yes(appt, datetime(2030, 1, 11, 9, 0)), "abort"]


def test_a_new_booking_after_an_unfinished_move_is_a_new_booking(chat):
    appt = book(chat.db)
    chat.move(appt)
    chat.tap("svc:consult")
    turn = chat.tap("early:2030-01-07T10:00")
    assert "name" in turn.replies[0].text and "move" not in chat.db.get_session(ME)


def test_pressing_yes_twice_moves_once(chat):
    appt = book(chat.db)
    chat.move(appt)
    chat.tap(yes(appt))
    again = chat.tap(yes(appt))
    assert "15:00" in again.replies[0].text and again.pushes == [] and len(chat.db.recent_changes()) == 1


def test_an_unfinished_move_is_not_an_unfinished_booking(chat):
    chat.move(book(chat.db))
    chat.at(NOW + timedelta(hours=2))
    assert [o for o in chat.e.tick() if "finish" in o.reply.text.lower()] == [] and chat.db.open_requests() == []


def test_a_full_day_offers_no_waiting_list_while_moving(chat):
    appt = book(chat.db)
    chat.db.add_block(date(2030, 1, 11), NOW)
    chat.tap(f"mv:{appt}")
    chat.tap("other")
    turn = chat.tap("day:2030-01-11")
    assert "No free times" in turn.replies[0].text and "wl" not in actions(turn)


def test_a_booking_moves_only_a_few_times(chat):
    appt = book(chat.db)
    for i in range(MOVES_MAX):
        chat.tap(yes(appt, NEW + timedelta(minutes=30 * (i % 2))))
    assert len(chat.db.recent_changes()) == MOVES_MAX
    before = chat.db.get(appt)["start"]
    for turn in (chat.tap(f"mv:{appt}"), chat.tap(yes(appt, OLD))):
        assert chat.e.c["phone"] in turn.replies[0].text and "early:2030-01-07T10:00" not in actions(turn)
    assert chat.db.get(appt)["start"] == before


# ---------- reminders, waiting list, the doctor ----------
def test_reminders_follow_the_new_time(chat):
    db, e = chat.db, chat.e
    appt = book(db)
    chat.at(OLD - timedelta(hours=24))
    ask = e.tick()[0].reply                                                             # the reminder for the old time
    assert [b.action for row in ask.buttons for b in row] == [f"att:{appt}", f"cxl:{appt}", f"mv:{appt}"]
    chat.tap(f"att:{appt}")
    assert db.get(appt)["confirmed"] == 1
    chat.tap(yes(appt))
    assert db.get(appt)["confirmed"] == 0                                               # that was a yes to the old time
    chat.at(OLD - timedelta(hours=2))
    assert e.tick() == []
    chat.at(NEW - timedelta(hours=24))
    assert ["15:00" in o.reply.text for o in e.tick()] == [True]
    chat.at(NEW - timedelta(hours=2))
    assert ["15:00" in o.reply.text for o in e.tick()] == [True]


def test_moving_to_a_near_time_sends_no_late_reminder(chat):
    db, near = chat.db, NOW + timedelta(hours=3)
    appt = book(db)
    chat.tap(yes(appt, near))
    assert db.get(appt)["start"] == "2030-01-07T12:00"
    chat.at(NOW + timedelta(minutes=30))
    assert chat.e.tick() == [] and db.overdue_reminders(chat.e.now(), [24, 2]) == 0
    chat.at(near - timedelta(hours=2))
    assert len(chat.e.tick()) == 1


def test_a_reminder_that_still_waits_is_not_sent_with_the_old_time(chat):
    appt = book(chat.db)
    queue = SendQueue(chat.db, lambda: chat.e.now())
    chat.at(OLD - timedelta(hours=24))
    queue.collect(chat.e.tick)                                                          # Telegram is down, so it waits
    assert queue.due_chats() == [("telegram", "5")]
    chat.tap(yes(appt))
    queue.tidy()
    assert queue.due_chats() == []


def test_the_freed_time_goes_to_the_waiting_list(chat):
    appt = book(chat.db)
    chat.db.add_waitlist(user_key=OTHER, channel="telegram", chat_key="6", lang="en", service_id="consult", day=OLD.date(), now=NOW)
    pushes = chat.tap(yes(appt)).pushes
    assert [o.chat for o in pushes] == ["900", "6"] and pushes[1].until == OLD


def test_the_doctor_sees_the_move_in_the_panel_and_cannot_undo_it(chat):
    db, desk = chat.db, Desk(chat.db, chat.e, dispatcher_for(chat.e).send_all)
    appt = book(db)
    import asyncio
    asyncio.run(desk.act(appt, "confirm", NOW))
    chat.tap(yes(appt))
    chat.tap(yes(appt, NEW + timedelta(minutes=30)))
    last, first, confirm = desk.changes(chat.e.c, "en")
    assert (first["was"], first["start"], last["was"], last["start"]) == (OLD, NEW, NEW, NEW + timedelta(minutes=30))
    assert [x["action"] for x in (last, first, confirm)] == ["move", "move", "confirm"]
    assert not any(x["can_undo"] for x in (last, first, confirm)) and confirm["was"] is None
    with pytest.raises(ActionError, match="bk_undo_gone"):
        asyncio.run(desk.undo(last["id"], NOW))
    assert db.get(appt)["start"] == "2030-01-10T15:30"


def test_the_website_chat_moves_too(chat):
    appt = book(chat.db, user="webchat:abc")
    chat.db.set_lang("webchat:abc", "en")
    chat.move(appt, user="webchat:abc")
    turn = chat.tap(yes(appt), user="webchat:abc")
    assert "15:00" in turn.replies[0].text and chat.db.get(appt)["start"] == "2030-01-10T15:00"


def test_buttons_fit_into_telegram(chat):
    assert len(yes(10 ** 9).encode()) <= 64


def test_the_texts_exist_in_every_language():
    for lang in ("en", "ru", "tk"):
        d = json.loads((ROOT / "locales" / f"{lang}.json").read_text(encoding="utf-8"))
        assert all(d["bot"][k] for k in ("move_appt", "move_btn", "move_when", "move_none", "move_ask", "move_keep", "move_kept", "moved",
                                         "move_limit", "owner_moved"))
        assert d["admin"]["bk_did_move"]
