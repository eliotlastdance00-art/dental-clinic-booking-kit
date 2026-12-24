"""Getting into the admin panel: the bot's one-time link, the password, and the page that changes the password."""
from __future__ import annotations

import asyncio
from html import escape as e

from aiohttp import web

from ..admin.auth import SESSION_TTL, Auth
from ..admin.password import LoginLink, Password, PasswordError, TryLimit
from . import views
from .chat import client_ip

COOKIE = "adm"
FORM = web.RequestKey("form", object)   # the parsed POST body, read once by the CSRF check
LOGIN, NEW_PASSWORD = "/admin/login", "/admin/new-password"
OPEN = {LOGIN, NEW_PASSWORD}            # the only admin addresses without a session
MAX_FORM = 8 * 1024
MAX_WAITING = 10                        # slow password checks in the queue; more than that is an attack


class Busy(Exception):
    """Too many wrong tries from this address, or too many checks at once."""


class Access:
    def __init__(self, admin, auth: Auth, password: Password, link: LoginLink):
        self.admin, self.auth, self.password, self.link = admin, auth, password, link      # admin: AdminApp, for texts and pages
        self.limit = TryLimit()
        self._one_at_a_time = asyncio.Lock()          # each check takes 32 MB: many logins must not fill the memory
        self._waiting = 0

    def register(self, app: web.Application) -> None:
        app.router.add_get(LOGIN, self.login_page)
        app.router.add_post(LOGIN, self.login)
        app.router.add_get(NEW_PASSWORD, self.new_page)
        app.router.add_post(NEW_PASSWORD, self.new_password)
        app.router.add_get("/admin/password", self.change_page)
        app.router.add_post("/admin/password", self.change)

    # ---------- helpers ----------
    async def _slow(self, work, *args):
        if self._waiting >= MAX_WAITING:
            raise Busy()
        self._waiting += 1
        try:
            async with self._one_at_a_time:
                return await asyncio.to_thread(work, *args)
        finally:
            self._waiting -= 1

    async def _check(self, request: web.Request, password: str) -> bool:
        address = client_ip(request)

        def check() -> bool:      # one at a time, so tries sent together are counted like tries sent one by one
            if self.limit.blocked(address):
                raise Busy()
            ok = self.password.check(password)
            self.limit.clear(address) if ok else self.limit.wrong(address)
            return ok
        return await self._slow(check)

    async def _form(self, request: web.Request):
        """These forms are open to everyone, so a large body is refused before it is read."""
        if request.content_length is None or request.content_length > MAX_FORM:
            raise web.HTTPRequestEntityTooLarge(max_size=MAX_FORM, actual_size=request.content_length or 0)
        return await request.post()

    def _enter(self, by_link: bool) -> web.HTTPSeeOther:
        resp = web.HTTPSeeOther("/admin/")
        resp.set_cookie(COOKIE, self.auth.open(by_link), max_age=int(SESSION_TTL.total_seconds()), httponly=True, samesite="Strict",
                        secure=self.admin.secure_cookie, path="/admin")
        return resp

    def _outside(self, title: str, body: str, error: str | None, status: int) -> web.Response:
        """A page without the menu, for someone who is not logged in."""
        t, lang = self.admin._t(self.admin.store.load_raw())
        flash = f'<div class="flash flash--error" role="alert">{e(t(error))}</div>' if error else ""
        return web.Response(text=views.outside_page(t, t(title), flash + body, lang), content_type="text/html", status=status)

    # ---------- login ----------
    def closed(self, error: str | None = None, status: int = 403) -> web.Response:
        """What a visitor without a session sees on every admin address: the password form, when there is a password."""
        t, _ = self.admin._t(self.admin.store.load_raw())
        return self._outside("login_title", views.login_form(t) if self.password.exists() else f'<p>{e(t("login_link_only"))}</p>', error, status)

    async def login_page(self, request: web.Request):
        token = request.query.get("t")
        if token is None:
            return self.closed(status=200)
        if not self.auth.redeem(token):
            return self.closed("login_expired")
        raise self._enter(by_link=True)

    async def login(self, request: web.Request):
        data = await self._form(request)
        try:
            ok = self.password.exists() and await self._check(request, str(data.get("password", "")))
        except Busy:
            return self.closed("login_blocked", 429)
        if not ok:
            return self.closed("login_wrong")
        raise self._enter(by_link=False)

    # ---------- the first password, with the provider's link ----------
    def _new_form(self, token: str, errors: dict[str, str], status: int = 200) -> web.Response:
        t, _ = self.admin._t(self.admin.store.load_raw())
        return self._outside("pw_start_title", views.new_password_form(t, NEW_PASSWORD, token, errors), None, status)

    async def new_page(self, request: web.Request):
        """Opening the link does not use it up: messengers open links by themselves to show a preview."""
        token = request.query.get("t", "")
        return self._new_form(token, {}) if self.link.valid(token) else self.closed("pw_link_expired")

    async def new_password(self, request: web.Request):
        data = await self._form(request)
        token = str(data.get("t", ""))
        if not self.link.valid(token):
            return self.closed("pw_link_expired")
        errors = await self._save(data)
        if errors:
            return self._new_form(token, errors, 400)
        self.link.use(token)
        self.auth.close_others(None)
        raise self._enter(by_link=False)

    async def _save(self, data) -> dict[str, str]:
        new = str(data.get("new", ""))
        if new != str(data.get("repeat", "")):
            return {"repeat": "pw_repeat"}
        try:
            await self._slow(self.password.set, new)
        except PasswordError as err:
            return {"new": str(err)}
        except Busy:
            return {"new": "pw_busy"}
        return {}

    # ---------- the page in the panel ----------
    def _needs_current(self, request: web.Request) -> bool:
        """A login by link proves as much as the password does, so a forgotten password can be replaced after one."""
        return self.password.exists() and not self.auth.session(request.cookies.get(COOKIE)).by_link

    def _change_form(self, request, errors: dict[str, str], flash=None, status: int = 200) -> web.Response:
        raw = self.admin.store.load_raw()
        t, _ = self.admin._t(raw)
        csrf = self.auth.session(request.cookies.get(COOKIE)).csrf
        body = views.password_page(t, csrf, errors, current=self._needs_current(request), exists=self.password.exists())
        return self.admin._page(request, raw, "password", body, flash, status)

    async def change_page(self, request: web.Request):
        t, _ = self.admin._t(self.admin.store.load_raw())
        return self._change_form(request, {}, ("ok", t("pw_saved")) if "saved" in request.query else None)

    async def change(self, request: web.Request):
        data, errors = request[FORM], {}
        if self._needs_current(request):
            try:
                if not await self._check(request, str(data.get("current", ""))):
                    errors = {"current": "pw_wrong"}
            except Busy:
                errors = {"current": "pw_busy"}
        errors = errors or await self._save(data)
        if errors:
            t, _ = self.admin._t(self.admin.store.load_raw())
            return self._change_form(request, errors, ("error", t("errors_found")), 400)
        self.auth.close_others(request.cookies.get(COOKIE))
        raise web.HTTPSeeOther("/admin/password?saved=1")
