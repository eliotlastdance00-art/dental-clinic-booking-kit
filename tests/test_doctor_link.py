"""Deep link /start doc_<id>: booking with a chosen doctor skips the doctor list."""
import asyncio
from datetime import datetime
from types import SimpleNamespace

from bot.app import DOCTOR, SERVICE, ClinicBot
from bot.config import load_clinic
from bot.storage import Storage

CLINIC = load_clinic()


class Chat:
    def __init__(self):
        self.sent = []

    async def send_message(self, text, parse_mode=None, reply_markup=None):
        self.sent.append((text, reply_markup))


class Query:
    def __init__(self, data):
        self.data = data

    async def answer(self):
        pass

    async def edit_message_text(self, text, parse_mode=None, reply_markup=None):
        raise RuntimeError("force a new message so the test can read it")


def update(chat, text=None, data=None):
    return SimpleNamespace(effective_user=SimpleNamespace(id=5, language_code="en"), effective_chat=chat,
                           message=SimpleNamespace(text=text) if text else None,
                           callback_query=Query(data) if data else None)


class Bot(ClinicBot):
    def now(self):
        return datetime(2030, 1, 7, 9, 0)   # Monday


def buttons(markup):
    return [b.callback_data for row in markup.inline_keyboard for b in row]


def test_doctor_link_lists_only_that_doctors_services_and_skips_doctor_step():
    db = Storage(":memory:")
    db.set_lang(5, "en")
    bot, chat, ctx = Bot(CLINIC, db, owner_chat_id=None), Chat(), SimpleNamespace(user_data={})
    state = asyncio.run(bot.book_start(update(chat, text="/start doc_murat"), ctx))
    text, markup = chat.sent[-1]
    assert state == SERVICE and "Dr. Murat Ovezov" in text
    assert buttons(markup) == ["svc:checkup", "svc:filling", "svc:extraction", "menu"]   # no whitening, no symptom list

    state = asyncio.run(bot.pick_service(update(chat, data="svc:checkup"), ctx))
    text, markup = chat.sent[-1]
    data = buttons(markup)
    assert state == DOCTOR
    assert data[0].startswith("early:murat:")                 # earliest time with Murat, not with Leyla
    assert "doc:murat" in data and "doc:any" not in data and "doc:leyla" not in data


def test_unknown_doctor_falls_back_to_normal_service_list():
    db = Storage(":memory:")
    db.set_lang(5, "en")
    bot, chat, ctx = Bot(CLINIC, db, owner_chat_id=None), Chat(), SimpleNamespace(user_data={})
    asyncio.run(bot.book_start(update(chat, text="/start doc_nobody"), ctx))
    text, markup = chat.sent[-1]
    assert len([b for b in buttons(markup) if b.startswith("svc:")]) == len(CLINIC["services"])
    assert "prefer_doctor" not in ctx.user_data


def test_service_link_still_works():
    db = Storage(":memory:")
    db.set_lang(5, "en")
    bot, chat, ctx = Bot(CLINIC, db, owner_chat_id=None), Chat(), SimpleNamespace(user_data={})
    state = asyncio.run(bot.book_start(update(chat, text="/start book_cleaning"), ctx))
    assert state == DOCTOR and ctx.user_data["service"] == "cleaning"
