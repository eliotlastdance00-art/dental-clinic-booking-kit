"""aiohttp adapter: admin panel + public site + /health, in the bot's own process.

Thin by design: requests are mapped to bot.admin (store, auth, forms) and bot.web.views. Nothing here decides
business rules."""
from __future__ import annotations

import asyncio
import json
import logging
import sqlite3
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Callable
from zoneinfo import ZoneInfo

from aiohttp import web

from ..admin import forms as F
from ..admin import lists
from ..admin.auth import Auth
from ..admin.password import LINK_FILE, PASSWORD_FILE, LoginLink, Password
from ..admin.store import SettingsStore
from ..config import DAYS, ROOT, ConfigError, resolve, text
from ..core.plans import enabled, web_chat_settings
from ..storage import Storage
from . import views
from .access import COOKIE, FORM, OPEN, Access
from .bookings import REASON_MAX, ActionError, AddError, Desk, parse_day
from .overview import overview
from .uploads import VIDEO_MAX, check

log = logging.getLogger("dental-bot")
ADMIN_CSP = ("default-src 'none'; script-src 'self'; style-src 'unsafe-inline'; img-src 'self'; form-action 'self'; "
             "frame-ancestors 'none'; base-uri 'none'")
SITE_CSP = ("default-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; media-src 'self'; "
            "script-src 'self'; object-src 'none'; frame-ancestors 'none'; base-uri 'self'; form-action 'self'")


def _locales() -> dict[str, dict]:
    return {p.stem: json.loads(p.read_text(encoding="utf-8")) for p in (ROOT / "locales").glob("*.json")}


