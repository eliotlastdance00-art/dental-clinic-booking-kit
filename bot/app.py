"""Telegram handlers.

One bot per doctor.
Patients: language, smart booking (earliest free time, symptom helper), services, hours,
my appointments, waiting list, attendance confirmation, feedback, urgent call-back.
Doctor: instant alerts, /today /tomorrow, /block /unblock /blocks, /stats, /export, morning summary.
Background jobs: reminders, feedback requests, recall messages."""
from __future__ import annotations

import html
import logging
import re
import warnings
from datetime import date, datetime, time as dtime, timedelta
from zoneinfo import ZoneInfo

from telegram import (InlineKeyboardButton as Btn, InlineKeyboardMarkup, InputFile, KeyboardButton,
                      ReplyKeyboardMarkup, ReplyKeyboardRemove, Update)
from telegram.constants import ParseMode
from telegram.ext import (Application, CallbackQueryHandler, CommandHandler, ContextTypes,
                          ConversationHandler, MessageHandler, filters)
from telegram.warnings import PTBUserWarning

from . import stats as stats_mod
from .config import DAYS, text
from .i18n import Translator
from .money import fmt, price_text
from .slots import bookable_days, earliest_slot, free_times
from .storage import FMT, Storage

warnings.filterwarnings("ignore", category=PTBUserWarning)  # per_message notice for mixed handlers
log = logging.getLogger("dental-bot")

SERVICE, WHEN, DAY, TIME, NAME, PHONE, CONFIRM = range(7)
EMERGENCY_PHONE = 20


