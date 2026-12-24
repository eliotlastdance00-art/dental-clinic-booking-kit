"""The booking assistant, independent of any messenger.

Channel adapters turn what a patient does into an `Incoming` and send back the `Reply` objects of the returned `Turn`.
Conversation state lives in the database (per patient), so the same flow works on Telegram, the website chat or
WhatsApp, and survives restarts.

Patients: language, booking (earliest free time, symptom helper), services, hours, my appointments, waiting list,
attendance confirmation, feedback, urgent call-back.
Doctor (owner chats): alerts, /today /tomorrow, /block /unblock /blocks, /stats, /export, morning summary.
Background: reminders, feedback requests, recall messages (`tick`)."""
from __future__ import annotations

import html
import logging
import re
from dataclasses import dataclass, field
from typing import Callable
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

from .. import closing, stats as stats_mod
from .. import usage
from ..config import DAYS, text
from ..i18n import Translator
from ..money import fmt, price_text
from ..slots import bookable_days, breaks_for, free_times, is_closed, opening_window
from ..storage import FMT, BookingLimit, Storage
from .messages import Button, Incoming, Outbound, Reply, Turn
from .plans import GRACE_DAYS, NOTICE_DAYS, enabled, plan_state, web_chat_settings

log = logging.getLogger("dental-bot")

# Booking limits (config "booking" can change them). A family can book several visits; one patient cannot fill the
# calendar. Per address: many patients can share one IP (office, mobile network), so that limit is generous.
LIMIT_DEFAULTS = {"max_open_per_patient": 3, "max_open_per_phone": 3, "max_per_address_day": 20}

BOOKING_STEPS = ("day", "time", "name", "phone", "confirm")   # a session in one of these with a service = a booking under way
MESSAGE_LIMIT = 4000   # Telegram takes up to 4096 characters; long lists of requests are sent in parts below this
MOVES_MAX = 5           # per booking: each move is a message to the doctor, and website visitors are strangers
REQUEST_DEFAULTS = {"abandoned_after_minutes": 60, "keep_days": 30, "answer_minutes": 10, "chat_minutes": 30}


@dataclass
class _Ctx:
    inc: Incoming
    lang: str
    state: dict
    turn: Turn = field(default_factory=Turn)

    @property
    def key(self) -> str:
        return self.inc.user_key

    def say(self, body: str, buttons=None, **kw) -> None:
        self.turn.replies.append(Reply(body, buttons or [], **kw))


def _hm(hm: str, on: datetime) -> datetime:
    h, m = map(int, hm.split(":"))
    return on.replace(hour=h, minute=m, second=0, microsecond=0)


def _rows(buttons: list[Button], per_row: int) -> list[list[Button]]:
    return [buttons[i:i + per_row] for i in range(0, len(buttons), per_row)]