class AdminApp:
    def __init__(self, store: SettingsStore, auth: Auth, *, site_dir: Path, uploads_dir: Path,
                 health: Callable[[], dict] | None = None, secure_cookie: bool = False, chat=None,
                 db: Storage | None = None, clock: Callable[[], datetime] | None = None, engine=None, send=None,
                 setup=None):
        self.store, self.auth = store, auth
        folder = store.path.parent            # next to the settings, but never part of them
        self.access = Access(self, auth, Password(folder / PASSWORD_FILE), LoginLink(folder / LINK_FILE))
        self.setup = setup                    # SetupApp while no Telegram bot is connected
        self.desk = Desk(db, engine, send)    # Bookings page: read-only without the engine (python -m bot web)
        self.db = db                          # the bot's database for the Overview, or None (web-only mode without one)
        self.clock = clock                    # tests pass a fixed time; otherwise the clinic's local time
        self.chat = chat                      # WebChatChannel, or None when the bot is not running (python -m bot web)
        self.site_dir, self.uploads = Path(site_dir), Path(uploads_dir)
        self.health = health
        self.secure_cookie = secure_cookie
        self.locales = _locales()

    # ---------- helpers ----------
    def _t(self, raw: dict):
        lang = raw.get("owner_language", raw.get("default_language", "en"))
        texts = self.locales.get(lang, self.locales["en"])["admin"]
        return (lambda key: texts.get(key) or self.locales["en"]["admin"].get(key, key)), lang

    def _page(self, request, raw: dict, active: str, body: str, flash=None, status: int = 200,
              title: str | None = None) -> web.Response:
        t, lang = self._t(raw)
        sid = request.cookies.get(COOKIE)
        doctor = resolve(dict(raw))["name"]
        langs = [(code, self.locales.get(code, {}).get("language_name", code)) for code in raw.get("languages", [])]
        html = views.layout(t, doctor=doctor, active=active, body=body, csrf=self.auth.session(sid).csrf, flash=flash, lang=lang,
                            langs=langs, title=title)
        return web.Response(text=html, content_type="text/html", status=status)

    def _flash(self, request, raw: dict):
        t, _ = self._t(raw)
        for key, kind in (("saved", "ok"), ("undone", "ok"), ("undo_none", "error")):
            if key in request.query:
                return kind, t(key)
        return None

    async def _save(self, raw: dict) -> str | None:
        """Save in a worker thread (validation + site rebuild must not block the bot). Returns an error text."""
        try:
            await asyncio.get_running_loop().run_in_executor(None, self.store.save, raw)
            return None
        except ConfigError as err:
            return str(err)

    # ---------- middleware ----------
    @web.middleware
    async def security(self, request: web.Request, handler):
        is_admin = request.path.startswith("/admin")
        private = is_admin or request.path == "/setup"
        if is_admin and request.path not in OPEN:
            sid = request.cookies.get(COOKIE)
            if not self.auth.session(sid):
                return self._headers(self.access.closed(), True)
            if request.method == "POST":
                data = await request.post()
                if not self.auth.check_csrf(sid, data.get("csrf")):
                    return self._headers(web.Response(text="Forbidden", status=403), True)
                request[FORM] = data
        resp = await handler(request)
        if resp.prepared:                     # a stream (website chat) sets its own headers before it starts
            return resp
        return self._headers(resp, private)

    @staticmethod
    def _headers(resp: web.StreamResponse, admin: bool) -> web.StreamResponse:
        resp.headers["X-Content-Type-Options"] = "nosniff"
        resp.headers["Content-Security-Policy"] = ADMIN_CSP if admin else SITE_CSP
        resp.headers["Referrer-Policy"] = "no-referrer" if admin else "strict-origin-when-cross-origin"
        resp.headers["X-Frame-Options"] = "DENY"
        if admin:
            resp.headers["Cache-Control"] = "no-store"
        return resp

    # ---------- logout / undo (login: access.py) ----------
    async def logout(self, request: web.Request):
        self.auth.logout(request.cookies.get(COOKIE))
        resp = web.HTTPSeeOther("/")
        resp.del_cookie(COOKIE, path="/admin")
        raise resp

    async def undo(self, request: web.Request):
        back = str(request[FORM].get("back", ""))          # "Undo" next to a removed row goes back to that page
        if back not in {views.href(s) for s in views.SECTIONS}:
            back = "/admin/"
        try:
            await asyncio.get_running_loop().run_in_executor(None, self.store.undo)
            raise web.HTTPSeeOther(f"{back}?undone=1")
        except ConfigError:
            raise web.HTTPSeeOther(f"{back}?undo_none=1")

    # ---------- pages ----------
    async def language(self, request: web.Request):
        """Panel language from the header switch: saves owner_language (the bot's messages to the doctor follow it too)
        and goes back to the page it came from. Only the clinic's languages; only admin pages as the way back."""
        data, raw = request[FORM], self.store.load_raw()
        code = str(data.get("lang", ""))
        if code not in raw.get("languages", []):
            raise web.HTTPBadRequest(text="unknown language")
        back = str(data.get("back", ""))
        if back not in {views.href(s) for s in views.SECTIONS}:
            back = "/admin/"
        if raw.get("owner_language") != code:
            raw["owner_language"] = code
            problem = await self._save(raw)
            if problem:
                raise web.HTTPBadRequest(text=problem)
        raise web.HTTPSeeOther(back)

    async def script(self, request: web.Request):
        name = request.match_info.get("name", "admin")         # admin.js (language tabs) or dirty.js (unsaved changes)
        return web.FileResponse(Path(__file__).parent / "static" / f"{name}.js", headers={"Content-Type": "text/javascript; charset=utf-8"})

    def _now(self, c: dict) -> datetime:
        if self.clock:
            return self.clock()
        return datetime.now(ZoneInfo(c["timezone"])).replace(tzinfo=None, second=0, microsecond=0)

    async def dashboard(self, request: web.Request):
        raw = self.store.load_raw()
        t, lang = self._t(raw)
        c = resolve(self.store.with_plan(raw))
        now = self._now(c)
        try:
            data = overview(self.db, c, now, lang)
        except Exception:                     # the Overview must never take the panel down
            log.exception("Overview data failed")
            data = overview(None, c, now, lang)
        weekdays = self._weekdays(lang)
        body = views.dashboard(t, data, plan=c["package"], plan_info=c, ads_in_plan=enabled(c, "campaigns"), health=self.health() if self.health else None,
                               versions=len(self.store.versions()), csrf=self.auth.session(request.cookies.get(COOKIE)).csrf,
                               now=now, weekdays=weekdays, bot=str(c.get("telegram_bot_username") or "").lstrip("@"))
        if not self.access.password.exists():
            body = views.password_notice(t) + body
        return self._page(request, raw, "dashboard", body, self._flash(request, raw))

    # ---------- bookings ----------
    def _weekdays(self, lang: str) -> list[str]:
        return self.locales.get(lang, self.locales["en"]).get("weekdays_short") or self.locales["en"]["weekdays_short"]

    async def bookings(self, request: web.Request):
        raw = self.store.load_raw()
        t, lang = self._t(raw)
        c = resolve(dict(raw))
        now = self._now(c)
        first = parse_day(request.query.get("from"), now.date())
        flash = None
        if request.query.get("done") in ("add", "told", "confirm", "cancel", "cancel_call", "visited", "no_show", "undo"):
            flash = ("ok", t("bk_done_" + request.query["done"]))
        elif request.query.get("err") in ("bk_gone", "bk_read_only", "bk_reason_long", "bk_undo_gone", "bk_undo_taken", "bk_undo_past"):
            flash = ("error", t(request.query["err"]))
        try:
            days, changes, closed = self.desk.days(c, lang, first, now), self.desk.changes(c, lang), self.desk.closed_days(c, lang, now)
            has_db = self.desk.db is not None
        except Exception:                     # a broken database must not take the panel down
            log.exception("Bookings list failed")
            days, changes, closed, has_db = [], [], [], False
        body = views.bookings(t, days, changes, closed, first=first, today=now.date(), csrf=self.auth.session(request.cookies.get(COOKIE)).csrf,
                              weekdays=self._weekdays(lang), has_db=has_db, can_edit=self.desk.can_edit and has_db, reason_max=REASON_MAX)
        return self._page(request, raw, "bookings", body, flash)

    def _back_to_bookings(self, form, **query) -> web.HTTPSeeOther:
        raw = self.store.load_raw()
        first = parse_day(form.get("from"), self._now(resolve(dict(raw))).date())
        anchor = f"#b{query.pop('appt')}" if query.get("appt") else ""
        query.pop("appt", None)
        qs = "&".join(f"{k}={v}" for k, v in {"from": first.isoformat(), **query}.items())
        return web.HTTPSeeOther(f"/admin/bookings?{qs}{anchor}")

    async def booking_action(self, request: web.Request):
        form = request[FORM]
        appt, action = str(form.get("appt", "")), str(form.get("do", ""))
        if not appt.isdigit():
            raise web.HTTPBadRequest()
        try:
            done = await self.desk.act(int(appt), action, self._now(resolve(self.store.load_raw())), str(form.get("reason", "")))
        except ActionError as err:
            raise self._back_to_bookings(form, err=str(err), appt=appt)
        raise self._back_to_bookings(form, done=done, appt=appt)

    async def booking_tell(self, request: web.Request):
        """Tell the patients who are booked on a closed day."""
        try:
            day = date.fromisoformat(str(request[FORM].get("day", "")))
        except ValueError:
            raise web.HTTPBadRequest() from None
        try:
            raise await self._tell({day})
        except ActionError as err:
            raise web.HTTPSeeOther(f"/admin/bookings?err={err}")

    async def _tell(self, days: set[date]) -> web.HTTPSeeOther:
        told = await self.desk.tell(days)
        return web.HTTPSeeOther(f"/admin/bookings?from={min(days).isoformat()}" + ("&done=told" if told else ""))

    async def booking_new(self, request: web.Request):
        """Add a booking. "Show free times" posts the same form, so nothing typed is lost (and no name lands in a URL)."""
        if not self.desk.can_edit:
            raise web.HTTPSeeOther("/admin/bookings?err=bk_read_only")
        raw = self.store.load_raw()
        t, lang = self._t(raw)
        c = resolve(dict(raw))
        now = self._now(c)
        form = request[FORM] if request.method == "POST" else request.query
        op, errors = str(form.get("op", "add")), {}
        if request.method == "POST" and op == "add":
            try:
                new = self.desk.add(form, now)
            except AddError as err:
                errors = err.errors
            else:
                raise web.HTTPSeeOther(f'/admin/bookings?from={self.db.get(new)["start"][:10]}&done=add#b{new}')
        services = [(s["id"], f'{text(s["name"], lang, c["default_language"])} ({s["duration"]} {t("add_minutes")})') for s in c["services"]]
        draft = {k: str(form.get(k, "")) for k in ("service", "time", "name", "phone")}
        if draft["service"] not in dict(services):
            draft["service"] = services[0][0]
        asked = op.removeprefix("day:") if op.startswith("day:") else form.get("day")
        day = parse_day(asked, now.date()) if asked else (self.desk.next_free(draft["service"], now.date() - timedelta(days=1), now) or now.date())
        free = self.desk.free(draft["service"], day, now)
        body = views.booking_new(t, services, draft, errors, day=day, free=free, today=now.date(), weekdays=self._weekdays(lang),
                                 next_day=None if free else self.desk.next_free(draft["service"], day, now),
                                 csrf=self.auth.session(request.cookies.get(COOKIE)).csrf)
        return self._page(request, raw, "bookings", body, ("error", t("errors_found")) if errors else None, 400 if errors else 200,
                          title=t("add_title"))

    async def booking_undo(self, request: web.Request):
        form = request[FORM]
        change = str(form.get("change", ""))
        if not change.isdigit():
            raise web.HTTPBadRequest()
        try:
            await self.desk.undo(int(change), self._now(resolve(self.store.load_raw())))
        except ActionError as err:
            raise self._back_to_bookings(form, err=str(err))
        raise self._back_to_bookings(form, done="undo")

    async def section(self, request: web.Request):
        name = request.match_info["section"]
        raw = self.store.load_raw()
        if request.method == "POST":
            return await self._submit(request, name, raw, request[FORM])
        opened = request.query.get("open", "")
        q = request.query
        removed = {k: int(q[k]) for k in ("sym", "ads", "booked") if q.get(k, "").isdigit()} if "removed" in q else None
        return self._render(request, name, raw, self._values(name, raw), {}, self._flash(request, raw),
                            opened=int(opened) if opened.isdigit() else None, removed=removed)

    def _values(self, name: str, raw: dict) -> F.SimpleForm:
        c, langs = resolve(dict(raw), fill=False), raw["languages"]     # empty translations stay empty in the forms
        d: dict = {}
        if name == "profile":
            doc = raw.get("doctor", {})
            for key, src in (("name", doc.get("name")), ("title", doc.get("title")), ("bio", doc.get("bio"))):
                for lang in langs:
                    d[f"{key}_{lang}"] = (src or {}).get(lang, "")
            d["since"] = str(doc.get("practising_since", ""))
            d["edu_year"] = [str(x["year"]) for x in doc.get("education", [])]
            for lang in langs:
                d[f"edu_text_{lang}"] = [x["text"].get(lang, "") for x in doc.get("education", [])]
        elif name == "contacts":
            d.update(phone=c.get("phone", ""), map_url=c.get("map_url", ""), telegram_bot_username=c.get("telegram_bot_username", ""))
            for lang in langs:
                d[f"address_{lang}"] = (c.get("address") or {}).get(lang, "")
        elif name == "hours":
            for day in DAYS:
                h = c["hours"].get(day)
                d.update({f"{day}_open": h[0] if h else "", f"{day}_close": h[1] if h else "", f"{day}_closed": "" if h else "on"})
            br = (c.get("breaks") or [[]])[0] if c.get("breaks") else []
            d.update(break_start=br[0] if br else "", break_end=br[1] if br else "")
            by_day = c.get("breaks_by_day")
            d["break_same"] = "" if isinstance(by_day, dict) else "on"
            for day in DAYS:
                own = (by_day or {}).get(day) if isinstance(by_day, dict) else c.get("breaks")
                first = (own or [[]])[0] if own else []
                d.update({f"{day}_break_start": first[0] if first else "", f"{day}_break_end": first[1] if first else ""})
            offs = c.get("days_off", [])
            d.update(off_from=[x["from"] for x in offs], off_to=[x.get("to", "") for x in offs], off_note=[x.get("note", "") for x in offs])
        elif name == "chat":
            wc = web_chat_settings(c)
            d["enabled"] = "on" if wc["enabled"] else ""
            for lang in langs:
                d[f"greeting_{lang}"] = wc["greeting"].get(lang, "")
        elif name == "prices":
            for code in c["currency"].get("display", []):
                if code != c["currency"]["base"]:
                    d[f"rate_{code}"] = str(c["currency"].get("rates", {}).get(code, ""))
        return F.SimpleForm(d)

    def _render(self, request, name: str, raw: dict, values, errors: dict, flash=None, status: int = 200, active_lang=None,
                add: bool = False, opened: int | None = None, removed: dict | None = None):
        t, lang = self._t(raw)
        c, langs = resolve(self.store.with_plan(raw), fill=False), raw["languages"]
        main = raw.get("default_language") or langs[0]
        csrf = self.auth.session(request.cookies.get(COOKIE)).csrf
        get = lambda n, default="": values.get(n, default) or default  # noqa: E731
        tabs = lambda form: views.lang_tabs(t, langs, main, missing_translations(form, langs, main), active_lang)  # noqa: E731
        if name == "profile":
            body = views.profile(t, langs, get, lambda n: list(values.getall(n, [])), errors, csrf, tabs=tabs(values),
                                 add=add, opened=opened)
        elif name == "contacts":
            body = views.contacts(t, langs, get, errors, csrf, tabs=tabs(values))
        elif name == "hours":
            rows = F.day_off_rows(values) if values.getall("off_from", []) else []
            body = views.hours(t, self.locales[lang]["weekdays_short"], get, errors, csrf, days_off=rows)
        elif name == "services":
            rows = (service_rows(values, langs) if values.getall("service_id", []) else
                    [{"id": s["id"], "price": s["price"], "duration": s["duration"], "name": s["name"], "description": s.get("description", {})}
                     for s in c["services"]])
            as_form = F.SimpleForm({f"{k}_{x}": [r[col].get(x, "") for r in rows] for k, col in (("name", "name"), ("desc", "description"))
                                    for x in langs})
            body = views.services(t, langs, rows, c["currency"]["base"], errors, csrf, tabs=tabs(as_form), add=add, opened=opened)
        elif name == "appearance":
            body = views.appearance(t, profession=c.get("profession", "dental"), specialty=c.get("specialty", ""), theme=c.get("theme", "clinical"),
                                    langs=c["languages"], available=sorted(self.locales), default_language=c["default_language"],
                                    names={k: v["language_name"] for k, v in self.locales.items()}, owner_lang=lang, errors=errors, csrf=csrf)
        elif name == "prices":
            codes = [x for x in c["currency"].get("display", []) if x != c["currency"]["base"]]
            body = views.prices(t, base=c["currency"]["base"], codes=codes, get=get, errors=errors, csrf=csrf)
        elif name == "chat":
            body = views.chat(t, langs, get, errors, csrf, in_plan=enabled(c, "web_chat"), tabs=tabs(values))
        elif name == "campaigns":
            body = views.campaigns(t, self.campaign_rows(request, c, lang), [(s["id"], text(s["name"], lang)) for s in c["services"]],
                                   get, errors, csrf, in_plan=enabled(c, "campaigns"))
        elif name == "media":
            doc = raw.get("doctor", {})
            body = views.media(t, photo=doc.get("photo") or None, video=doc.get("video") or None, errors=errors, csrf=csrf,
                               video_in_plan=enabled(c, "video"))
        else:
            raise web.HTTPNotFound()
        if errors and not flash:
            flash = ("error", t("errors_found"))
        if removed is not None:               # a removed row comes back with the version history's Undo
            extra = "".join(f'<br><span class="undo-bar__more">{views.e(t("list_removed_" + k).replace("{n}", str(n)))}</span>'
                            for k, n in removed.items() if n)
            body = (f'<form class="undo-bar" method="post" action="/admin/undo" role="status"><input type="hidden" name="csrf" value="{csrf}">'
                    f'<input type="hidden" name="back" value="{views.href(name)}"><span>{views.e(t("list_removed"))}{extra}</span>'
                    f'<button class="btn btn--secondary btn--small">{views.e(t("undo"))}</button></form>') + body
        return self._page(request, raw, name, body, flash, status)

    def _copy(self, request, name: str, raw: dict, data, target: str):
        """"Copy from the main language": the same page again, with the target language's empty fields filled from the
        main language and nothing saved, so the doctor can translate and then press Save."""
        t, _ = self._t(raw)
        main = raw.get("default_language") or raw["languages"][0]
        if target not in raw["languages"] or target == main:
            raise web.HTTPBadRequest(text="unknown language")
        values = F.SimpleForm(F.copy_from_main(data, target, main))
        flash = ("ok", t("lang_copied").replace("{lang}", target.upper()).replace("{main}", main.upper()))
        return self._render(request, name, raw, values, {}, flash, active_lang=target)

    @staticmethod
    def campaign_rows(request, c: dict, lang: str) -> list[dict]:
        """Each campaign with its two links. The website link uses the address this panel was opened at (the bot's server
        also serves the site); behind a proxy, X-Forwarded-Proto/Host give the public one."""
        proto = request.headers.get("X-Forwarded-Proto", request.scheme).split(",")[0].strip()
        host = request.headers.get("X-Forwarded-Host", request.host).split(",")[0].strip()
        bot = str(c.get("telegram_bot_username") or "").lstrip("@")
        names = {s["id"]: text(s["name"], lang) for s in c["services"]}
        rows = []
        for x in c.get("campaigns", []):
            start = (f"book_{x['service']}-c-{x['code']}" if x.get("service") else f"c-{x['code']}")
            rows.append({"code": x["code"], "name": x["name"], "service_name": names.get(x.get("service"), ""),
                         "site": f"{proto}://{host}/?c={x['code']}", "bot": f"https://t.me/{bot}?start={start}" if bot else None})
        return rows

    async def _submit(self, request, name: str, raw: dict, data):
        copy_to = data.get("copy_lang")
        if copy_to is not None and name in ("profile", "contacts", "services", "chat"):
            return self._copy(request, name, raw, data, str(copy_to))
        after, closing = "", str(data.get("closing", ""))
        if closing == "back":                  # from "patients are booked on these days": the form again, as it was typed
            return self._render(request, name, raw, data, {})
        if data.get("list_op") is not None:
            op = lists.parse(data.get("list_op")) if name in LIST_COLUMNS else None
            if op is None:
                raise web.HTTPBadRequest(text="unknown list action")
            kind, index = op
            if kind == "add":                  # one empty row, open; nothing to save until it is filled in
                return self._render(request, name, raw, data, {}, add=True)
            data, moved = lists.apply(data, LIST_COLUMNS[name](raw["languages"]), kind, index)
            after = "&removed=1" if kind == "remove" else (f"&open={moved}#{LIST_ANCHOR[name]}-{moved}" if moved is not None else "")
        if name == "profile":
            new, errors = F.apply_profile(raw, data)
        elif name == "contacts":
            new, errors = F.apply_contacts(raw, data)
        elif name == "hours":
            new, errors = F.apply_hours(raw, data)
        elif name == "services":
            before = resolve(dict(raw))
            new, errors = F.apply_services(raw, before["services"], data, before.get("symptoms", []))
            if not errors and after.startswith("&removed"):
                fx = F.removal_effects(before, new)
                booked = self.db.future_bookings(fx["ids"], self._now(before)) if (self.db and fx["ids"]) else 0
                after += "".join(f"&{k}={v}" for k, v in (("sym", fx["symptoms"]), ("ads", fx["ads"]), ("booked", booked)) if v)
        elif name == "appearance":
            new, errors = F.apply_appearance(raw, data, sorted(self.locales))
        elif name == "prices":
            new, errors = F.apply_prices(raw, data)
        elif name == "chat":
            new, errors = F.apply_chat(raw, data)
        elif name == "campaigns":
            if not data.get("remove") and not self._in_plan(raw, "campaigns"):      # removing is always possible
                return self._render(request, name, raw, data, {}, status=403)
            new, errors = F.apply_campaigns(raw, data, [s["id"] for s in resolve(dict(raw))["services"]])
        else:
            raise web.HTTPNotFound()
        if errors:
            return self._render(request, name, raw, data, errors, status=400)
        closed = self._about_to_close(raw, new) if name == "hours" else []
        if closed and closing not in (("tell", "only") if self.desk.can_edit else ("only",)):
            t, lang = self._t(raw)
            body = views.hours_closing(t, closed, [(k, str(v)) for k, v in data.items() if k not in ("csrf", "closing")],
                                       can_tell=self.desk.can_edit, weekdays=self._weekdays(lang),
                                       csrf=self.auth.session(request.cookies.get(COOKIE)).csrf)
            return self._page(request, raw, name, body, title=t("cl_ask_title"))
        problem = await self._save(new)
        if problem:
            t, _ = self._t(raw)
            return self._render(request, name, raw, data, {}, ("error", t("err_config").replace("{msg}", problem)), status=400)
        if closed and closing == "tell":
            raise await self._tell({d["day"] for d in closed})
        if after.startswith("&removed"):
            raise web.HTTPSeeOther(f"/admin/{name}?{after[1:]}")
        raise web.HTTPSeeOther(f"/admin/{name}?saved=1{after}")

    def _about_to_close(self, raw: dict, new: dict) -> list[dict]:
        """Bookings on days that this save would close."""
        before, after = resolve(dict(raw)), resolve(new)
        try:
            return self.desk.about_to_close(before, after, self._t(raw)[1], self._now(before))
        except sqlite3.Error:                  # a broken database must not stop the doctor from saving the hours
            log.exception("Could not look for bookings on the closed days")
            return []

    def _in_plan(self, raw: dict, feature: str) -> bool:
        return enabled(resolve(self.store.with_plan(raw)), feature)

    # ---------- uploads ----------
    async def upload(self, request: web.Request):
        kind = request.match_info["kind"]
        raw = self.store.load_raw()
        if kind == "video" and not self._in_plan(raw, "video"):
            return self._render(request, "media", raw, F.SimpleForm({}), {}, status=403)
        f = request[FORM].get("file")
        content = f.file.read(VIDEO_MAX + 1) if hasattr(f, "file") else b""
        ext, err = check(kind, content)
        if err:
            return self._render(request, "media", raw, F.SimpleForm({}), {kind: err}, status=400)
        self.uploads.mkdir(parents=True, exist_ok=True)
        for old in self.uploads.glob(f"{kind}.*"):
            old.unlink()
        (self.uploads / f"{kind}.{ext}").write_bytes(content)
        raw = dict(raw)
        raw["doctor"] = {**raw.get("doctor", {}), kind: f"media/{kind}.{ext}"}
        problem = await self._save(raw)
        raise web.HTTPSeeOther("/admin/media?saved=1" if not problem else "/admin/media")

    async def remove_media(self, request: web.Request):
        kind = request[FORM].get("kind")
        if kind not in ("photo", "video"):
            raise web.HTTPBadRequest()
        raw = dict(self.store.load_raw())
        raw["doctor"] = {**raw.get("doctor", {}), kind: ""}
        for old in self.uploads.glob(f"{kind}.*"):
            old.unlink()
        await self._save(raw)
        raise web.HTTPSeeOther("/admin/media?saved=1")

    # ---------- public site and health ----------
    async def to_dashboard(self, request: web.Request):
        raise web.HTTPFound("/admin/")

    async def index(self, request: web.Request):
        page = self.site_dir / "index.html"
        if not page.is_file():
            return web.Response(text="The website is being built.", status=503)
        return web.FileResponse(page, headers={"Cache-Control": "no-cache"})

    async def health_json(self, request: web.Request):
        if not self.health:
            raise web.HTTPNotFound()
        status = self.health()["status"]       # anyone can open this address, so it gives no details
        return web.json_response({"status": status}, status=200 if status == "ok" else 503)

    def app(self) -> web.Application:
        app = web.Application(middlewares=[self.security], client_max_size=VIDEO_MAX + 1024 * 1024)
        self.access.register(app)
        app.router.add_post("/admin/logout", self.logout)
        app.router.add_post("/admin/undo", self.undo)
        app.router.add_get("/admin/", self.dashboard)
        app.router.add_get("/admin", self.to_dashboard)
        app.router.add_post("/admin/media/remove", self.remove_media)
        app.router.add_post(r"/admin/media/{kind:photo|video}", self.upload)
        app.router.add_post("/admin/language", self.language)
        app.router.add_get(r"/admin/{name:admin|dirty}.js", self.script)
        app.router.add_get("/admin/bookings", self.bookings)
        app.router.add_route("*", "/admin/bookings/new", self.booking_new)
        app.router.add_post("/admin/bookings/action", self.booking_action)
        app.router.add_post("/admin/bookings/undo", self.booking_undo)
        app.router.add_post("/admin/bookings/tell", self.booking_tell)
        app.router.add_route("*", r"/admin/{section:[a-z]+}", self.section)
        app.router.add_get("/health", self.health_json)
        if self.chat is not None:
            from .chat import ChatRoutes
            ChatRoutes(self.chat).register(app)
        if self.setup is not None:
            self.setup.register(app)
        app.router.add_get("/", self.index)
        if self.site_dir.is_dir():
            app.router.add_static("/", self.site_dir, show_index=False, follow_symlinks=False)
        return app


