"""Telegram handlers: language choice, booking flow, services, hours, my appointments,
urgent call-back requests, clinic commands (/today, /tomorrow) and reminders."""
from __future__ import annotations

import html
import logging
import re
import warnings
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

from telegram import (InlineKeyboardButton as Btn, InlineKeyboardMarkup, KeyboardButton,
                      ReplyKeyboardMarkup, ReplyKeyboardRemove, Update)
from telegram.constants import ParseMode
from telegram.ext import (Application, CallbackQueryHandler, CommandHandler, ContextTypes,
                          ConversationHandler, MessageHandler, filters)
from telegram.warnings import PTBUserWarning

from .config import DAYS, text
from .i18n import Translator
from .slots import bookable_days, free_starts
from .storage import FMT, Storage

warnings.filterwarnings("ignore", category=PTBUserWarning)  # per_message notice for mixed handlers
log = logging.getLogger("dental-bot")

SERVICE, DOCTOR, DAY, TIME, NAME, PHONE, CONFIRM = range(7)
EMERGENCY_PHONE = 20


class ClinicBot:
    def __init__(self, clinic: dict, storage: Storage, owner_chat_id: int | None):
        self.c = clinic
        self.db = storage
        self.owner = owner_chat_id
        self.tr = Translator(clinic["languages"], clinic["default_language"])
        self.tz = ZoneInfo(clinic["timezone"])
        self.services = {s["id"]: s for s in clinic["services"]}
        self.doctors = {d["id"]: d for d in clinic["doctors"]}

    # ---------- helpers ----------
    def now(self) -> datetime:
        return datetime.now(self.tz).replace(tzinfo=None, second=0, microsecond=0)

    def lang(self, update: Update) -> str:
        user = update.effective_user
        return self.db.get_lang(user.id) or self.tr.pick(user.language_code)

    def t(self, lang: str, key: str, **kw) -> str:
        return self.tr.t(lang, key, **kw)

    def price(self, lang: str, svc: dict) -> str:
        return self.t(lang, "price_free") if svc["price"] == 0 else f"{self.c.get('currency_symbol', '$')}{svc['price']:g}"

    def menu_markup(self, lang: str) -> InlineKeyboardMarkup:
        t = lambda k: self.t(lang, k)
        return InlineKeyboardMarkup([
            [Btn(t("menu_book"), callback_data="book")],
            [Btn(t("menu_services"), callback_data="services"), Btn(t("menu_hours"), callback_data="hours")],
            [Btn(t("menu_my"), callback_data="my")],
            [Btn(t("menu_emergency"), callback_data="emergency"), Btn(t("menu_language"), callback_data="lang")],
        ])

    def back_to_menu(self, lang: str) -> InlineKeyboardMarkup:
        return InlineKeyboardMarkup([[Btn(self.t(lang, "main_menu"), callback_data="menu")]])

    def welcome_text(self, lang: str) -> str:
        s = self.t(lang, "welcome", clinic=html.escape(self.c["name"]))
        if self.c.get("demo"):
            s += "\n\n" + self.t(lang, "demo_note")
        return s

    async def show(self, update: Update, body: str, markup=None) -> None:
        """Edit the message behind a button press, or send a new message."""
        q = update.callback_query
        if q:
            await q.answer()
            try:
                await q.edit_message_text(body, parse_mode=ParseMode.HTML, reply_markup=markup)
                return
            except Exception:  # message too old or identical content
                pass
        await update.effective_chat.send_message(body, parse_mode=ParseMode.HTML, reply_markup=markup)

    async def notify_owner(self, context: ContextTypes.DEFAULT_TYPE, key: str, **kw) -> None:
        if not self.owner:
            return
        try:
            await context.bot.send_message(self.owner, self.t(self.c.get("owner_language", self.tr.default), key, **kw),
                                           parse_mode=ParseMode.HTML)
        except Exception as e:  # never break the patient flow because of the owner chat
            log.warning("Owner notification failed: %s", e)

    def appt_fields(self, lang: str, row) -> dict:
        start = datetime.strptime(row["start"], FMT)
        return dict(service=html.escape(text(self.services[row["service_id"]]["name"], lang)) if row["service_id"] in self.services else row["service_id"],
                    doctor=html.escape(text(self.doctors[row["doctor_id"]]["name"], lang)) if row["doctor_id"] in self.doctors else row["doctor_id"],
                    date=self.tr.date(lang, start.date()), time=start.strftime("%H:%M"),
                    name=html.escape(row["name"]), phone=html.escape(row["phone"]))

    @staticmethod
    def clean_phone(raw: str) -> str | None:
        s = raw.strip()
        digits = re.sub(r"\D", "", s)
        if not 7 <= len(digits) <= 15 or re.search(r"[^\d+\-\s().]", s):
            return None
        return ("+" if s.startswith("+") else "") + digits

    # ---------- start / menu / language ----------
    async def start(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
        context.user_data.clear()
        if self.db.get_lang(update.effective_user.id) is None:
            await self.ask_language(update, context)
        else:
            lang = self.lang(update)
            await update.effective_chat.send_message(self.welcome_text(lang), parse_mode=ParseMode.HTML,
                                                     reply_markup=self.menu_markup(lang))
        return ConversationHandler.END

    async def ask_language(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        lang = self.lang(update)
        rows = [[Btn(self.tr.language_name(code), callback_data=f"lang:{code}")] for code in self.c["languages"]]
        await self.show(update, self.t(lang, "choose_language"), InlineKeyboardMarkup(rows))

    async def set_language(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        code = update.callback_query.data.split(":", 1)[1]
        if code in self.c["languages"]:
            self.db.set_lang(update.effective_user.id, code)
        lang = self.lang(update)
        await self.show(update, self.welcome_text(lang), self.menu_markup(lang))

    async def menu(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
        context.user_data.clear()
        lang = self.lang(update)
        await self.show(update, self.welcome_text(lang), self.menu_markup(lang))
        return ConversationHandler.END

    async def help(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        lang = self.lang(update)
        await update.effective_chat.send_message(self.t(lang, "help"), reply_markup=self.menu_markup(lang))

    # ---------- information ----------
    async def services_info(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        lang = self.lang(update)
        lines = [self.t(lang, "services_header"), ""]
        for s in self.c["services"]:
            lines.append(self.t(lang, "service_line", name=html.escape(text(s["name"], lang)), price=self.price(lang, s),
                                duration=s["duration"], description=html.escape(text(s["description"], lang))))
        markup = InlineKeyboardMarkup([[Btn(self.t(lang, "menu_book"), callback_data="book")],
                                       [Btn(self.t(lang, "main_menu"), callback_data="menu")]])
        await self.show(update, "\n".join(lines), markup)

    async def hours_info(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        lang = self.lang(update)
        lines = [self.t(lang, "hours_header")]
        for i, d in enumerate(DAYS):
            h = self.c["hours"][d]
            lines.append(f"{self.tr.weekday(lang, i)}: " + (f"{h[0]}–{h[1]}" if h else self.t(lang, "closed")))
        lines += ["", self.t(lang, "contact", address=html.escape(text(self.c.get("address", ""), lang)),
                             phone=html.escape(self.c.get("phone", "")))]
        await self.show(update, "\n".join(lines), self.back_to_menu(lang))

    # ---------- my appointments ----------
    async def my_appointments(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        lang = self.lang(update)
        rows = self.db.upcoming_for_user(update.effective_user.id, self.now())
        if not rows:
            await self.show(update, self.t(lang, "my_none"), self.back_to_menu(lang))
            return
        lines, buttons = [self.t(lang, "my_header")], []
        for r in rows:
            f = self.appt_fields(lang, r)
            lines.append(self.t(lang, "my_item", **f))
            buttons.append([Btn(self.t(lang, "cancel_appt", date=f["date"], time=f["time"]), callback_data=f"cxl:{r['id']}")])
        buttons.append([Btn(self.t(lang, "main_menu"), callback_data="menu")])
        await self.show(update, "\n".join(lines), InlineKeyboardMarkup(buttons))

    async def cancel_appointment(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        lang = self.lang(update)
        appt_id = int(update.callback_query.data.split(":", 1)[1])
        row = self.db.cancel(appt_id, update.effective_user.id, self.now())
        if not row:
            await self.my_appointments(update, context)
            return
        f = self.appt_fields(lang, row)
        await self.show(update, self.t(lang, "appt_cancelled", date=f["date"], time=f["time"]), self.back_to_menu(lang))
        await self.notify_owner(context, "owner_cancelled", **self.appt_fields(self.c.get("owner_language", "en"), row))

    # ---------- booking conversation ----------
    async def book_start(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
        context.user_data.clear()
        lang = self.lang(update)
        if self.db.get_lang(update.effective_user.id) is None:
            self.db.set_lang(update.effective_user.id, lang)
        rows = [[Btn(f"{text(s['name'], lang)} · {self.price(lang, s)}", callback_data=f"svc:{s['id']}")] for s in self.c["services"]]
        rows.append([Btn(self.t(lang, "main_menu"), callback_data="menu")])
        await self.show(update, self.t(lang, "choose_service"), InlineKeyboardMarkup(rows))
        return SERVICE

    async def pick_service(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
        sid = update.callback_query.data.split(":", 1)[1]
        if sid not in self.services:
            return await self.book_start(update, context)
        context.user_data["service"] = sid
        docs = [d for d in self.c["doctors"] if sid in d["services"]]
        if len(docs) == 1:
            context.user_data["doctor"] = docs[0]["id"]
            context.user_data["skipped_doctor"] = True
            return await self.ask_day(update, context)
        lang = self.lang(update)
        rows = [[Btn(f"{text(d['name'], lang)} · {text(d['role'], lang)}", callback_data=f"doc:{d['id']}")] for d in docs]
        rows.append([Btn(self.t(lang, "back"), callback_data="back")])
        await self.show(update, self.t(lang, "choose_doctor"), InlineKeyboardMarkup(rows))
        return DOCTOR

    async def pick_doctor(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
        did = update.callback_query.data.split(":", 1)[1]
        if did not in self.doctors or context.user_data.get("service") not in self.doctors[did]["services"]:
            return await self.book_start(update, context)
        context.user_data["doctor"] = did
        context.user_data["skipped_doctor"] = False
        return await self.ask_day(update, context)

    async def ask_day(self, update: Update, context: ContextTypes.DEFAULT_TYPE, note: str | None = None) -> int:
        lang = self.lang(update)
        days = bookable_days(self.c, self.now().date())
        buttons = [Btn(self.tr.date(lang, d), callback_data=f"day:{d.isoformat()}") for d in days]
        rows = [buttons[i:i + 3] for i in range(0, len(buttons), 3)]
        rows.append([Btn(self.t(lang, "back"), callback_data="back")])
        body = (note + "\n\n" if note else "") + self.t(lang, "choose_date")
        await self.show(update, body, InlineKeyboardMarkup(rows))
        return DAY

    async def pick_day(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
        try:
            day = date.fromisoformat(update.callback_query.data.split(":", 1)[1])
        except ValueError:
            return await self.ask_day(update, context)
        context.user_data["day"] = day.isoformat()
        return await self.ask_time(update, context, day)

    async def ask_time(self, update: Update, context: ContextTypes.DEFAULT_TYPE, day: date, note: str | None = None) -> int:
        lang = self.lang(update)
        svc = self.services[context.user_data["service"]]
        starts = free_starts(self.c, day, svc["duration"], self.db.busy(context.user_data["doctor"], day), self.now())
        if not starts:
            return await self.ask_day(update, context, note=self.t(lang, "no_slots"))
        buttons = [Btn(s.strftime("%H:%M"), callback_data=f"time:{s.strftime('%H:%M')}") for s in starts]
        rows = [buttons[i:i + 4] for i in range(0, len(buttons), 4)]
        rows.append([Btn(self.t(lang, "back"), callback_data="back")])
        body = (note + "\n\n" if note else "") + self.t(lang, "choose_time", date=self.tr.date(lang, day))
        await self.show(update, body, InlineKeyboardMarkup(rows))
        return TIME

    async def pick_time(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
        hm = update.callback_query.data.split(":", 1)[1]
        if not re.match(r"^\d\d:\d\d$", hm):
            return await self.ask_time(update, context, date.fromisoformat(context.user_data["day"]))
        context.user_data["time"] = hm
        lang = self.lang(update)
        await self.show(update, self.t(lang, "enter_name"))
        return NAME

    async def got_name(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
        lang = self.lang(update)
        name = " ".join(update.message.text.split())[:60]
        if len(name) < 2:
            await update.message.reply_text(self.t(lang, "enter_name"))
            return NAME
        context.user_data["name"] = name
        kb = ReplyKeyboardMarkup([[KeyboardButton(self.t(lang, "share_phone"), request_contact=True)]],
                                 resize_keyboard=True, one_time_keyboard=True)
        await update.message.reply_text(self.t(lang, "enter_phone"), reply_markup=kb)
        return PHONE

    async def got_phone(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
        lang = self.lang(update)
        raw = update.message.contact.phone_number if update.message.contact else update.message.text
        phone = self.clean_phone(raw or "")
        if not phone:
            await update.message.reply_text(self.t(lang, "invalid_phone"))
            return PHONE
        context.user_data["phone"] = phone
        tmp = await update.message.reply_text("✓", reply_markup=ReplyKeyboardRemove())
        try:
            await tmp.delete()
        except Exception:
            pass
        return await self.show_summary(update, context)

    async def show_summary(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
        lang = self.lang(update)
        ud = context.user_data
        svc, doc = self.services[ud["service"]], self.doctors[ud["doctor"]]
        day = date.fromisoformat(ud["day"])
        body = self.t(lang, "summary", service=html.escape(text(svc["name"], lang)), doctor=html.escape(text(doc["name"], lang)),
                      date=self.tr.date(lang, day), time=ud["time"], name=html.escape(ud["name"]),
                      phone=html.escape(ud["phone"]), price=self.price(lang, svc))
        markup = InlineKeyboardMarkup([[Btn(self.t(lang, "confirm"), callback_data="confirm"),
                                        Btn(self.t(lang, "cancel"), callback_data="abort")]])
        await update.effective_chat.send_message(body, parse_mode=ParseMode.HTML, reply_markup=markup)
        return CONFIRM

    async def confirm(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
        lang = self.lang(update)
        ud = context.user_data
        if not all(k in ud for k in ("service", "doctor", "day", "time", "name", "phone")):
            return await self.menu(update, context)
        svc = self.services[ud["service"]]
        day = date.fromisoformat(ud["day"])
        h, m = map(int, ud["time"].split(":"))
        start = datetime(day.year, day.month, day.day, h, m)
        # re-check against current availability (time may have passed or been taken)
        free = free_starts(self.c, day, svc["duration"], self.db.busy(ud["doctor"], day), self.now())
        appt_id = None
        if start in free:
            appt_id = self.db.book(user_id=update.effective_user.id, chat_id=update.effective_chat.id, lang=lang,
                                   service_id=ud["service"], doctor_id=ud["doctor"], start=start,
                                   end=start + timedelta(minutes=svc["duration"]), name=ud["name"], phone=ud["phone"], now=self.now())
        if appt_id is None:
            return await self.ask_time(update, context, day, note=self.t(lang, "slot_taken"))
        f = dict(service=html.escape(text(svc["name"], lang)), doctor=html.escape(text(self.doctors[ud["doctor"]]["name"], lang)),
                 date=self.tr.date(lang, day), time=ud["time"])
        await self.show(update, self.t(lang, "booked", **f), self.back_to_menu(lang))
        owner_lang = self.c.get("owner_language", self.tr.default)
        await self.notify_owner(context, "owner_new", service=html.escape(text(svc["name"], owner_lang)),
                                doctor=html.escape(text(self.doctors[ud["doctor"]]["name"], owner_lang)),
                                date=self.tr.date(owner_lang, day), time=ud["time"],
                                name=html.escape(ud["name"]), phone=html.escape(ud["phone"]))
        context.user_data.clear()
        return ConversationHandler.END

    async def abort(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
        lang = self.lang(update)
        context.user_data.clear()
        if update.message:
            await update.message.reply_text(self.t(lang, "booking_cancelled"), reply_markup=ReplyKeyboardRemove())
            await update.message.reply_text(self.welcome_text(lang), parse_mode=ParseMode.HTML, reply_markup=self.menu_markup(lang))
        else:
            await self.show(update, self.t(lang, "booking_cancelled"), self.back_to_menu(lang))
        return ConversationHandler.END

    async def back(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
        """Go one step back in the booking flow."""
        ud = context.user_data
        if "time" in ud or "day" in ud:  # from time list -> day list
            ud.pop("time", None); ud.pop("day", None)
            return await self.ask_day(update, context)
        if "doctor" in ud and not ud.get("skipped_doctor"):
            ud.pop("doctor", None)
            update.callback_query.data = f"svc:{ud['service']}"
            return await self.pick_service(update, context)
        return await self.book_start(update, context)

    async def text_only(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        await update.effective_message.reply_text(self.t(self.lang(update), "text_only"))

    # ---------- urgent call-back ----------
    async def emergency(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        lang = self.lang(update)
        markup = InlineKeyboardMarkup([[Btn(self.t(lang, "call_me"), callback_data="callme")],
                                       [Btn(self.t(lang, "main_menu"), callback_data="menu")]])
        await self.show(update, self.t(lang, "emergency", phone=html.escape(self.c.get("phone", ""))), markup)

    async def callme_start(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
        lang = self.lang(update)
        await update.callback_query.answer()
        kb = ReplyKeyboardMarkup([[KeyboardButton(self.t(lang, "share_phone"), request_contact=True)]],
                                 resize_keyboard=True, one_time_keyboard=True)
        await update.effective_chat.send_message(self.t(lang, "emergency_phone"), reply_markup=kb)
        return EMERGENCY_PHONE

    async def callme_phone(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
        lang = self.lang(update)
        raw = update.message.contact.phone_number if update.message.contact else update.message.text
        phone = self.clean_phone(raw or "")
        if not phone:
            await update.message.reply_text(self.t(lang, "invalid_phone"))
            return EMERGENCY_PHONE
        await update.message.reply_text(self.t(lang, "emergency_sent"), reply_markup=ReplyKeyboardRemove())
        await update.effective_chat.send_message(self.welcome_text(lang), parse_mode=ParseMode.HTML, reply_markup=self.menu_markup(lang))
        await self.notify_owner(context, "owner_urgent", name=html.escape(update.effective_user.full_name), phone=html.escape(phone))
        return ConversationHandler.END

    # ---------- clinic commands ----------
    async def day_report(self, update: Update, context: ContextTypes.DEFAULT_TYPE, offset: int) -> None:
        lang = self.c.get("owner_language", self.tr.default)
        if not self.owner or update.effective_chat.id != self.owner:
            await update.message.reply_text(self.t(self.lang(update), "not_owner"))
            return
        day = self.now().date() + timedelta(days=offset)
        rows = self.db.day_schedule(day)
        d = self.tr.date(lang, day)
        if not rows:
            await update.message.reply_text(self.t(lang, "owner_day_none", date=d), parse_mode=ParseMode.HTML)
            return
        lines = [self.t(lang, "owner_day_header", date=d)] + [self.t(lang, "owner_day_item", **self.appt_fields(lang, r)) for r in rows]
        await update.message.reply_text("\n".join(lines), parse_mode=ParseMode.HTML)

    async def today(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        await self.day_report(update, context, 0)

    async def tomorrow(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        await self.day_report(update, context, 1)

    # ---------- reminders ----------
    async def send_reminders(self, context: ContextTypes.DEFAULT_TYPE) -> None:
        for row, h in self.db.due_reminders(self.now(), self.c["booking"].get("reminder_hours", [])):
            lang = row["lang"]
            f = self.appt_fields(lang, row)
            try:
                await context.bot.send_message(row["chat_id"], self.t(lang, "reminder", clinic=html.escape(self.c["name"]),
                                               date=f["date"], time=f["time"], service=f["service"]), parse_mode=ParseMode.HTML)
            except Exception as e:
                log.warning("Reminder %s failed: %s", row["id"], e)
            self.db.mark_reminded(row["id"], h)

    # ---------- wiring ----------
    def register(self, app: Application) -> None:
        cq = CallbackQueryHandler
        text_in = filters.TEXT & ~filters.COMMAND
        not_text = ~filters.TEXT & ~filters.CONTACT & ~filters.COMMAND
        booking = ConversationHandler(
            entry_points=[cq(self.book_start, pattern=r"^book$"), CommandHandler("book", self.book_start),
                          CommandHandler("start", self.book_start, filters=filters.Regex(r"^/start\s+book"))],
            states={
                SERVICE: [cq(self.pick_service, pattern=r"^svc:")],
                DOCTOR: [cq(self.pick_doctor, pattern=r"^doc:"), cq(self.back, pattern=r"^back$")],
                DAY: [cq(self.pick_day, pattern=r"^day:"), cq(self.back, pattern=r"^back$")],
                TIME: [cq(self.pick_time, pattern=r"^time:"), cq(self.back, pattern=r"^back$")],
                NAME: [MessageHandler(text_in, self.got_name), MessageHandler(not_text, self.text_only)],
                PHONE: [MessageHandler(filters.CONTACT | text_in, self.got_phone), MessageHandler(not_text, self.text_only)],
                CONFIRM: [cq(self.confirm, pattern=r"^confirm$"), cq(self.abort, pattern=r"^abort$")],
            },
            fallbacks=[CommandHandler("cancel", self.abort), CommandHandler("start", self.start), cq(self.menu, pattern=r"^menu$"),
                       cq(self.book_start, pattern=r"^book$")],
            allow_reentry=True, name="booking",
        )
        urgent = ConversationHandler(
            entry_points=[cq(self.callme_start, pattern=r"^callme$")],
            states={EMERGENCY_PHONE: [MessageHandler(filters.CONTACT | text_in, self.callme_phone), MessageHandler(not_text, self.text_only)]},
            fallbacks=[CommandHandler("cancel", self.abort), CommandHandler("start", self.start), cq(self.menu, pattern=r"^menu$")],
            allow_reentry=True, name="urgent",
        )
        app.add_handler(booking)
        app.add_handler(urgent)
        app.add_handler(CommandHandler("start", self.start))
        app.add_handler(CommandHandler("help", self.help))
        app.add_handler(CommandHandler("language", self.ask_language))
        app.add_handler(CommandHandler("today", self.today))
        app.add_handler(CommandHandler("tomorrow", self.tomorrow))
        app.add_handler(cq(self.menu, pattern=r"^menu$"))
        app.add_handler(cq(self.ask_language, pattern=r"^lang$"))
        app.add_handler(cq(self.set_language, pattern=r"^lang:"))
        app.add_handler(cq(self.services_info, pattern=r"^services$"))
        app.add_handler(cq(self.hours_info, pattern=r"^hours$"))
        app.add_handler(cq(self.my_appointments, pattern=r"^my$"))
        app.add_handler(cq(self.cancel_appointment, pattern=r"^cxl:\d+$"))
        app.add_handler(cq(self.emergency, pattern=r"^emergency$"))
        app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, self.help))
        if app.job_queue:
            app.job_queue.run_repeating(self.send_reminders, interval=60, first=10)
        else:
            log.warning("JobQueue not available: install python-telegram-bot[job-queue] for reminders")