class ClinicBot:
    def __init__(self, clinic: dict, storage: Storage, owner_chat_id: int | None):
        self.c = clinic
        self.db = storage
        self.owner = owner_chat_id
        self.tr = Translator(clinic["languages"], clinic["default_language"])
        self.tz = ZoneInfo(clinic["timezone"])
        self.services = {s["id"]: s for s in clinic["services"]}
        self.symptoms = {s["id"]: s for s in clinic.get("symptoms", [])}
        self.owner_lang = clinic.get("owner_language", clinic["default_language"])

    # ================= helpers =================
    def now(self) -> datetime:
        return datetime.now(self.tz).replace(tzinfo=None, second=0, microsecond=0)

    def lang(self, update: Update) -> str:
        user = update.effective_user
        return self.db.get_lang(user.id) or self.tr.pick(user.language_code)

    def t(self, lang: str, key: str, **kw) -> str:
        return self.tr.t(lang, key, **kw)

    def price(self, lang: str, svc: dict, approx: bool = False) -> str:
        if svc["price"] == 0:
            return self.t(lang, "price_free")
        return price_text(svc["price"], self.c["currency"], approx=approx)

    def svc_name(self, sid: str, lang: str) -> str:
        return html.escape(text(self.services[sid]["name"], lang)) if sid in self.services else sid

    def doctor_name(self, lang: str) -> str:
        return html.escape(text(self.c["doctor"]["name"], lang))

    def doctor_title(self, lang: str) -> str:
        return html.escape(text(self.c["doctor"]["title"], lang))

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
        s = self.t(lang, "welcome", doctor=self.doctor_name(lang), title=self.doctor_title(lang))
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
            except Exception:  # message too old, not text, or identical content
                pass
        await update.effective_chat.send_message(body, parse_mode=ParseMode.HTML, reply_markup=markup)

    async def notify_owner(self, context: ContextTypes.DEFAULT_TYPE, key: str, **kw) -> None:
        if not self.owner:
            return
        try:
            await context.bot.send_message(self.owner, self.t(self.owner_lang, key, **kw), parse_mode=ParseMode.HTML)
        except Exception as e:  # never break the patient flow because of the owner chat
            log.warning("Owner notification failed: %s", e)

    def appt_fields(self, lang: str, row) -> dict:
        start = datetime.strptime(row["start"], FMT)
        return dict(service=self.svc_name(row["service_id"], lang), doctor=self.doctor_name(lang),
                    date=self.tr.date(lang, start.date()), time=start.strftime("%H:%M"),
                    name=html.escape(row["name"]), phone=html.escape(row["phone"]))

    @staticmethod
    def clean_phone(raw: str) -> str | None:
        s = raw.strip()
        digits = re.sub(r"\D", "", s)
        if not 7 <= len(digits) <= 15 or re.search(r"[^\d+\-\s().]", s):
            return None
        return ("+" if s.startswith("+") else "") + digits

    def free_list(self, service_id: str, day: date) -> list[datetime]:
        return free_times(self.c, day, service_id, self.db.busy, self.db.is_blocked, self.now())

    def is_owner(self, update: Update) -> bool:
        return bool(self.owner) and update.effective_chat.id == self.owner

    # ================= start / menu / language =================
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

    # ================= information =================
    async def services_info(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        lang = self.lang(update)
        lines = [self.t(lang, "services_header"), ""]
        for s in self.c["services"]:
            lines.append(self.t(lang, "service_line", name=html.escape(text(s["name"], lang)), price=self.price(lang, s, approx=True),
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

    # ================= my appointments =================
    async def my_appointments(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        lang = self.lang(update)
        rows = self.db.upcoming_for_user(update.effective_user.id, self.now())
        if not rows:
            await self.show(update, self.t(lang, "my_none"), self.back_to_menu(lang))
            return
        lines, buttons = [self.t(lang, "my_header")], []
        for r in rows:
            f = self.appt_fields(lang, r)
            lines.append(self.t(lang, "my_item", **f) + (" ✅" if r["confirmed"] else ""))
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
        await self.notify_owner(context, "owner_cancelled", **self.appt_fields(self.owner_lang, row))
        await self.offer_freed_slot(context, row)

    async def confirm_attendance(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        lang = self.lang(update)
        appt_id = int(update.callback_query.data.split(":", 1)[1])
        row = self.db.confirm_attendance(appt_id, update.effective_user.id, self.now())
        if not row:
            await self.my_appointments(update, context)
            return
        f = self.appt_fields(lang, row)
        await self.show(update, self.t(lang, "attendance_thanks", date=f["date"], time=f["time"]), self.back_to_menu(lang))

    # ================= waiting list =================
    async def offer_freed_slot(self, context: ContextTypes.DEFAULT_TYPE, row) -> None:
        """A booking was cancelled: tell everyone waiting for that day (first to book wins)."""
        day = datetime.strptime(row["start"], FMT).date()
        for wl in self.db.waiting_for(day):
            if not self.free_list(wl["service_id"], day):
                continue
            lang = wl["lang"]
            try:
                await context.bot.send_message(
                    wl["chat_id"], self.t(lang, "waitlist_offer", date=self.tr.date(lang, day), service=self.svc_name(wl["service_id"], lang)),
                    parse_mode=ParseMode.HTML,
                    reply_markup=InlineKeyboardMarkup([[Btn(self.t(lang, "waitlist_book"), callback_data=f"wlb:{wl['id']}")]]))
            except Exception as e:
                log.warning("Waitlist message %s failed: %s", wl["id"], e)
            self.db.mark_waitlist_notified(wl["id"])

    async def join_waitlist(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
        lang = self.lang(update)
        ud = context.user_data
        day = date.fromisoformat(ud["day"])
        added = self.db.add_waitlist(user_id=update.effective_user.id, chat_id=update.effective_chat.id, lang=lang,
                                     service_id=ud["service"], day=day, now=self.now())
        key = "waitlist_added" if added else "waitlist_exists"
        await self.show(update, self.t(lang, key, date=self.tr.date(lang, day)), self.back_to_menu(lang))
        context.user_data.clear()
        return ConversationHandler.END

    async def waitlist_book(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
        wl = self.db.get_waitlist(int(update.callback_query.data.split(":", 1)[1]))
        if not wl or wl["user_id"] != update.effective_user.id:
            return await self.book_start(update, context)
        context.user_data.clear()
        context.user_data.update(service=wl["service_id"], day=wl["day"])
        return await self.ask_time(update, context, date.fromisoformat(wl["day"]))

    # ================= booking conversation =================
    async def book_start(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
        context.user_data.clear()
        lang = self.lang(update)
        if self.db.get_lang(update.effective_user.id) is None:
            self.db.set_lang(update.effective_user.id, lang)
        # deep links: /start book_<service>  or button book_svc:<service>
        preset = None
        if update.message and update.message.text:
            m = re.match(r"^/start\s+book_([a-z0-9_-]+)", update.message.text)
            preset = m.group(1) if m else None
        elif update.callback_query and update.callback_query.data.startswith("book_svc:"):
            preset = update.callback_query.data.split(":", 1)[1]
        if preset in self.services:
            return await self.choose_service(update, context, preset)
        rows = [[Btn(f"{text(s['name'], lang)} · {self.price(lang, s)}", callback_data=f"svc:{s['id']}")] for s in self.c["services"]]
        if self.symptoms:
            rows.append([Btn(self.t(lang, "not_sure"), callback_data="symlist")])
        rows.append([Btn(self.t(lang, "main_menu"), callback_data="menu")])
        await self.show(update, self.t(lang, "choose_service"), InlineKeyboardMarkup(rows))
        return SERVICE

    async def symptom_list(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
        lang = self.lang(update)
        rows = [[Btn(text(s["label"], lang), callback_data=f"sym:{s['id']}")] for s in self.symptoms.values()]
        rows.append([Btn(self.t(lang, "back"), callback_data="book")])
        await self.show(update, self.t(lang, "choose_symptom"), InlineKeyboardMarkup(rows))
        return SERVICE

    async def symptom_pick(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
        lang = self.lang(update)
        sym = self.symptoms.get(update.callback_query.data.split(":", 1)[1])
        if not sym:
            return await self.symptom_list(update, context)
        lines = [self.t(lang, "suggested", symptom=html.escape(text(sym["label"], lang)))]
        if sym.get("urgent"):
            lines += ["", self.t(lang, "urgent_hint", phone=html.escape(self.c.get("phone", "")))]
        lines += ["", self.t(lang, "symptom_disclaimer")]
        rows = [[Btn(f"{text(self.services[s]['name'], lang)} · {self.price(lang, self.services[s])}", callback_data=f"svc:{s}")]
                for s in sym["services"] if s in self.services]
        if sym.get("urgent"):
            rows.append([Btn(self.t(lang, "call_me"), callback_data="callme")])
        rows.append([Btn(self.t(lang, "back"), callback_data="symlist")])
        await self.show(update, "\n".join(lines), InlineKeyboardMarkup(rows))
        return SERVICE

    async def pick_service(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
        sid = update.callback_query.data.split(":", 1)[1]
        if sid not in self.services:
            return await self.book_start(update, context)
        return await self.choose_service(update, context, sid)

    async def choose_service(self, update: Update, context: ContextTypes.DEFAULT_TYPE, sid: str) -> int:
        """When step: one tap for the earliest free time, or pick another day."""
        lang = self.lang(update)
        context.user_data.clear()
        context.user_data["service"] = sid
        rows = []
        early = earliest_slot(self.c, sid, self.db.busy, self.db.is_blocked, self.now())
        if early:
            rows.append([Btn(self.t(lang, "earliest_btn", date=self.tr.date(lang, early.date()), time=early.strftime("%H:%M")),
                             callback_data=f"early:{early.strftime(FMT)}")])
        rows.append([Btn(self.t(lang, "other_day"), callback_data="other")])
        rows.append([Btn(self.t(lang, "back"), callback_data="book")])
        body = self.t(lang, "when_title", service=self.svc_name(sid, lang)) if early else self.t(lang, "no_free_soon")
        await self.show(update, body, InlineKeyboardMarkup(rows))
        return WHEN

    async def pick_earliest(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
        stamp = update.callback_query.data.split(":", 1)[1]
        try:
            start = datetime.strptime(stamp, FMT)
        except ValueError:
            return await self.book_start(update, context)
        if "service" not in context.user_data:
            return await self.book_start(update, context)
        context.user_data.update(day=start.date().isoformat(), time=start.strftime("%H:%M"))
        return await self.ask_name(update, context)

    async def pick_other_day(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
        if "service" not in context.user_data:
            return await self.book_start(update, context)
        return await self.ask_day(update, context)

    async def ask_day(self, update: Update, context: ContextTypes.DEFAULT_TYPE, note: str | None = None,
                      waitlist: bool = False) -> int:
        lang = self.lang(update)
        ud = context.user_data
        days = [d for d in bookable_days(self.c, self.now().date()) if not self.db.is_blocked(d)]
        buttons = [Btn(self.tr.date(lang, d), callback_data=f"day:{d.isoformat()}") for d in days]
        rows = [buttons[i:i + 3] for i in range(0, len(buttons), 3)]
        if waitlist and self.c["booking"].get("waitlist", True):
            rows.insert(0, [Btn(self.t(lang, "waitlist_btn"), callback_data="wl")])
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
        ud = context.user_data
        free = self.free_list(ud["service"], day)
        if not free:
            return await self.ask_day(update, context, note=self.t(lang, "no_slots"), waitlist=True)
        buttons = [Btn(s.strftime("%H:%M"), callback_data=f"time:{s.strftime('%H:%M')}") for s in free]
        rows = [buttons[i:i + 4] for i in range(0, len(buttons), 4)]
        rows.append([Btn(self.t(lang, "back"), callback_data="back")])
        body = (note + "\n\n" if note else "") + self.t(lang, "choose_time", date=self.tr.date(lang, day))
        await self.show(update, body, InlineKeyboardMarkup(rows))
        return TIME

    async def pick_time(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
        hm = update.callback_query.data.split(":", 1)[1]
        if not re.match(r"^\d\d:\d\d$", hm) or "day" not in context.user_data:
            return await self.book_start(update, context)
        context.user_data["time"] = hm
        return await self.ask_name(update, context)

    async def ask_name(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
        await self.show(update, self.t(self.lang(update), "enter_name"))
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

    def resolve_slot(self, ud: dict) -> tuple[datetime, bool]:
        """Start time of the chosen slot, and whether it is still free right now."""
        day = date.fromisoformat(ud["day"])
        h, m = map(int, ud["time"].split(":"))
        start = datetime(day.year, day.month, day.day, h, m)
        return start, start in self.free_list(ud["service"], day)

    async def show_summary(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
        lang = self.lang(update)
        ud = context.user_data
        start, ok = self.resolve_slot(ud)
        if not ok:
            return await self.ask_time(update, context, start.date(), note=self.t(lang, "slot_taken"))
        svc = self.services[ud["service"]]
        body = self.t(lang, "summary", service=self.svc_name(svc["id"], lang), doctor=self.doctor_name(lang),
                      date=self.tr.date(lang, start.date()), time=ud["time"], name=html.escape(ud["name"]),
                      phone=html.escape(ud["phone"]), price=self.price(lang, svc, approx=True))
        markup = InlineKeyboardMarkup([[Btn(self.t(lang, "confirm"), callback_data="confirm"),
                                        Btn(self.t(lang, "cancel"), callback_data="abort")]])
        await update.effective_chat.send_message(body, parse_mode=ParseMode.HTML, reply_markup=markup)
        return CONFIRM

    async def confirm(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
        lang = self.lang(update)
        ud = context.user_data
        if not all(k in ud for k in ("service", "day", "time", "name", "phone")):
            return await self.menu(update, context)
        svc = self.services[ud["service"]]
        start, ok = self.resolve_slot(ud)   # re-check: time may have passed or been taken
        appt_id = None
        if ok:
            appt_id = self.db.book(user_id=update.effective_user.id, chat_id=update.effective_chat.id, lang=lang,
                                   service_id=svc["id"], start=start,
                                   end=start + timedelta(minutes=svc["duration"]), name=ud["name"], phone=ud["phone"], now=self.now())
        if appt_id is None:
            return await self.ask_time(update, context, start.date(), note=self.t(lang, "slot_taken"))
        await self.show(update, self.t(lang, "booked", service=self.svc_name(svc["id"], lang), doctor=self.doctor_name(lang),
                                       date=self.tr.date(lang, start.date()), time=ud["time"]), self.back_to_menu(lang))
        await self.notify_owner(context, "owner_new", **self.appt_fields(self.owner_lang, self.db.get(appt_id)))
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
        """One step back: times -> days -> earliest/other day -> services."""
        ud = context.user_data
        if "day" in ud:
            ud.pop("day", None); ud.pop("time", None)
            return await self.ask_day(update, context)
        if "service" in ud:
            return await self.choose_service(update, context, ud["service"])
        return await self.book_start(update, context)

    async def text_only(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        await update.effective_message.reply_text(self.t(self.lang(update), "text_only"))

    # ================= urgent call-back =================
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

    # ================= feedback =================
    async def feedback(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        lang = self.lang(update)
        _, appt_id, score = update.callback_query.data.split(":")
        score = max(1, min(5, int(score)))
        row = self.db.set_rating(int(appt_id), update.effective_user.id, score)
        if not row:
            await self.show(update, self.t(lang, "feedback_done"))
            return
        if score >= 4:
            body, markup = self.t(lang, "feedback_thanks_high"), None
            url = self.c.get("feedback", {}).get("review_url")
            if url:
                body += "\n\n" + self.t(lang, "feedback_review")
                markup = InlineKeyboardMarkup([[Btn(self.t(lang, "review_btn"), url=url)]])
            await self.show(update, body, markup)
        else:
            await self.show(update, self.t(lang, "feedback_thanks_low"))
            await self.notify_owner(context, "owner_low_rating", rating=score, **self.appt_fields(self.owner_lang, row))

    # ================= clinic commands =================
    async def day_report(self, update: Update, context: ContextTypes.DEFAULT_TYPE, offset: int) -> None:
        if not self.is_owner(update):
            await update.message.reply_text(self.t(self.lang(update), "not_owner"))
            return
        await update.message.reply_text(self.day_text(self.now().date() + timedelta(days=offset)), parse_mode=ParseMode.HTML)

    def day_text(self, day: date) -> str:
        lang = self.owner_lang
        rows = self.db.day_schedule(day)
        d = self.tr.date(lang, day)
        if not rows:
            return self.t(lang, "owner_day_none", date=d)
        return "\n".join([self.t(lang, "owner_day_header", date=d)] +
                         [self.t(lang, "owner_day_item", status="✅" if r["confirmed"] else "❔", **self.appt_fields(lang, r)) for r in rows])

    async def today(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        await self.day_report(update, context, 0)

    async def tomorrow(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        await self.day_report(update, context, 1)

    async def block_cmd(self, update: Update, context: ContextTypes.DEFAULT_TYPE, unblock: bool = False) -> None:
        """/block YYYY-MM-DD closes a day (vacation, conference, sick day); /unblock opens it again."""
        lang = self.owner_lang
        if not self.is_owner(update):
            await update.message.reply_text(self.t(self.lang(update), "not_owner"))
            return
        try:
            day = date.fromisoformat(context.args[0]) if context.args else None
        except ValueError:
            day = None
        if day is None:
            await update.message.reply_text(self.t(lang, "block_usage"))
            return
        d = self.tr.date(lang, day)
        if unblock:
            ok = self.db.remove_block(day)
            await update.message.reply_text(self.t(lang, "unblock_done" if ok else "unblock_missing", date=d), parse_mode=ParseMode.HTML)
            return
        ok = self.db.add_block(day, self.now())
        key = "block_done" if ok else "block_exists"
        await update.message.reply_text(self.t(lang, key, date=d, count=self.db.count_on(day)), parse_mode=ParseMode.HTML)

    async def unblock_cmd(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        await self.block_cmd(update, context, unblock=True)

    async def blocks_cmd(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        lang = self.owner_lang
        if not self.is_owner(update):
            await update.message.reply_text(self.t(self.lang(update), "not_owner"))
            return
        rows = self.db.blocks_from(self.now().date())
        if not rows:
            await update.message.reply_text(self.t(lang, "blocks_none"))
            return
        lines = [self.t(lang, "blocks_header")] + [f"• {self.tr.date(lang, date.fromisoformat(r['day']))}" for r in rows]
        await update.message.reply_text("\n".join(lines), parse_mode=ParseMode.HTML)

    def stats_text(self, days: int) -> str:
        lang = self.owner_lang
        now = self.now()
        rows = self.db.appointments_between(now - timedelta(days=days), now + timedelta(days=self.c["booking"]["days_ahead"] + 1))
        s = stats_mod.compute(rows, self.c, now)
        base = self.c["currency"]["base"]
        none = self.t(lang, "none")
        top = ", ".join(f"{text(self.services[sid]['name'], lang)} ({n})" for sid, n in s["top_services"] if sid in self.services) or none
        return self.t(lang, "stats", days=days, booked=s["booked"], cancelled=s["cancelled"], cancel_rate=s["cancel_rate"],
                      completed=s["completed"], upcoming=s["upcoming"], confirmed_rate=s["confirmed_rate"],
                      revenue=fmt(s["revenue"], base), pipeline=fmt(s["pipeline"], base), top=html.escape(top),
                      weekday=self.tr.weekday(lang, s["busiest_weekday"]) if s["busiest_weekday"] is not None else none,
                      rating=f"{s['avg_rating']} ({s['ratings']})" if s["avg_rating"] is not None else none)

    async def stats_cmd(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        if not self.is_owner(update):
            await update.message.reply_text(self.t(self.lang(update), "not_owner"))
            return
        days = int(context.args[0]) if context.args and context.args[0].isdigit() else 30
        await update.message.reply_text(self.stats_text(max(1, min(days, 365))), parse_mode=ParseMode.HTML)

    async def export_cmd(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        if not self.is_owner(update):
            await update.message.reply_text(self.t(self.lang(update), "not_owner"))
            return
        rows = self.db.all_appointments()
        await update.message.reply_document(InputFile(stats_mod.to_csv(rows), filename=f"appointments-{self.now():%Y%m%d}.csv"),
                                            caption=self.t(self.owner_lang, "export_caption", count=len(rows)))

    # ================= background jobs =================
    async def tick(self, context: ContextTypes.DEFAULT_TYPE) -> None:
        """Runs every minute: reminders (with attendance buttons), feedback requests, recall messages."""
        now = self.now()
        confirm_h = self.c["booking"].get("confirm_reminder_hours")
        for row, h in self.db.due_reminders(now, self.c["booking"].get("reminder_hours", [])):
            lang = row["lang"]
            f = self.appt_fields(lang, row)
            args = dict(doctor=f["doctor"], date=f["date"], time=f["time"], service=f["service"])
            markup = None
            if confirm_h and h == confirm_h and not row["confirmed"]:
                body = self.t(lang, "reminder_confirm", **args)
                markup = InlineKeyboardMarkup([[Btn(self.t(lang, "will_come"), callback_data=f"att:{row['id']}"),
                                                Btn(self.t(lang, "cancel"), callback_data=f"cxl:{row['id']}")]])
            else:
                body = self.t(lang, "reminder", **args)
            await self._send(context, row["chat_id"], body, markup)
            self.db.mark_reminded(row["id"], h)

        fb = self.c.get("feedback", {})
        if fb.get("enabled"):
            for row in self.db.due_feedback(now, fb.get("delay_hours", 2)):
                lang = row["lang"]
                stars = InlineKeyboardMarkup([[Btn("⭐" * n if n <= 3 else f"{n}⭐", callback_data=f"fb:{row['id']}:{n}") for n in range(1, 6)]])
                await self._send(context, row["chat_id"], self.t(lang, "feedback_ask", doctor=self.doctor_name(lang)), stars)
                self.db.mark_feedback_sent(row["id"])

        recall = {s["id"]: s["recall_months"] for s in self.c["services"] if s.get("recall_months")}
        for row in self.db.due_recalls(now, recall):
            lang = row["lang"]
            markup = InlineKeyboardMarkup([[Btn(self.t(lang, "recall_btn"), callback_data=f"book_svc:{row['service_id']}")]])
            await self._send(context, row["chat_id"], self.t(lang, "recall", months=recall[row["service_id"]],
                                                              service=self.svc_name(row["service_id"], lang)), markup)
            self.db.mark_recall_sent(row["id"])

    async def morning_summary(self, context: ContextTypes.DEFAULT_TYPE) -> None:
        if self.owner:
            await self._send(context, self.owner, self.t(self.owner_lang, "owner_morning") + "\n\n" + self.day_text(self.now().date()))

    async def _send(self, context, chat_id: int, body: str, markup=None) -> None:
        try:
            await context.bot.send_message(chat_id, body, parse_mode=ParseMode.HTML, reply_markup=markup)
        except Exception as e:
            log.warning("Message to %s failed: %s", chat_id, e)

    # ================= wiring =================
    def register(self, app: Application) -> None:
        cq = CallbackQueryHandler
        text_in = filters.TEXT & ~filters.COMMAND
        not_text = ~filters.TEXT & ~filters.CONTACT & ~filters.COMMAND
        back = cq(self.back, pattern=r"^back$")
        booking = ConversationHandler(
            entry_points=[cq(self.book_start, pattern=r"^book$"), cq(self.book_start, pattern=r"^book_svc:"),
                          cq(self.waitlist_book, pattern=r"^wlb:\d+$"), CommandHandler("book", self.book_start),
                          CommandHandler("start", self.book_start, filters=filters.Regex(r"^/start\s+book"))],
            states={
                SERVICE: [cq(self.pick_service, pattern=r"^svc:"), cq(self.symptom_list, pattern=r"^symlist$"),
                          cq(self.symptom_pick, pattern=r"^sym:")],
                WHEN: [cq(self.pick_earliest, pattern=r"^early:"), cq(self.pick_other_day, pattern=r"^other$")],
                DAY: [cq(self.pick_day, pattern=r"^day:"), cq(self.join_waitlist, pattern=r"^wl$"), back],
                TIME: [cq(self.pick_time, pattern=r"^time:"), back],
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
        app.add_handler(urgent)   # before booking, so the urgent button inside the symptom helper works
        app.add_handler(booking)
        for name, fn in [("start", self.start), ("help", self.help), ("language", self.ask_language), ("today", self.today),
                         ("tomorrow", self.tomorrow), ("block", self.block_cmd), ("unblock", self.unblock_cmd),
                         ("blocks", self.blocks_cmd), ("stats", self.stats_cmd), ("export", self.export_cmd)]:
            app.add_handler(CommandHandler(name, fn))
        for pattern, fn in [(r"^menu$", self.menu), (r"^lang$", self.ask_language), (r"^lang:", self.set_language),
                            (r"^services$", self.services_info), (r"^hours$", self.hours_info), (r"^my$", self.my_appointments),
                            (r"^cxl:\d+$", self.cancel_appointment), (r"^att:\d+$", self.confirm_attendance),
                            (r"^fb:\d+:[1-5]$", self.feedback), (r"^emergency$", self.emergency)]:
            app.add_handler(cq(fn, pattern=pattern))
        app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, self.help))
        if app.job_queue:
            app.job_queue.run_repeating(self.tick, interval=60, first=10)
            hm = self.c["booking"].get("daily_summary_time")
            if hm and self.owner:
                h, m = map(int, hm.split(":"))
                app.job_queue.run_daily(self.morning_summary, time=dtime(h, m, tzinfo=self.tz))
        else:
            log.warning("JobQueue not available: install python-telegram-bot[job-queue] for reminders")