def missing_translations(form, langs: list[str], main: str) -> dict[str, int]:
    """For each language, how many fields have a main-language text but are empty in that language. Reads every
    <field>_<main> field of the form (repeated fields count once per row)."""
    keys = form.data if isinstance(form, F.SimpleForm) else list(dict.fromkeys(form.keys()))
    out = {x: 0 for x in langs if x != main}
    for key in keys:
        if not key.endswith(f"_{main}"):
            continue
        base = key[: -len(main)]
        for i, text_ in enumerate(form.getall(key, [])):
            if not str(text_).strip():
                continue
            for x in out:
                other = form.getall(base + x, [])
                if i >= len(other) or not str(other[i]).strip():
                    out[x] += 1
    return out


LIST_ANCHOR = {"services": "svc", "profile": "edu"}
# the columns of each editable list (bot/admin/lists.py): one value per row in each
LIST_COLUMNS = {
    "services": lambda langs: ["service_id", "price", "duration"] + [f"name_{x}" for x in langs] + [f"desc_{x}" for x in langs],
    "profile": lambda langs: ["edu_year"] + [f"edu_text_{x}" for x in langs],
}


def service_rows(form, langs: list[str]) -> list[dict]:
    """The services as the doctor typed them (after "copy from the main language"), without the empty new row."""
    col = lambda name: list(form.getall(name, []))  # noqa: E731
    ids, prices, durations = col("service_id"), col("price"), col("duration")
    names = {x: col(f"name_{x}") for x in langs}
    descs = {x: col(f"desc_{x}") for x in langs}
    at = lambda xs, i: xs[i] if i < len(xs) else ""  # noqa: E731
    rows = []
    for i, sid in enumerate(ids):
        row = {"id": sid, "price": at(prices, i), "duration": at(durations, i) or "30", "open": True,
               "name": {x: at(names[x], i) for x in langs}, "description": {x: at(descs[x], i) for x in langs}}
        if sid or any(row["name"].values()):
            rows.append(row)
    return rows
