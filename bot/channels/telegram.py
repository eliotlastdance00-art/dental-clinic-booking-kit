"""Telegram adapter (python-telegram-bot 22): updates -> Incoming, Reply -> messages."""
from __future__ import annotations

import logging
from datetime import time as dtime

from telegram import (InlineKeyboardButton, InlineKeyboardMarkup, InputFile, KeyboardButton, ReplyKeyboardMarkup,
                      ReplyKeyboardRemove, Update)
from telegram.constants import ParseMode
from telegram.error import BadRequest, Forbidden, InvalidToken, NetworkError, RetryAfter
from telegram.ext import Application, CallbackQueryHandler, ContextTypes, MessageHandler, filters

from ..core.engine import Engine
from ..core.messages import Incoming, Outbound, Reply, Turn
from . import ChannelDown, Dispatcher, Undeliverable

log = logging.getLogger("dental-bot")
NAME = "telegram"


def inline_markup(reply: Reply) -> InlineKeyboardMarkup | None:
    if not reply.buttons:
        return None
    return InlineKeyboardMarkup([[InlineKeyboardButton(b.label, url=b.url) if b.url else InlineKeyboardButton(b.label, callback_data=b.action)
                                  for b in row] for row in reply.buttons])


def to_incoming(update: Update) -> Incoming:
    user, chat, msg, q = update.effective_user, update.effective_chat, update.effective_message, update.callback_query
    base = dict(channel=NAME, user=str(user.id), chat=str(chat.id), lang_hint=user.language_code, display_name=user.full_name or "")
    if q is not None:
        return Incoming(action=q.data, **base)
    if msg is not None and msg.contact is not None:
        return Incoming(phone=msg.contact.phone_number, **base)
    return Incoming(text=(msg.text if msg is not None and msg.text else ""), **base)


class TelegramChannel:
    name = NAME

    def __init__(self, engine: Engine, dispatcher: Dispatcher):
        self.engine = engine
        self.dispatcher = dispatcher
        self.bot = None
        dispatcher.add(self)

    # ---------- sending ----------
    async def _send_reply(self, chat_id: int, reply: Reply) -> None:
        if reply.file:
            name, data = reply.file
            await self.bot.send_document(chat_id, InputFile(data, filename=name), caption=reply.text, parse_mode=ParseMode.HTML)
            return
        markup = inline_markup(reply)
        if reply.ask_phone:
            markup = ReplyKeyboardMarkup([[KeyboardButton(self.engine.t(self._lang_of(chat_id), "share_phone"), request_contact=True)]],
                                         resize_keyboard=True, one_time_keyboard=True)
        await self.bot.send_message(chat_id, reply.text, parse_mode=ParseMode.HTML, reply_markup=markup)

    def _lang_of(self, chat_id: int) -> str:
        return self.engine.db.get_lang(f"{NAME}:{chat_id}") or self.engine.c["default_language"]

    async def send(self, out: Outbound) -> None:
        try:
            await self._send_reply(int(out.chat), out.reply)
        except Forbidden as e:                           # the patient blocked the bot or left Telegram
            raise Undeliverable(type(e).__name__) from e
        except BadRequest as e:                          # a NetworkError too, so it comes before that
            if "chat not found" in str(e).lower():
                raise Undeliverable(type(e).__name__) from e
            raise                                        # a malformed message is our mistake: it shows up as failed
        except RetryAfter as e:
            wait = e.retry_after                         # seconds, or a timedelta (python-telegram-bot changes this)
            raise ChannelDown(type(e).__name__, wait.total_seconds() if hasattr(wait, "total_seconds") else wait) from e
        except (NetworkError, InvalidToken) as e:
            raise ChannelDown(type(e).__name__) from e

    async def render(self, update: Update, turn: Turn) -> None:
        chat_id = update.effective_chat.id
        q = update.callback_query
        if q is not None:
            await q.answer()
        if turn.close_keyboard:   # remove the "share phone" keyboard with a short message, then delete it
            tmp = await self.bot.send_message(chat_id, "✓", reply_markup=ReplyKeyboardRemove())
            try:
                await tmp.delete()
            except Exception:
                pass
        for i, reply in enumerate(turn.replies):
            if i == 0 and q is not None and not reply.ask_phone and not reply.file:
                try:   # a button press edits the message it belongs to
                    await q.edit_message_text(reply.text, parse_mode=ParseMode.HTML, reply_markup=inline_markup(reply))
                    continue
                except Exception:  # too old, not text, or identical content
                    pass
            await self._send_reply(chat_id, reply)

    # ---------- receiving ----------
    async def on_update(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        if update.effective_user is None or update.effective_chat is None:
            return
        if update.effective_chat.type != "private" and update.callback_query is None:
            msg = update.effective_message
            # in groups only react to commands; free conversation in groups comes with the AI assistant
            if msg is None or not (msg.text or "").startswith("/"):
                return
        turn = self.engine.handle(to_incoming(update))
        self.dispatcher.put(turn.pushes)       # first: the answer to the patient may fail
        await self.render(update, turn)
        await self.dispatcher.deliver({(o.channel, o.chat) for o in turn.pushes})

    async def _tick(self, context: ContextTypes.DEFAULT_TYPE) -> None:
        self.dispatcher.collect(self.engine.tick)
        await self.dispatcher.deliver()

    async def _morning(self, context: ContextTypes.DEFAULT_TYPE) -> None:
        await self.dispatcher.send_all(self.engine.morning_summary())

    def register(self, app: Application, run_jobs: bool = True) -> None:
        self.bot = app.bot
        app.add_handler(CallbackQueryHandler(self.on_update))
        app.add_handler(MessageHandler(filters.ALL & ~filters.StatusUpdate.ALL, self.on_update))
        if not run_jobs:
            return
        if app.job_queue:
            app.job_queue.run_repeating(self._tick, interval=60, first=10)
            hm = self.engine.c["booking"].get("daily_summary_time")
            if hm and self.engine.owners:
                h, m = map(int, hm.split(":"))
                app.job_queue.run_daily(self._morning, time=dtime(h, m, tzinfo=self.engine.tz))
        else:
            log.warning("JobQueue not available: install python-telegram-bot[job-queue] for reminders")