class Engine:
    def __init__(self, clinic: dict, storage: Storage, owners: list[tuple[str, str]] | None = None,
                 admin_link: "Callable[[], str | None] | None" = None):
        self.db = storage
        self.owners = [(ch, str(chat)) for ch, chat in (owners or [])]
        self.presence: dict[str, Callable[[str], bool]] = {}   # channel -> "is this chat open now?" (set by adapters)
        self.admin_link = admin_link        # makes a one-time admin login URL; None when the panel is off
        self.claim = None                   # ClaimCode while the bot has no owner yet (first run)
        self.on_owner = None                # callback(channel, chat) to persist a newly claimed owner
        self.last_tick_at: datetime | None = None   # read by the health check
        self.reload(clinic)

    def reload(self, clinic: dict) -> None:
        """Use new settings (after the doctor saved them in the admin panel) without restarting."""
        self.c = clinic
        self.tr = Translator(clinic["languages"], clinic["default_language"])
        self.tz = ZoneInfo(clinic["timezone"])
        self.services = {s["id"]: s for s in clinic["services"]}
        self.symptoms = {s["id"]: s for s in clinic.get("symptoms", [])}
        self.owner_lang = clinic.get("owner_language", clinic["default_language"])
        self.campaigns = {x["code"]: x for x in clinic.get("campaigns", [])}

    # ================= helpers =================
    def now(self) -> datetime:
        return datetime.now(self.tz).replace(tzinfo=None, second=0, microsecond=0)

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

    def has(self, feature: str) -> bool:
        return enabled(self.c, feature)

    def is_owner(self, inc: Incoming) -> bool:
        return (inc.channel, inc.chat) in self.owners

    def menu_buttons(self, lang: str) -> list[list[Button]]:
        t = lambda k: self.t(lang, k)  # noqa: E731
        return [[Button(t("menu_book"), "book")],
                [Button(t("menu_services"), "services"), Button(t("menu_hours"), "hours")],
                [Button(t("menu_my"), "my")],
                [Button(t("menu_emergency"), "emergency"), Button(t("menu_language"), "lang")]]

    def back_to_menu(self, lang: str) -> list[list[Button]]:
        return [[Button(self.t(lang, "main_menu"), "menu")]]

    def welcome_text(self, lang: str, channel: str | None = None) -> str:
        """The greeting above the menu. On the website chat the doctor can write their own (admin panel → Chat)."""
        own = web_chat_settings(self.c)["greeting"].get(lang, "") if channel == "webchat" else ""
        s = html.escape(own) if own else self.t(lang, "welcome", doctor=self.doctor_name(lang), title=self.doctor_title(lang))
        if self.c.get("demo"):
            s += "\n\n" + self.t(lang, "demo_note")
        return s

    def appt_fields(self, lang: str, row) -> dict:
        start = datetime.strptime(row["start"], FMT)
        return dict(service=self.svc_name(row["service_id"], lang), doctor=self.doctor_name(lang),
                    date=self.tr.date(lang, start.date()), time=start.strftime("%H:%M"),
                    name=html.escape(row["name"]), phone=html.escape(row["phone"]))

    @staticmethod
    def clean_name(raw: str) -> str | None:
        name = " ".join(raw.split())[:60]
        return name if len(name) >= 2 else None

    @staticmethod
    def clean_phone(raw: str) -> str | None:
        s = raw.strip()
        digits = re.sub(r"\D", "", s)
        if not 7 <= len(digits) <= 15 or re.search(r"[^\d+\-\s().]", s):
            return None
        return ("+" if s.startswith("+") else "") + digits

    def free_list(self, service_id: str, day: date) -> list[datetime]:
        return free_times(self.c, day, service_id, self.db.busy, self.db.is_blocked, self.now())

    def free_for(self, st: dict, day: date) -> list[datetime]:
        """Free times in this conversation. A booking that is being moved does not stand in its own way, and the time it
        has now is not offered."""
        row = self.db.get(st["move"]) if "move" in st else None
        if not row:
            return self.free_list(st["service"], day)
        free = free_times(self.c, day, st["service"], lambda d: self.db.busy(d, besides=row["id"]), self.db.is_blocked, self.now())
        return [t for t in free if t != self.starts(row)]

    def limits(self) -> dict:
        b = self.c["booking"]
        get = lambda k: b.get(k, LIMIT_DEFAULTS[k])  # noqa: E731
        return {"patient": get("max_open_per_patient"), "phone": get("max_open_per_phone"), "origin_day": get("max_per_address_day")}

    def over_patient_limit(self, ctx: _Ctx) -> bool:
        return len(self.db.upcoming_for_user(ctx.key, self.now())) >= self.limits()["patient"]

    def say_limit(self, ctx: _Ctx) -> None:
        """Friendly refusal. Says nothing about other bookings with the same phone number."""
        ctx.state.clear()
        ctx.say(self.t(ctx.lang, "limit_reached", phone=html.escape(self.c.get("phone", ""))),
                [[Button(self.t(ctx.lang, "menu_my"), "my")], [Button(self.t(ctx.lang, "main_menu"), "menu")]])

    def to_owners(self, ctx: _Ctx | None, key: str, buttons: list[list[Button]] | None = None, **kw) -> list[Outbound]:
        out = [Outbound(ch, chat, Reply(self.t(self.owner_lang, key, **kw), buttons or [])) for ch, chat in self.owners]
        if ctx is not None:
            ctx.turn.pushes.extend(out)
        return out

    # ================= entry point =================
    def handle(self, inc: Incoming) -> Turn:
        lang = self.db.get_lang(inc.user_key) or self.tr.pick(inc.lang_hint)
        ctx = _Ctx(inc, lang, self.db.get_session(inc.user_key))
        if inc.campaign:
            self.note_campaign(ctx, inc.campaign)
        try:
            if inc.action:
                self._on_action(ctx, inc.action)
            elif inc.phone:
                self._on_phone(ctx, inc.phone)
            elif inc.text is not None:
                self._on_text(ctx, inc.text.strip())
        finally:
            if ctx.state:
                ctx.state.update(_ch=inc.channel, _chat=inc.chat, _lang=ctx.lang)
            self.db.save_session(inc.user_key, ctx.state, self.now())
        return ctx.turn

    def _on_text(self, ctx: _Ctx, s: str) -> None:
        if ctx.state.get("step") == "answer" and s and not s.startswith("/") and self.is_owner(ctx.inc):
            self.send_answer(ctx, s)
            return
        if s.startswith("/"):
            cmd, _, arg = s.partition(" ")
            cmd = cmd.split("@")[0].lower()   # "/today@MyBot" in groups
            self._on_command(ctx, cmd, arg.strip())
            return
        step = ctx.state.get("step")
        if step == "name":
            self.got_name(ctx, s)
        elif step in ("phone", "callme_phone", "q_phone"):
            self._on_phone(ctx, s)
        elif s and self.db.talk_for(ctx.key, self.now()):
            self.patient_says(ctx, s)
        elif s:
            self.free_text(ctx, s)
        else:
            ctx.say(self.t(ctx.lang, "help"), self.menu_buttons(ctx.lang))

    def _on_phone(self, ctx: _Ctx, raw: str) -> None:
        step = ctx.state.get("step")
        if step == "phone":
            self.got_phone(ctx, raw)
        elif step == "callme_phone":
            self.callme_phone(ctx, raw)
        elif step == "q_phone":
            self.question_phone(ctx, raw)
        else:
            ctx.say(self.t(ctx.lang, "help"), self.menu_buttons(ctx.lang))

    def _on_command(self, ctx: _Ctx, cmd: str, arg: str) -> None:
        owner_cmds = {"/today": lambda: self.day_report(ctx, 0), "/tomorrow": lambda: self.day_report(ctx, 1),
                      "/block": lambda: self.block_cmd(ctx, arg, unblock=False),
                      "/unblock": lambda: self.block_cmd(ctx, arg, unblock=True),
                      "/blocks": lambda: self.blocks_cmd(ctx), "/stats": lambda: self.stats_cmd(ctx, arg),
                      "/export": lambda: self.export_cmd(ctx), "/admin": lambda: self.admin_cmd(ctx),
                      "/drop": lambda: self.owner_cancel_ask(ctx, arg.lstrip("#")),
                      "/requests": lambda: self.requests_cmd(ctx)}
        plan_gated = {"/stats": "stats", "/export": "export"}
        if cmd in owner_cmds:
            if not self.is_owner(ctx.inc):
                ctx.say(self.t(ctx.lang, "not_owner"))
                return
            if cmd in plan_gated and not self.has(plan_gated[cmd]):
                ctx.say(self.t(self.owner_lang, "not_in_plan"))
                return
            owner_cmds[cmd]()
        elif cmd == "/claim":
            self.claim_owner(ctx, arg)
        elif cmd == "/start":
            arg, code = self.split_campaign(arg)
            if code:
                self.note_campaign(ctx, code)
            if arg.startswith("book"):
                self.book_start(ctx, arg[5:] if arg.startswith("book_") else None)
            elif code and self.campaigns[code].get("service"):
                self.book_start(ctx, self.campaigns[code]["service"])      # the ad opens its service straight away
            else:
                self.start(ctx)
        elif cmd == "/book":
            self.book_start(ctx)
        elif cmd == "/cancel":
            self.abort(ctx)
        elif cmd == "/language":
            self.ask_language(ctx)
        else:
            ctx.say(self.t(ctx.lang, "help"), self.menu_buttons(ctx.lang))

    def _on_action(self, ctx: _Ctx, a: str) -> None:
        head, _, rest = a.partition(":")
        simple = {"menu": self.menu, "lang": self.ask_language, "services": self.services_info, "hours": self.hours_info,
                  "my": self.my_appointments, "emergency": self.emergency, "book": self.book_start, "symlist": self.symptom_list,
                  "other": self.pick_other_day, "back": self.back, "wl": self.join_waitlist, "confirm": self.confirm,
                  "abort": self.abort, "callme": self.callme_start, "askq": self.ask_question, "ansx": self.answer_cancel}
        with_arg = {"lang": self.set_language, "book_svc": lambda c, x: self.book_start(c, x), "sym": self.symptom_pick,
                    "svc": self.pick_service, "early": self.pick_earliest, "day": self.pick_day, "time": self.pick_time,
                    "cxl": self.cancel_appointment, "mv": self.move_start, "mvok": self.move_confirm, "att": self.confirm_attendance, "fb": self.feedback, "wlb": self.waitlist_book,
                    "blk": self.close_day, "ocx": self.owner_cancel_ask, "ocxy": self.owner_cancel, "okeep": self.owner_keep,
                    "rq": self.request_done, "ans": self.answer_start, "endc": self.talk_close}
        if rest and head in with_arg:
            with_arg[head](ctx, rest)
        elif not rest and head in simple:
            simple[head](ctx)
        else:
            self.menu(ctx)

    # ================= start / menu / language =================
    # ================= ad campaigns =================
    def split_campaign(self, arg: str) -> tuple[str, str | None]:
        """"/start book_consult-c-spring" -> ("book_consult", "spring"); "c-spring" -> ("", "spring"). A code that is
        unknown or malformed is ignored and the rest of /start works as before."""
        if arg.startswith("c-"):
            rest, code = "", arg[2:]
        elif "-c-" in arg:
            rest, code = arg.rsplit("-c-", 1)
        else:
            return arg, None
        if code not in self.campaigns:
            return arg, None
        if rest and rest != "book" and not (rest.startswith("book_") and rest[5:] in self.services):
            return arg, None          # e.g. a service id that itself contains "-c-"
        return rest, code

    def note_campaign(self, ctx: _Ctx, code: str) -> None:
        if code in self.campaigns and not self.is_owner(ctx.inc):
            self.db.campaign_arrive(ctx.key, code, self.now())

    def start(self, ctx: _Ctx) -> None:
        ctx.state.clear()
        if self.db.get_lang(ctx.key) is None:
            self.ask_language(ctx)
        else:
            ctx.say(self.welcome_text(ctx.lang, ctx.inc.channel), self.menu_buttons(ctx.lang))

    def ask_language(self, ctx: _Ctx) -> None:
        rows = [[Button(self.tr.language_name(code), f"lang:{code}")] for code in self.c["languages"]]
        ctx.say(self.t(ctx.lang, "choose_language"), rows)

    def set_language(self, ctx: _Ctx, code: str) -> None:
        if code in self.c["languages"]:
            self.db.set_lang(ctx.key, code)
            ctx.lang = code
        ctx.say(self.welcome_text(ctx.lang, ctx.inc.channel), self.menu_buttons(ctx.lang))

    def menu(self, ctx: _Ctx) -> None:
        ctx.state.clear()
        ctx.say(self.welcome_text(ctx.lang, ctx.inc.channel), self.menu_buttons(ctx.lang))

    # ================= information =================
    def services_info(self, ctx: _Ctx) -> None:
        lang = ctx.lang
        lines = [self.t(lang, "services_header"), ""]
        for s in self.c["services"]:
            lines.append(self.t(lang, "service_line", name=html.escape(text(s["name"], lang)), price=self.price(lang, s, approx=True),
                                duration=s["duration"], description=html.escape(text(s["description"], lang))))
        ctx.say("\n".join(lines), [[Button(self.t(lang, "menu_book"), "book")], [Button(self.t(lang, "main_menu"), "menu")]])

    def hours_info(self, ctx: _Ctx) -> None:
        lang = ctx.lang
        lines = [self.t(lang, "hours_header")]
        for i, d in enumerate(DAYS):
            h = self.c["hours"][d]
            lines.append(f"{self.tr.weekday(lang, i)}: " + (f"{h[0]}–{h[1]}" if h else self.t(lang, "closed")))
        lines += ["", self.t(lang, "contact", address=html.escape(text(self.c.get("address", ""), lang)),
                             phone=html.escape(self.c.get("phone", "")))]
        ctx.say("\n".join(lines), self.back_to_menu(lang))

    # ================= my appointments =================
    def my_appointments(self, ctx: _Ctx) -> None:
        lang = ctx.lang
        rows = self.db.upcoming_for_user(ctx.key, self.now())
        if not rows:
            ctx.say(self.t(lang, "my_none"), self.back_to_menu(lang))
            return
        lines, buttons = [self.t(lang, "my_header")], []
        for r in rows:
            f = self.appt_fields(lang, r)
            lines.append(self.t(lang, "my_item", **f) + (" ✅" if r["confirmed"] else "\n" + self.t(lang, "my_closed") if self.called_off(r) else ""))
            if r["service_id"] in self.services:
                buttons.append([Button(self.t(lang, "move_appt", date=f["date"], time=f["time"]), f"mv:{r['id']}")])
            buttons.append([Button(self.t(lang, "cancel_appt", date=f["date"], time=f["time"]), f"cxl:{r['id']}")])
        buttons.append([Button(self.t(lang, "main_menu"), "menu")])
        ctx.say("\n".join(lines), buttons)

    def cancel_appointment(self, ctx: _Ctx, appt_id: str) -> None:
        row = self.db.cancel(int(appt_id), ctx.key, self.now()) if appt_id.isdigit() else None
        if not row:
            self.my_appointments(ctx)
            return
        f = self.appt_fields(ctx.lang, row)
        ctx.say(self.t(ctx.lang, "appt_cancelled", date=f["date"], time=f["time"]), self.back_to_menu(ctx.lang))
        self.to_owners(ctx, "owner_cancelled", **self.appt_fields(self.owner_lang, row))
        ctx.turn.pushes.extend(self.offer_freed_slot(row))

    def confirm_attendance(self, ctx: _Ctx, appt_id: str) -> None:
        old = self.db.get(int(appt_id)) if appt_id.isdigit() else None
        if old and old["user_key"] == ctx.key and old["status"] == "booked" and self.called_off(old):
            self.say_day_closed(ctx, old)       # the button is from before the day was closed
            return
        row = self.db.confirm_attendance(int(appt_id), ctx.key, self.now()) if appt_id.isdigit() else None
        if not row:
            self.my_appointments(ctx)
            return
        f = self.appt_fields(ctx.lang, row)
        ctx.say(self.t(ctx.lang, "attendance_thanks", date=f["date"], time=f["time"]), self.back_to_menu(ctx.lang))

    # ================= moving a booking =================
    # The same steps as a new booking, with the booking's id in the state ("move"). Its present time is kept until the
    # patient says yes to the new one; that button carries the booking and the time, so it does exactly what it says.
    def movable(self, appt_id: str, user_key: str):
        """A coming booking of this patient, for a service that still exists."""
        row = self.db.get(int(appt_id)) if appt_id.isdigit() else None
        return row if (row and row["user_key"] == user_key and row["status"] == "booked" and self.starts(row) > self.now()
                       and row["service_id"] in self.services) else None

    def move_limit(self, ctx: _Ctx, row) -> bool:
        if self.db.times_moved(row["id"]) < MOVES_MAX or self.called_off(row):
            return False
        ctx.state.clear()
        ctx.say(self.t(ctx.lang, "move_limit", phone=html.escape(self.c.get("phone", ""))), self.back_to_menu(ctx.lang))
        return True

    def move_start(self, ctx: _Ctx, appt_id: str) -> None:
        row = self.movable(appt_id, ctx.key)
        if not row:
            self.my_appointments(ctx)
        elif not self.move_limit(ctx, row):
            self.choose_service(ctx, row["service_id"], move=row["id"])

    def move_ask(self, ctx: _Ctx) -> None:
        """The last question: from when to when."""
        row = self.movable(str(ctx.state["move"]), ctx.key)
        if not row:
            ctx.state.clear()
            self.my_appointments(ctx)
            return
        start, ok = self.resolve_slot(ctx.state)
        if not ok:
            self.ask_time(ctx, start.date(), note=self.t(ctx.lang, "slot_taken"))
            return
        ctx.state["step"] = "confirm"
        other = Button(self.t(ctx.lang, "other_day"), "other") if self.called_off(row) else Button(self.t(ctx.lang, "move_keep"), "abort")
        ctx.say(self.t(ctx.lang, "move_ask", **self.old_and_new(ctx.lang, row, start)),
                [[Button(self.t(ctx.lang, "confirm"), f"mvok:{row['id']}:{start.strftime(FMT)}"), other]])

    def move_confirm(self, ctx: _Ctx, arg: str) -> None:
        appt_id, _, stamp = arg.partition(":")
        row = self.movable(appt_id, ctx.key)
        try:
            start = datetime.strptime(stamp, FMT)
        except ValueError:
            row = None
        if not row:
            self.my_appointments(ctx)
            return
        done = self.t(ctx.lang, "moved", service=self.svc_name(row["service_id"], ctx.lang), date=self.tr.date(ctx.lang, start.date()),
                      time=start.strftime("%H:%M"))
        if self.starts(row) == start:                            # pressed twice
            ctx.state.clear()
            ctx.say(done, self.back_to_menu(ctx.lang))
            return
        if self.move_limit(ctx, row):
            return
        ctx.state.clear()
        ctx.state.update(move=row["id"], service=row["service_id"], day=start.date().isoformat(), time=start.strftime("%H:%M"))
        end = start + timedelta(minutes=self.services[row["service_id"]]["duration"])
        if not (self.resolve_slot(ctx.state)[1] and self.db.move(row["id"], ctx.key, start, end, self.now(), self.c["booking"].get("reminder_hours", []))):
            self.ask_time(ctx, start.date(), note=self.t(ctx.lang, "slot_taken"))
            return
        ctx.state.clear()
        ctx.say(done, self.back_to_menu(ctx.lang))
        self.to_owners(ctx, "owner_moved", [[Button(self.t(self.owner_lang, "owner_cancel_button"), f"ocx:{row['id']}")]],
                       **self.old_and_new(self.owner_lang, row, start))
        ctx.turn.pushes.extend(self.offer_freed_slot(row))

    def old_and_new(self, lang: str, row, start: datetime) -> dict:
        return dict(self.appt_fields(lang, row), new_date=self.tr.date(lang, start.date()), new_time=start.strftime("%H:%M"))

    # ================= closed days that have bookings (bot/closing.py) =================
    def called_off(self, row) -> bool:
        """The patient was told that the doctor is not working on the day of this booking, and has not answered yet."""
        return (not row["confirmed"] and is_closed(self.c, self.starts(row).date(), self.db.is_blocked)
                and row["id"] in self.db.told())

    def day_closed(self, row, lang: str) -> Reply:
        """To the patient: this visit cannot take place, please choose another time."""
        f = self.appt_fields(lang, row)
        buttons = [[Button(self.t(lang, "move_btn"), f"mv:{row['id']}")]] if row["service_id"] in self.services else []
        return Reply(self.t(lang, "day_closed", date=f["date"], time=f["time"], service=f["service"], clinic=html.escape(self.c.get("phone", ""))),
                     buttons + [[Button(self.t(lang, "cancel"), f"cxl:{row['id']}")]])

    def say_day_closed(self, ctx: _Ctx, row) -> None:
        reply = self.day_closed(row, ctx.lang)
        ctx.say(reply.text, reply.buttons)

    def tell_closed(self, days: set[date]) -> list[Outbound]:
        """Tell the patients booked on these closed days who were not told yet. The booking stays until they answer."""
        now, out = self.now(), []
        with self.db.transaction():
            for case in closing.cases(self.c, self.db, now):
                if case.day in days and case.state == closing.NOT_TOLD:
                    row = case.row
                    self.db.tell(row, now, self.c["booking"].get("reminder_hours", []))
                    out.append(Outbound(row["channel"], row["chat_key"], self.day_closed(row, row["lang"]), until=self.starts(row), appt=row["id"]))
        return out

    # ================= waiting list =================
    def offer_freed_slot(self, row) -> list[Outbound]:
        """A booking was cancelled: tell everyone waiting for that day (first to book wins)."""
        start = self.starts(row)
        day, out = start.date(), []
        for wl in self.db.waiting_for(day):
            if not self.free_list(wl["service_id"], day):
                continue
            lang = wl["lang"]
            out.append(Outbound(wl["channel"], wl["chat_key"], Reply(
                self.t(lang, "waitlist_offer", date=self.tr.date(lang, day), service=self.svc_name(wl["service_id"], lang)),
                [[Button(self.t(lang, "waitlist_book"), f"wlb:{wl['id']}")]]), until=start))
            self.db.mark_waitlist_notified(wl["id"])
        return out

    def join_waitlist(self, ctx: _Ctx) -> None:
        st = ctx.state
        if "service" not in st or "day" not in st or not self.has("waitlist"):
            self.book_start(ctx)
            return
        day = date.fromisoformat(st["day"])
        added = self.db.add_waitlist(user_key=ctx.key, channel=ctx.inc.channel, chat_key=ctx.inc.chat, lang=ctx.lang,
                                     service_id=st["service"], day=day, now=self.now())
        ctx.say(self.t(ctx.lang, "waitlist_added" if added else "waitlist_exists", date=self.tr.date(ctx.lang, day)),
                self.back_to_menu(ctx.lang))
        ctx.state.clear()

    def waitlist_book(self, ctx: _Ctx, wl_id: str) -> None:
        wl = self.db.get_waitlist(int(wl_id)) if wl_id.isdigit() else None
        if not wl or wl["user_key"] != ctx.key or wl["service_id"] not in self.services:
            self.book_start(ctx)
            return
        ctx.state.clear()
        ctx.state.update(step="time", service=wl["service_id"], day=wl["day"])
        self.ask_time(ctx, date.fromisoformat(wl["day"]))

    # ================= booking =================
    def book_start(self, ctx: _Ctx, preset: str | None = None) -> None:
        ctx.state.clear()
        if self.db.get_lang(ctx.key) is None:
            self.db.set_lang(ctx.key, ctx.lang)
        if self.over_patient_limit(ctx):          # say it before the patient picks a time (checked again when saving)
            self.say_limit(ctx)
            return
        if preset in self.services:
            self.choose_service(ctx, preset)
            return
        lang = ctx.lang
        rows = [[Button(f"{text(s['name'], lang)} · {self.price(lang, s)}", f"svc:{s['id']}")] for s in self.c["services"]]
        if self.symptoms and self.has("symptom_helper"):
            rows.append([Button(self.t(lang, "not_sure"), "symlist")])
        rows.append([Button(self.t(lang, "main_menu"), "menu")])
        ctx.state["step"] = "service"
        ctx.say(self.t(lang, "choose_service"), rows)

    def symptom_list(self, ctx: _Ctx) -> None:
        if not self.has("symptom_helper"):
            self.book_start(ctx)
            return
        rows = [[Button(text(s["label"], ctx.lang), f"sym:{s['id']}")] for s in self.symptoms.values()]
        rows.append([Button(self.t(ctx.lang, "back"), "book")])
        ctx.state["step"] = "service"
        ctx.say(self.t(ctx.lang, "choose_symptom"), rows)

    def symptom_pick(self, ctx: _Ctx, sym_id: str) -> None:
        lang = ctx.lang
        sym = self.symptoms.get(sym_id)
        if not sym:
            self.symptom_list(ctx)
            return
        lines = [self.t(lang, "suggested", symptom=html.escape(text(sym["label"], lang)))]
        if sym.get("urgent"):
            lines += ["", self.t(lang, "urgent_hint", phone=html.escape(self.c.get("phone", "")))]
        lines += ["", self.t(lang, "symptom_disclaimer")]
        rows = [[Button(f"{text(self.services[s]['name'], lang)} · {self.price(lang, self.services[s])}", f"svc:{s}")]
                for s in sym["services"] if s in self.services]
        if sym.get("urgent"):
            rows.append([Button(self.t(lang, "call_me"), "callme")])
        rows.append([Button(self.t(lang, "back"), "symlist")])
        ctx.say("\n".join(lines), rows)

    def pick_service(self, ctx: _Ctx, sid: str) -> None:
        if sid not in self.services:
            self.book_start(ctx)
            return
        self.choose_service(ctx, sid)

    def choose_service(self, ctx: _Ctx, sid: str, move: int | None = None) -> None:
        """When step: one tap for the earliest free time, or pick another day. `move`: for this booking, not a new one."""
        lang = ctx.lang
        ctx.state.clear()
        ctx.state.update(step="when", service=sid, **({"move": move} if move else {}))
        rows = []
        early = next((t for d in bookable_days(self.c, self.now().date()) for t in self.free_for(ctx.state, d)), None)
        if early:
            rows.append([Button(self.t(lang, "earliest_btn", date=self.tr.date(lang, early.date()), time=early.strftime("%H:%M")),
                                f"early:{early.strftime(FMT)}")])
        rows.append([Button(self.t(lang, "other_day"), "other")])
        rows.append([Button(self.t(lang, "back"), "my" if move else "book")])
        if move:
            row = self.db.get(move)
            key = ("closed_" if self.called_off(row) else "move_") + ("when" if early else "none")
            body = self.t(lang, key, clinic=html.escape(self.c.get("phone", "")), **self.appt_fields(lang, row))
        else:
            body = self.t(lang, "when_title", service=self.svc_name(sid, lang)) if early else self.t(lang, "no_free_soon")
        ctx.say(body, rows)

    def pick_earliest(self, ctx: _Ctx, stamp: str) -> None:
        try:
            start = datetime.strptime(stamp, FMT)
        except ValueError:
            self.book_start(ctx)
            return
        if "service" not in ctx.state:
            self.book_start(ctx)
            return
        ctx.state.update(day=start.date().isoformat(), time=start.strftime("%H:%M"))
        self.got_time(ctx)

    def pick_other_day(self, ctx: _Ctx) -> None:
        if "service" not in ctx.state:
            self.book_start(ctx)
            return
        self.ask_day(ctx)

    def ask_day(self, ctx: _Ctx, note: str | None = None, waitlist: bool = False) -> None:
        lang = ctx.lang
        days = [d for d in bookable_days(self.c, self.now().date()) if not self.db.is_blocked(d)]
        rows = _rows([Button(self.tr.date(lang, d), f"day:{d.isoformat()}") for d in days], 3)
        if waitlist and self.c["booking"].get("waitlist", True) and self.has("waitlist") and "move" not in ctx.state:
            rows.insert(0, [Button(self.t(lang, "waitlist_btn"), "wl")])
        rows.append([Button(self.t(lang, "back"), "back")])
        ctx.state["step"] = "day"
        ctx.say((note + "\n\n" if note else "") + self.t(lang, "choose_date"), rows)

    def pick_day(self, ctx: _Ctx, iso: str) -> None:
        if "service" not in ctx.state:
            self.book_start(ctx)
            return
        try:
            day = date.fromisoformat(iso)
        except ValueError:
            self.ask_day(ctx)
            return
        ctx.state["day"] = day.isoformat()
        self.ask_time(ctx, day)

    def ask_time(self, ctx: _Ctx, day: date, note: str | None = None) -> None:
        lang = ctx.lang
        free = self.free_for(ctx.state, day)
        if not free:
            self.ask_day(ctx, note=self.t(lang, "no_slots"), waitlist=True)
            return
        rows = _rows([Button(s.strftime("%H:%M"), f"time:{s.strftime('%H:%M')}") for s in free], 4)
        rows.append([Button(self.t(lang, "back"), "back")])
        ctx.state["step"] = "time"
        ctx.say((note + "\n\n" if note else "") + self.t(lang, "choose_time", date=self.tr.date(lang, day)), rows)

    def pick_time(self, ctx: _Ctx, hm: str) -> None:
        if not re.match(r"^\d\d:\d\d$", hm) or "day" not in ctx.state or "service" not in ctx.state:
            self.book_start(ctx)
            return
        ctx.state["time"] = hm
        self.got_time(ctx)

    def got_time(self, ctx: _Ctx) -> None:
        if "move" in ctx.state:
            self.move_ask(ctx)
        else:
            self.ask_name(ctx)

    def ask_name(self, ctx: _Ctx) -> None:
        ctx.state["step"] = "name"
        ctx.say(self.t(ctx.lang, "enter_name"))

    def got_name(self, ctx: _Ctx, raw: str) -> None:
        name = self.clean_name(raw)
        if not name:
            ctx.say(self.t(ctx.lang, "enter_name"))
            return
        ctx.state.update(name=name, step="phone")
        ctx.say(self.t(ctx.lang, "enter_phone"), ask_phone=True)

    def got_phone(self, ctx: _Ctx, raw: str) -> None:
        phone = self.clean_phone(raw or "")
        if not phone:
            ctx.say(self.t(ctx.lang, "invalid_phone"), ask_phone=True)
            return
        ctx.state["phone"] = phone
        ctx.turn.close_keyboard = True
        self.show_summary(ctx)

    def resolve_slot(self, st: dict) -> tuple[datetime, bool]:
        """Start time of the chosen slot, and whether it is still free right now."""
        day = date.fromisoformat(st["day"])
        h, m = map(int, st["time"].split(":"))
        start = datetime(day.year, day.month, day.day, h, m)
        return start, start in self.free_for(st, day)

    def show_summary(self, ctx: _Ctx) -> None:
        lang, st = ctx.lang, ctx.state
        start, ok = self.resolve_slot(st)
        if not ok:
            self.ask_time(ctx, start.date(), note=self.t(lang, "slot_taken"))
            return
        svc = self.services[st["service"]]
        ctx.state["step"] = "confirm"
        ctx.say(self.t(lang, "summary", service=self.svc_name(svc["id"], lang), doctor=self.doctor_name(lang),
                       date=self.tr.date(lang, start.date()), time=st["time"], name=html.escape(st["name"]),
                       phone=html.escape(st["phone"]), price=self.price(lang, svc, approx=True)),
                [[Button(self.t(lang, "confirm"), "confirm"), Button(self.t(lang, "cancel"), "abort")]])

    def confirm(self, ctx: _Ctx) -> None:
        lang, st = ctx.lang, ctx.state
        if not all(k in st for k in ("service", "day", "time", "name", "phone")) or st["service"] not in self.services:
            self.menu(ctx)
            return
        svc = self.services[st["service"]]
        start, ok = self.resolve_slot(st)   # re-check: the time may have passed or been taken
        appt_id = None
        if ok:
            try:
                appt_id = self.db.book(user_key=ctx.key, channel=ctx.inc.channel, chat_key=ctx.inc.chat, lang=lang,
                                       service_id=svc["id"], start=start, end=start + timedelta(minutes=svc["duration"]),
                                       name=st["name"], phone=st["phone"], now=self.now(),
                                       limits=self.limits(), origin=ctx.inc.origin, campaign=self.db.campaign_of(ctx.key))
            except BookingLimit:
                self.say_limit(ctx)
                return
        if appt_id is None:
            self.ask_time(ctx, start.date(), note=self.t(lang, "slot_taken"))
            return
        usage.count(self.db, "bookings", self.now())
        ctx.say(self.t(lang, "booked", service=self.svc_name(svc["id"], lang), doctor=self.doctor_name(lang),
                       date=self.tr.date(lang, start.date()), time=st["time"]), self.back_to_menu(lang))
        self.to_owners(ctx, "owner_new", [[Button(self.t(self.owner_lang, "owner_cancel_button"), f"ocx:{appt_id}")]],
                       **self.appt_fields(self.owner_lang, self.db.get(appt_id)))
        self.db.close_unfinished(ctx.key, self.now())     # an earlier "unfinished booking" note is answered by this
        ctx.state.clear()

    def abort(self, ctx: _Ctx) -> None:
        was_typing = ctx.state.get("step") in ("name", "phone", "callme_phone", "q_phone")
        moving = self.movable(str(ctx.state.get("move", "")), ctx.key)
        ctx.state.clear()
        if moving and self.called_off(moving):
            self.say_day_closed(ctx, moving)
            return
        if moving:                      # "Booking cancelled" would be frightening, and wrong
            ctx.say(self.t(ctx.lang, "move_kept", **self.appt_fields(ctx.lang, moving)), self.back_to_menu(ctx.lang))
            return
        ctx.turn.close_keyboard = was_typing
        ctx.say(self.t(ctx.lang, "booking_cancelled"), self.back_to_menu(ctx.lang))

    def back(self, ctx: _Ctx) -> None:
        """One step back: times -> days -> earliest/other day -> services."""
        st = ctx.state
        if st.get("step") == "time" and "service" in st:
            st.pop("day", None); st.pop("time", None)
            self.ask_day(ctx)
        elif "service" in st:
            self.choose_service(ctx, st["service"], move=st.get("move"))
        else:
            self.book_start(ctx)

    # ================= urgent call-back =================
    def emergency(self, ctx: _Ctx) -> None:
        ctx.say(self.t(ctx.lang, "emergency", phone=html.escape(self.c.get("phone", ""))),
                [[Button(self.t(ctx.lang, "call_me"), "callme")], [Button(self.t(ctx.lang, "main_menu"), "menu")]])

    def callme_start(self, ctx: _Ctx) -> None:
        ctx.state.clear()
        ctx.state["step"] = "callme_phone"
        ctx.say(self.t(ctx.lang, "emergency_phone"), ask_phone=True)

    def callme_phone(self, ctx: _Ctx, raw: str) -> None:
        phone = self.clean_phone(raw or "")
        if not phone:
            ctx.say(self.t(ctx.lang, "invalid_phone"), ask_phone=True)
            return
        ctx.state.clear()
        ctx.turn.close_keyboard = True
        ctx.say(self.t(ctx.lang, "emergency_sent"))
        ctx.say(self.welcome_text(ctx.lang, ctx.inc.channel), self.menu_buttons(ctx.lang))
        self.to_owners(ctx, "owner_urgent", name=html.escape(ctx.inc.display_name or "—"), phone=html.escape(phone))

    # ================= feedback =================
    def feedback(self, ctx: _Ctx, arg: str) -> None:
        lang = ctx.lang
        appt_id, _, score = arg.partition(":")
        if not (appt_id.isdigit() and score.isdigit()):
            self.menu(ctx)
            return
        score_n = max(1, min(5, int(score)))
        row = self.db.set_rating(int(appt_id), ctx.key, score_n)
        if not row:
            ctx.say(self.t(lang, "feedback_done"))
            return
        if score_n >= 4:
            body, buttons = self.t(lang, "feedback_thanks_high"), []
            url = self.c.get("feedback", {}).get("review_url")
            if url:
                body += "\n\n" + self.t(lang, "feedback_review")
                buttons = [[Button(self.t(lang, "review_btn"), url=url)]]
            ctx.say(body, buttons)
        else:
            ctx.say(self.t(lang, "feedback_thanks_low"))
            self.to_owners(ctx, "owner_low_rating", rating=score_n, **self.appt_fields(self.owner_lang, row))

    # ================= doctor commands =================
    def day_text(self, day: date) -> str:
        lang = self.owner_lang
        rows = self.db.day_schedule(day)
        d = self.tr.date(lang, day)
        if not rows:
            return self.t(lang, "owner_day_none", date=d)
        return "\n".join([self.t(lang, "owner_day_header", date=d)] +
                         [self.t(lang, "owner_day_item", status="✅" if r["confirmed"] else "❔", id=r["id"], **self.appt_fields(lang, r))
                          for r in rows])

    def day_report(self, ctx: _Ctx, offset: int) -> None:
        ctx.say(self.day_text(self.now().date() + timedelta(days=offset)))

    # ---- the doctor cancels a booking (false bookings): button under each new-booking alert, or /drop <id> ----
    def owner_cancel_ask(self, ctx: _Ctx, appt_id: str) -> None:
        lang = self.owner_lang
        if not self.is_owner(ctx.inc):
            self.menu(ctx)
            return
        row = self.db.get(int(appt_id)) if appt_id.isdigit() else None
        if not row or row["status"] != "booked" or datetime.strptime(row["start"], FMT) <= self.now():
            ctx.say(self.t(lang, "owner_cancel_gone") if appt_id.isdigit() else self.t(lang, "drop_usage"))
            return
        ctx.say(self.t(lang, "owner_cancel_ask" if row["chat_key"] else "owner_cancel_ask_call", **self.appt_fields(lang, row)),
                [[Button(self.t(lang, "owner_cancel_yes"), f"ocxy:{row['id']}"), Button(self.t(lang, "owner_keep"), f"okeep:{row['id']}")]])

    def owner_keep(self, ctx: _Ctx, appt_id: str) -> None:
        """"Keep it": show the booking again as it was (on Telegram this edits the same message back)."""
        if not self.is_owner(ctx.inc):
            self.menu(ctx)
            return
        row = self.db.get(int(appt_id)) if appt_id.isdigit() else None
        if not row:
            ctx.say(self.t(self.owner_lang, "owner_cancel_gone"))
            return
        lang = self.owner_lang
        ctx.say(self.t(lang, "owner_new", **self.appt_fields(lang, row)), [[Button(self.t(lang, "owner_cancel_button"), f"ocx:{row['id']}")]])

    def owner_cancel(self, ctx: _Ctx, appt_id: str) -> None:
        lang = self.owner_lang
        if not self.is_owner(ctx.inc):
            self.menu(ctx)
            return
        row, outs = self.doctor_cancel(int(appt_id)) if appt_id.isdigit() else (None, [])
        if not row:
            ctx.say(self.t(lang, "owner_cancel_gone"))
            return
        ctx.say(self.t(lang, "owner_cancel_done" if row["chat_key"] else "owner_cancel_done_call", **self.appt_fields(lang, row)))
        ctx.turn.pushes.extend(outs)

    @staticmethod
    def starts(row) -> datetime:
        return datetime.strptime(row["start"], FMT)

    def to_patient(self, row, body: str) -> list[Outbound]:
        """A message about this booking, useful until it starts. None when the doctor added it: there is no chat."""
        return [Outbound(row["channel"], row["chat_key"], Reply(body), until=self.starts(row))] if row["chat_key"] else []

    # ---- shared by Telegram (owner_cancel) and the admin panel's Bookings page, so both follow the same rules ----
    def doctor_cancel(self, appt_id: int, reason: str | None = None) -> tuple:
        """The doctor cancels a future booking. Returns (row as it was, messages: the patient + anyone waiting for the day)."""
        row = self.db.cancel_by_owner(appt_id, self.now())
        if not row:
            return None, []
        plang = row["lang"]
        f = self.appt_fields(plang, row)
        body = self.t(plang, "appt_cancelled_by_doctor", date=f["date"], time=f["time"], phone=html.escape(self.c.get("phone", "")))
        if reason:
            body += "\n" + self.t(plang, "appt_cancel_reason", reason=html.escape(reason))
        return row, self.to_patient(row, body) + self.offer_freed_slot(row)

    def doctor_restore(self, appt_id: int) -> tuple:
        """Undo a cancellation made by the doctor: only if the time is still ahead and free. Tells the patient."""
        row = self.db.restore_cancelled(appt_id, self.now())
        if not row:
            return None, []
        plang = row["lang"]
        f = self.appt_fields(plang, row)
        body = self.t(plang, "appt_restored_by_doctor", date=f["date"], time=f["time"], service=f["service"],
                      phone=html.escape(self.c.get("phone", "")))
        return row, self.to_patient(row, body)

    def block_cmd(self, ctx: _Ctx, arg: str, unblock: bool) -> None:
        """/block YYYY-MM-DD closes a day (vacation, conference, sick day); /unblock opens it again."""
        lang = self.owner_lang
        try:
            day = date.fromisoformat(arg.split()[0]) if arg else None
        except ValueError:
            day = None
        if day is None:
            ctx.say(self.t(lang, "block_usage"))
            return
        d = self.tr.date(lang, day)
        if unblock:
            self.say_bookings(ctx, self.t(lang, "unblock_done" if self.db.remove_block(day) else "unblock_missing", date=d), day)
            return
        closed = self.db.is_blocked(day)
        found = [x for x in closing.cases(self.c, self.db, self.now(), closing={day}) if x.day == day]
        if closed or not found:
            self.db.add_block(day, self.now())
            self.say_bookings(ctx, self.t(lang, "block_exists" if closed else "block_done", date=d, count=0), day)
            return
        tell = any(x.state == closing.NOT_TOLD for x in found)
        buttons = [("block_tell", "tell")] * tell + [("block_only", "only"), ("block_no", "no")]
        self.say_cases(ctx, self.t(lang, "block_ask", date=d, count=len(found)), found, silent=closing.NOT_TOLD,
                       tail=self.t(lang, "block_question" if tell else "block_question_call"),
                       buttons=[[Button(self.t(lang, key), f"blk:{day.isoformat()}:{what}")] for key, what in buttons])

    def close_day(self, ctx: _Ctx, arg: str) -> None:
        """The answer to "Close the day?": close it and tell the patients, only close it, or leave it open."""
        lang = self.owner_lang
        if not self.is_owner(ctx.inc):
            self.menu(ctx)
            return
        iso, _, what = arg.partition(":")
        try:
            day = date.fromisoformat(iso)
        except ValueError:
            what = ""
        if what not in ("tell", "only", "no"):
            ctx.say(self.t(lang, "block_usage"))
            return
        d = self.tr.date(lang, day)
        if what == "no":
            ctx.say(self.t(lang, "block_exists" if self.db.is_blocked(day) else "block_left", date=d))
            return
        self.db.add_block(day, self.now())
        told = self.tell_closed({day}) if what == "tell" else []
        ctx.turn.pushes.extend(told)
        count = sum(x.day == day for x in closing.cases(self.c, self.db, self.now()))
        self.say_bookings(ctx, self.t(lang, "block_done", date=d, count=count), day,
                          tail=self.t(lang, "block_told", n=len(told), day=day.isoformat()) if told else "")

    def say_bookings(self, ctx: _Ctx, head: str, day: date, tail: str = "") -> None:
        """What happened to the day, and its bookings that still need the doctor."""
        found = [x for x in closing.cases(self.c, self.db, self.now()) if x.day == day]
        tell = any(x.state == closing.NOT_TOLD for x in found)
        self.say_cases(ctx, head, found, tail=tail,
                       buttons=[[Button(self.t(self.owner_lang, "block_tell_now"), f"blk:{day.isoformat()}:tell")]] if tell else [])

    def say_cases(self, ctx: _Ctx, head: str, found: list[closing.Case], *, tail: str, buttons: list[list[Button]], silent: str = "") -> None:
        """One line per booking, in as many messages as Telegram needs. `silent`: a state that goes without saying."""
        lang, parts = self.owner_lang, [head]
        lines = [self.t(lang, "block_item", **self.appt_fields(lang, x.row)) + ("" if x.state == silent else f' ({self.t(lang, "case_" + x.state)})')
                 for x in found]
        for line in lines + (["\n" + tail] if tail else []):
            if len(parts[-1]) + 1 + len(line) > MESSAGE_LIMIT:
                parts.append(line.strip())
            else:
                parts[-1] += "\n" + line
        for part in parts[:-1]:
            ctx.say(part)
        ctx.say(parts[-1], buttons)

    def blocks_cmd(self, ctx: _Ctx) -> None:
        lang = self.owner_lang
        rows = self.db.blocks_from(self.now().date())
        if not rows:
            ctx.say(self.t(lang, "blocks_none"))
            return
        ctx.say("\n".join([self.t(lang, "blocks_header")] + [f"• {self.tr.date(lang, date.fromisoformat(r['day']))}" for r in rows]))

    def stats_text(self, days: int) -> str:
        lang = self.owner_lang
        now = self.now()
        rows = self.db.appointments_between(now - timedelta(days=days), now + timedelta(days=self.c["booking"]["days_ahead"] + 1))
        s = stats_mod.compute(rows, self.c, now)
        base = self.c["currency"]["base"]
        none = self.t(lang, "none")
        top = ", ".join(f"{text(self.services[sid]['name'], lang)} ({n})" for sid, n in s["top_services"] if sid in self.services) or none
        body = self.t(lang, "stats", days=days, booked=s["booked"], cancelled=s["cancelled"], cancel_rate=s["cancel_rate"],
                      completed=s["completed"], upcoming=s["upcoming"], confirmed_rate=s["confirmed_rate"],
                      revenue=fmt(s["revenue"], base), pipeline=fmt(s["pipeline"], base), top=html.escape(top),
                      weekday=self.tr.weekday(lang, s["busiest_weekday"]) if s["busiest_weekday"] is not None else none,
                      rating=f"{s['avg_rating']} ({s['ratings']})" if s["avg_rating"] is not None else none)
        return body + self.campaign_stats(s["campaigns"], self.db.campaign_arrivals(now - timedelta(days=days)))

    def campaign_stats(self, booked: dict, chats: dict) -> str:
        """Conversations, bookings and visits per ad campaign: configured ones first, then codes no longer in the config."""
        if not self.has("campaigns"):
            return ""
        codes = list(self.campaigns) + sorted((set(booked) | set(chats)) - set(self.campaigns))
        if not codes:
            return ""
        lang = self.owner_lang
        lines = [self.t(lang, "stats_campaign_row", name=html.escape(self.campaigns.get(c, {}).get("name", c)), code=c,
                        chats=chats.get(c, 0), bookings=booked.get(c, {}).get("bookings", 0), visits=booked.get(c, {}).get("visits", 0))
                 for c in codes]
        return "\n\n" + self.t(lang, "stats_campaigns") + "\n" + "\n".join(lines)

    def stats_cmd(self, ctx: _Ctx, arg: str) -> None:
        days = int(arg) if arg.isdigit() else 30
        ctx.say(self.stats_text(max(1, min(days, 365))))

    def claim_owner(self, ctx: _Ctx, code: str) -> None:
        """First run: the doctor proves they control the server by sending the code shown in the setup page."""
        if self.owners or not self.claim or not self.claim.check(code):
            ctx.say(self.t(ctx.lang, "claim_failed"))
            return
        self.owners = [(ctx.inc.channel, ctx.inc.chat)]
        self.claim = None
        if self.on_owner:
            self.on_owner(ctx.inc.channel, ctx.inc.chat)
        ctx.say(self.t(ctx.lang, "claim_done"))

    def admin_cmd(self, ctx: _Ctx) -> None:
        url = self.admin_link() if self.admin_link else None
        if not url:
            ctx.say(self.t(self.owner_lang, "admin_off"))
            return
        ctx.say(self.t(self.owner_lang, "admin_link"), [[Button(self.t(self.owner_lang, "admin_open"), url=url)]])

    def export_cmd(self, ctx: _Ctx) -> None:
        rows = self.db.all_appointments()
        ctx.say(self.t(self.owner_lang, "export_caption", count=len(rows)),
                file=(f"appointments-{self.now():%Y%m%d}.csv", stats_mod.to_csv(rows)))

    # ================= background jobs =================
    # ================= nothing gets lost: questions and unfinished bookings reach the doctor =================
    def req_setting(self, key: str) -> int:
        return (self.c.get("requests") or {}).get(key, REQUEST_DEFAULTS[key])

    def is_open(self, at: datetime) -> bool:
        if self.db.is_blocked(at.date()):
            return False
        window = opening_window(self.c, at.date())
        if not window or not (window[0] <= at < window[1]):
            return False
        return not any(_hm(b[0], at) <= at < _hm(b[1], at) for b in breaks_for(self.c, at.date()))

    def next_opening(self, at: datetime) -> datetime | None:
        """The next time the clinic opens (today's opening if it is still ahead), within two weeks."""
        for i in range(15):
            day = at.date() + timedelta(days=i)
            window = None if self.db.is_blocked(day) else opening_window(self.c, day)
            if window and window[0] > at:
                return window[0]
            if window and window[0] <= at < window[1]:
                for b in breaks_for(self.c, day):
                    if _hm(b[0], at) <= at < _hm(b[1], at):
                        return _hm(b[1], at)
        return None

    def answer_eta(self, lang: str) -> str:
        now = self.now()
        if self.is_open(now):
            return self.t(lang, "q_eta_open")
        nxt = self.next_opening(now)
        if not nxt:
            return self.t(lang, "q_eta_unknown")
        return self.t(lang, "q_eta_later", date=self.tr.date(lang, nxt.date()), time=nxt.strftime("%H:%M"))

    def free_text(self, ctx: _Ctx, s: str) -> None:
        """Text outside a booking step: show the menu as before, and offer to send it to the doctor."""
        if self.is_owner(ctx.inc):
            ctx.say(self.t(ctx.lang, "help"), self.menu_buttons(ctx.lang))
            return
        ctx.state["q"] = " ".join(s.split())[:500]
        rows = [[Button(self.t(ctx.lang, "ask_doctor_btn"), "askq")]] + self.menu_buttons(ctx.lang)
        ctx.say(self.t(ctx.lang, "help"), rows)

    def ask_question(self, ctx: _Ctx) -> None:
        if not ctx.state.get("q"):
            self.menu(ctx)
            return
        ctx.state["step"] = "q_phone"
        ctx.say(self.t(ctx.lang, "q_phone"), [[Button(self.t(ctx.lang, "cancel"), "abort")]], ask_phone=True)

    def question_phone(self, ctx: _Ctx, raw: str) -> None:
        phone = self.clean_phone(raw or "")
        if not phone:
            ctx.say(self.t(ctx.lang, "invalid_phone"), ask_phone=True)
            return
        question = ctx.state.get("q", "")
        ctx.state.clear()
        ctx.turn.close_keyboard = True
        req = self.db.add_request(user_key=ctx.key, channel=ctx.inc.channel, chat_key=ctx.inc.chat, lang=ctx.lang, kind="question",
                                  text=question, phone=phone, now=self.now(), campaign=self.db.campaign_of(ctx.key))
        ctx.say(self.t(ctx.lang, "q_sent", eta=self.answer_eta(ctx.lang)), self.back_to_menu(ctx.lang))
        ctx.turn.pushes.extend(self.notify_request(req))

    def via(self, row) -> str:
        return self.t(self.owner_lang, "via_webchat") if row["channel"] == "webchat" else row["channel"].capitalize()

    def request_text(self, row) -> str:
        lang = self.owner_lang
        via = self.via(row)
        created = datetime.strptime(row["created_at"], FMT)
        when = f"{self.tr.date(lang, created.date())} {created.strftime('%H:%M')}"
        phone = html.escape(row["phone"] or "—")
        if row["kind"] == "question":
            return self.t(lang, "owner_req_question", id=row["id"], text=html.escape(row["text"] or ""), phone=phone, via=via, time=when)
        step = self.t(lang, f"step_{row['step']}") if row["step"] in BOOKING_STEPS else self.t(lang, "step_day")
        return self.t(lang, "owner_req_unfinished", id=row["id"], service=self.svc_name(row["service_id"] or "", lang), step=step,
                      phone=phone, via=via, time=when)

    def notify_request(self, req_id: int) -> list[Outbound]:
        """A new request goes to the doctor at once while the clinic is open; otherwise it waits for the
        collected message at opening time (tick)."""
        if not self.owners or not self.is_open(self.now()):
            return []
        row = self.db.get_request(req_id)
        self.db.mark_requests_notified([req_id])
        lang = self.owner_lang
        done = [Button(self.t(lang, "owner_req_done_btn"), f"rq:{req_id}")]
        if row["kind"] == "question":
            done.insert(0, Button(self.t(lang, "owner_answer_btn"), f"ans:{req_id}"))
        done = [done]
        return [Outbound(ch, chat, Reply(self.request_text(row), done)) for ch, chat in self.owners]

    def request_done(self, ctx: _Ctx, req_id: str) -> None:
        if not self.is_owner(ctx.inc):
            self.menu(ctx)
            return
        row = self.db.request_done(int(req_id), self.now()) if req_id.isdigit() else None
        lang = self.owner_lang
        if not row:
            ctx.say(self.t(lang, "owner_req_already"))
            return
        ctx.say(self.request_text(row) + "\n\n" + self.t(lang, "owner_req_marked"))

    def requests_cmd(self, ctx: _Ctx) -> None:
        lang = self.owner_lang
        rows = self.db.open_requests(limit=300)
        if not rows:
            ctx.say(self.t(lang, "owner_req_none"))
            return
        for reply in self.request_pages(self.t(lang, "owner_req_list", n=len(rows)), rows):
            ctx.turn.replies.append(reply)

    def request_buttons(self, rows) -> list[list[Button]]:
        lang, out = self.owner_lang, []
        for r in rows:
            if r["kind"] == "question":
                out.append(Button(self.t(lang, "owner_answer_n", id=r["id"]), f"ans:{r['id']}"))
            out.append(Button(self.t(lang, "owner_req_done_n", id=r["id"]), f"rq:{r['id']}"))
        return _rows(out, 3)

    def request_pages(self, header: str, rows) -> list[Reply]:
        """Requests as messages under MESSAGE_LIMIT characters. A request is never split, and each message carries the
        buttons of its own requests."""
        pages: list[list] = [[]]
        size = len(header)
        for r in rows:
            part = len(self.request_text(r)) + 2
            if pages[-1] and size + part > MESSAGE_LIMIT:
                pages.append([])
                size = 0
            pages[-1].append(r)
            size += part
        out = []
        for i, page in enumerate(pages):
            body = "\n\n".join(self.request_text(r) for r in page)
            out.append(Reply((header + "\n\n" + body) if i == 0 else body, self.request_buttons(page)))
        return out

    def check_requests(self, now: datetime) -> list[Outbound]:
        """tick(): remind patients who stopped in the middle of a booking (once), note it for the doctor, send the
        doctor what waited for opening time in one message, and forget old requests."""
        out: list[Outbound] = []
        before = now - timedelta(minutes=self.req_setting("abandoned_after_minutes"))
        for user_key, st in self.db.stale_sessions(before, BOOKING_STEPS):
            if st.get("service") not in self.services or "_ch" not in st or "move" in st:     # who only moves has a booking
                continue
            lang, sid = st.get("_lang", self.c["default_language"]), st["service"]
            out.append(Outbound(st["_ch"], st["_chat"], Reply(self.t(lang, "unfinished_reminder", service=self.svc_name(sid, lang)),
                                                             [[Button(self.t(lang, "unfinished_continue"), f"book_svc:{sid}")]])))
            req = self.db.add_request(user_key=user_key, channel=st["_ch"], chat_key=st["_chat"], lang=lang, kind="unfinished",
                                      service_id=sid, step=st.get("step"), phone=st.get("phone"), now=now,
                                      campaign=self.db.campaign_of(user_key))
            self.db.save_session(user_key, {**st, "nudged": True}, now)       # never a second reminder for this booking
            out.extend(self.notify_request(req))
        if self.owners and self.is_open(now):
            waiting = self.db.unnotified_requests()
            if waiting:
                for reply in self.request_pages(self.t(self.owner_lang, "owner_req_digest", n=len(waiting)), waiting):
                    out.extend(Outbound(ch, chat, reply) for ch, chat in self.owners)
                self.db.mark_requests_notified([r["id"] for r in waiting])
        keep = now - timedelta(days=self.req_setting("keep_days"))
        self.db.prune_requests(keep)
        self.db.prune_sessions(keep)
        for talk in self.db.talks_ended(now):
            out.extend(Outbound(ch, chat, Reply(self.t(self.owner_lang, "owner_talk_timeout", id=talk["request_id"],
                                                       minutes=self.req_setting("chat_minutes"))))
                       for ch, chat in self.owners)
        return out

    # ================= the doctor answers a patient from his own chat =================
    # Channel-neutral: the answer is an Outbound to the patient's channel and chat (website chat, Telegram ...).
    def in_conversation(self, user_key: str) -> bool:
        """The doctor is talking with this patient: automatic answers (the AI agent, #38) must stay silent."""
        return self.db.talk_for(user_key, self.now()) is not None

    def answer_start(self, ctx: _Ctx, req_id: str) -> None:
        if not self.is_owner(ctx.inc):
            self.menu(ctx)
            return
        lang = self.owner_lang
        row = self.db.get_request(int(req_id)) if req_id.isdigit() else None
        if not row or row["kind"] != "question":
            ctx.say(self.t(lang, "owner_answer_unknown"))
            return
        minutes = self.req_setting("answer_minutes")
        ctx.state.clear()
        ctx.state.update(step="answer", ans=row["id"], ans_until=(self.now() + timedelta(minutes=minutes)).strftime(FMT))
        ctx.say(self.t(lang, "owner_answer_to", id=row["id"], via=self.via(row), phone=html.escape(row["phone"] or "—"),
                       text=html.escape(row["text"] or ""), minutes=minutes),
                [[Button(self.t(lang, "owner_answer_cancel"), "ansx")]])

    def answer_cancel(self, ctx: _Ctx) -> None:
        if not self.is_owner(ctx.inc):
            self.menu(ctx)
            return
        ctx.state.clear()
        ctx.say(self.t(self.owner_lang, "owner_answer_cancelled"))

    def send_answer(self, ctx: _Ctx, s: str) -> None:
        lang, req_id = self.owner_lang, ctx.state.get("ans")
        expired = datetime.strptime(ctx.state.get("ans_until", "1970-01-01 00:00"), FMT) <= self.now()
        ctx.state.clear()
        row = self.db.get_request(int(req_id or 0))
        if expired or not row:
            ctx.say(self.t(lang, "owner_answer_expired", id=req_id, minutes=self.req_setting("answer_minutes")),
                    [[Button(self.t(lang, "owner_answer_btn"), f"ans:{req_id}")]] if row else [])
            return
        plang = row["lang"]
        body = self.t(plang, "doctor_says", doctor=self.doctor_name(plang), text=html.escape(s))
        ctx.turn.pushes.append(Outbound(row["channel"], row["chat_key"], Reply(body, sender="doctor")))
        self.db.request_done(row["id"], self.now())
        self.db.talk_start(row, self.now() + timedelta(minutes=self.req_setting("chat_minutes")))
        online = self.presence.get(row["channel"])
        key = "owner_answer_waiting" if online and not online(row["chat_key"]) else "owner_answer_sent"
        ctx.say(self.t(lang, key, id=row["id"]), [[Button(self.t(lang, "owner_talk_end_btn"), f"endc:{row['id']}")]])

    def patient_says(self, ctx: _Ctx, s: str) -> None:
        """A patient in a conversation with the doctor writes again: it goes to the doctor, not to the help text."""
        talk = self.db.talk_for(ctx.key, self.now())
        self.db.talk_extend(ctx.key, self.now() + timedelta(minutes=self.req_setting("chat_minutes")))
        lang, rid = self.owner_lang, talk["request_id"]
        buttons = [[Button(self.t(lang, "owner_answer_btn"), f"ans:{rid}"), Button(self.t(lang, "owner_talk_end_btn"), f"endc:{rid}")]]
        text_ = self.t(lang, "owner_patient_says", id=rid, via=self.via(talk), text=html.escape(" ".join(s.split())[:500]))
        ctx.turn.pushes.extend(Outbound(ch, chat, Reply(text_, buttons)) for ch, chat in self.owners)
        ctx.say(self.t(ctx.lang, "patient_forwarded"))

    def talk_close(self, ctx: _Ctx, req_id: str) -> None:
        if not self.is_owner(ctx.inc):
            self.menu(ctx)
            return
        talk = self.db.talk_by_request(int(req_id)) if req_id.isdigit() else None
        if ctx.state.get("step") == "answer":
            ctx.state.clear()
        if talk:
            self.db.talk_end(talk["user_key"])
            plang = talk["lang"]
            ctx.turn.pushes.append(Outbound(talk["channel"], talk["chat_key"],
                                            Reply(self.t(plang, "talk_closed_patient", doctor=self.doctor_name(plang)),
                                                  self.back_to_menu(plang))))
        ctx.say(self.t(self.owner_lang, "owner_talk_ended", id=req_id))

    def tick(self) -> list[Outbound]:
        """Every minute: reminders (with attendance buttons), feedback requests, recall messages."""
        now, out = self.now(), []
        self.last_tick_at = datetime.now(self.tz)
        confirm_h = self.c["booking"].get("confirm_reminder_hours")
        hours = self.c["booking"].get("reminder_hours", [])
        for appt_id in self.db.told():
            row = self.db.get(appt_id)
            if self.starts(row) <= now and self.called_off(row):
                self.db.end_unanswered(appt_id)
        for row, h in self.db.due_reminders(now, hours):
            lang = row["lang"]
            f = self.appt_fields(lang, row)
            args = dict(doctor=f["doctor"], date=f["date"], time=f["time"], service=f["service"])
            if self.called_off(row):
                reply = self.day_closed(row, lang)
            elif confirm_h and h == confirm_h and not row["confirmed"]:
                reply = Reply(self.t(lang, "reminder_confirm", **args),
                              [[Button(self.t(lang, "will_come"), f"att:{row['id']}"), Button(self.t(lang, "cancel"), f"cxl:{row['id']}")]]
                              + ([[Button(self.t(lang, "move_btn"), f"mv:{row['id']}")]] if row["service_id"] in self.services else []))
            else:
                reply = Reply(self.t(lang, "reminder", **args))
            newer = max((x for x in hours if x < h), default=0)      # a waiting reminder ends when the next one is due
            out.append(Outbound(row["channel"], row["chat_key"], reply, until=self.starts(row) - timedelta(hours=newer), appt=row["id"]))
            self.db.mark_reminded(row["id"], h)
            usage.count(self.db, "reminders", now)

        fb = self.c.get("feedback", {})
        if fb.get("enabled") and self.has("feedback"):
            for row in self.db.due_feedback(now, fb.get("delay_hours", 2)):
                lang = row["lang"]
                stars = [[Button("⭐" * n if n <= 3 else f"{n}⭐", f"fb:{row['id']}:{n}") for n in range(1, 6)]]
                out.append(Outbound(row["channel"], row["chat_key"], Reply(self.t(lang, "feedback_ask", doctor=self.doctor_name(lang)), stars)))
                self.db.mark_feedback_sent(row["id"])

        recall = {s["id"]: s["recall_months"] for s in self.c["services"] if s.get("recall_months")} if self.has("recall") else {}
        for row in self.db.due_recalls(now, recall):
            lang = row["lang"]
            out.append(Outbound(row["channel"], row["chat_key"], Reply(
                self.t(lang, "recall", months=recall[row["service_id"]], service=self.svc_name(row["service_id"], lang)),
                [[Button(self.t(lang, "recall_btn"), f"book_svc:{row['service_id']}")]])))
            self.db.mark_recall_sent(row["id"])
            usage.count(self.db, "recalls", now)
        out.extend(self.check_requests(now))
        out.extend(self.plan_notice(now))
        return out

    def plan_notice(self, now: datetime) -> list[Outbound]:
        """Tell the doctor that the plan is about to end, has ended, or is down to Basic: each step once, by day.
        After a silence only the newest step is sent, not all the missed ones."""
        until = self.c.get("package_until")
        if not until or not self.owners or not 9 <= now.hour < 21:
            return []
        end = date.fromisoformat(until)
        left, state = (end - now.date()).days, plan_state(end, now.date())
        if state == "active":
            step = sum(left <= d for d in NOTICE_DAYS)               # 0 = too early, 1 = 14 days, 2 = 7 days, 3 = 1 day
        else:
            step = len(NOTICE_DAYS) + (1 if state == "grace" else 2)
        last_until, _, last_step = self.db.note("plan_notice").partition("|")
        if step <= (int(last_step) if last_until == until else 0):
            return []
        self.db.set_note("plan_notice", f"{until}|{step}")
        paid = self.c.get("package_paid", "basic")
        key = {"active": "plan_ends_soon", "grace": "plan_in_grace",
               "ended": "plan_ended_basic" if paid == "basic" else "plan_ended"}[state]
        body = self.t(self.owner_lang, key, plan=paid.capitalize(), date=end.strftime("%d.%m.%Y"), days=left,
                      grace=(end + timedelta(days=GRACE_DAYS)).strftime("%d.%m.%Y"))
        return [Outbound(ch, chat, Reply(body)) for ch, chat in self.owners]

    def morning_due(self) -> list[Outbound]:
        """The morning summary, once a day at `daily_summary_time`, or up to an hour later when the bot was not running."""
        hm, now = self.c["booking"].get("daily_summary_time"), self.now()
        if not hm or not self.owners or self.db.note("morning_summary") == now.date().isoformat():
            return []
        at = datetime.combine(now.date(), datetime.strptime(hm, "%H:%M").time())
        if not at <= now < at + timedelta(hours=1):
            return []
        self.db.set_note("morning_summary", now.date().isoformat())
        return self.morning_summary()

    def morning_summary(self) -> list[Outbound]:
        today = self.now().date()
        body = self.t(self.owner_lang, "owner_morning") + "\n\n" + self.day_text(today)
        midnight = datetime.combine(today + timedelta(days=1), datetime.min.time())
        return [Outbound(ch, chat, Reply(body), until=midnight) for ch, chat in self.owners]
