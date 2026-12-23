"""The Telegram adapter only translates: updates -> Incoming, Reply -> Telegram calls."""
import asyncio
from types import SimpleNamespace

from bot.channels.telegram import TelegramChannel, inline_markup, to_incoming
from bot.core import Button, Engine, Outbound, Reply, Turn
from bot.storage import Storage
from helpers import dispatcher_for, general_clinic


class FakeBot:
    def __init__(self):
        self.calls = []

    async def send_message(self, chat_id, text, parse_mode=None, reply_markup=None):
        self.calls.append(("send", chat_id, text, reply_markup))
        return SimpleNamespace(delete=self._noop)

    async def send_document(self, chat_id, document, caption=None, parse_mode=None):
        self.calls.append(("document", chat_id, caption, document))

    async def _noop(self):
        pass


class FakeQuery:
    def __init__(self, data, fail_edit=False):
        self.data, self.fail_edit, self.edited = data, fail_edit, []

    async def answer(self):
        pass

    async def edit_message_text(self, text, parse_mode=None, reply_markup=None):
        if self.fail_edit:
            raise RuntimeError("message is too old")
        self.edited.append(text)


def update(text=None, data=None, contact=None, chat_type="private", query=None):
    user = SimpleNamespace(id=7, language_code="ru-RU", full_name="Ann")
    msg = SimpleNamespace(text=text, contact=contact)
    return SimpleNamespace(effective_user=user, effective_chat=SimpleNamespace(id=7, type=chat_type),
                           effective_message=msg, callback_query=query or (FakeQuery(data) if data else None))


def channel():
    engine = Engine(general_clinic(), Storage(":memory:"))
    ch = TelegramChannel(engine, dispatcher_for(engine))
    ch.bot = FakeBot()
    return ch


def test_updates_become_incoming():
    assert to_incoming(update(text="/start")).text == "/start"
    assert to_incoming(update(data="svc:checkup")).action == "svc:checkup"
    inc = to_incoming(update(contact=SimpleNamespace(phone_number="+99361234567")))
    assert inc.phone == "+99361234567" and inc.user_key == "telegram:7" and inc.lang_hint == "ru-RU"


def test_buttons_and_links_render():
    m = inline_markup(Reply("x", [[Button("Book", "book"), Button("Review", url="https://example.com")]]))
    assert m.inline_keyboard[0][0].callback_data == "book" and m.inline_keyboard[0][1].url == "https://example.com"


def test_button_press_edits_and_falls_back_to_a_new_message():
    ch = channel()
    q = FakeQuery("menu")
    asyncio.run(ch.render(update(query=q), Turn([Reply("hello")])))
    assert q.edited == ["hello"] and ch.bot.calls == []
    q2 = FakeQuery("menu", fail_edit=True)
    asyncio.run(ch.render(update(query=q2), Turn([Reply("again")])))
    assert ch.bot.calls[0][:3] == ("send", 7, "again")


def test_phone_keyboard_files_and_group_silence():
    ch = channel()
    asyncio.run(ch.render(update(text="Ann"), Turn([Reply("phone?", ask_phone=True)])))
    assert ch.bot.calls[-1][3].keyboard[0][0].request_contact
    asyncio.run(ch.render(update(text="x"), Turn([Reply("csv", file=("a.csv", b"1"))])))
    assert ch.bot.calls[-1][0] == "document"
    before = len(ch.bot.calls)
    asyncio.run(ch.on_update(update(text="hello everyone", chat_type="group"), None))
    assert len(ch.bot.calls) == before          # plain group chatter is ignored for now


def test_dispatcher_routes_by_channel_and_survives_failures():
    sent = []

    class Web:
        name = "webchat"

        async def send(self, out):
            if out.chat == "bad":
                raise RuntimeError("offline")
            sent.append(out.chat)

    d = dispatcher_for(Engine(general_clinic(), Storage(":memory:")))
    d.add(Web())
    n = asyncio.run(d.send_all([Outbound("webchat", "a", Reply("1")), Outbound("webchat", "bad", Reply("2")),
                                Outbound("whatsapp", "c", Reply("3"))]))
    assert n == 1 and sent == ["a"]
