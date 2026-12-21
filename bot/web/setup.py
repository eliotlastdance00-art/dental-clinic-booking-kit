"""First run: no bot token yet. A setup page (opened with a one-time code printed on the server console) takes the
BotFather token, checks it with Telegram getMe, stores it in data/secrets.json and restarts into the full bot.
The page also prepares the /claim code the doctor sends to the bot to become its owner."""
from __future__ import annotations

import asyncio
import logging
import secrets as _secrets
from html import escape as e
from typing import Awaitable, Callable

from aiohttp import ClientSession, ClientTimeout, web

from ..admin.secrets import TOKEN_RE, ClaimCode, Secrets
from ..admin.store import SettingsStore
from ..config import ConfigError
from . import views
from .server import ADMIN_CSP, _locales

log = logging.getLogger("dental-bot")
GetMe = Callable[[str], Awaitable[str | None]]


async def telegram_get_me(token: str) -> str | None:
    """The bot's username if Telegram accepts the token, otherwise None."""
    try:
        async with ClientSession(timeout=ClientTimeout(total=15)) as s:
            async with s.get(f"https://api.telegram.org/bot{token}/getMe") as r:
                data = await r.json(content_type=None)
        return data["result"]["username"] if data.get("ok") else None
    except Exception as ex:  # network down, Telegram blocked, bad JSON
        log.warning("Telegram getMe failed: %s", type(ex).__name__)
        return None


class SetupApp:
    def __init__(self, store: SettingsStore, secrets: Secrets, *, get_me: GetMe = telegram_get_me,
                 on_done: Callable[[], None] | None = None):
        self.store, self.secrets, self.get_me, self.on_done = store, secrets, get_me, on_done
        self.code = _secrets.token_urlsafe(24)      # printed on the console; whoever has it controls the setup
        self.locales = _locales()
        self.finished = False

    def link(self, base: str) -> str:
        return f"{base.rstrip('/')}/setup?code={self.code}"

    def _t(self):
        raw = self.store.load_raw()
        lang = raw.get("owner_language", raw.get("default_language", "en"))
        texts = self.locales.get(lang, self.locales["en"])["setup"]
        return (lambda k: texts.get(k) or self.locales["en"]["setup"][k]), lang

    def _html(self, body: str, status: int = 200) -> web.Response:
        t, lang = self._t()
        page = (f'<!doctype html><html lang="{e(lang)}"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">'
                f'<meta name="robots" content="noindex"><title>{e(t("title"))}</title><style>{views.CSS}</style></head><body><main>'
                f'<h1>{e(t("title"))}</h1>{body}</main></body></html>')
        resp = web.Response(text=page, content_type="text/html", status=status)
        resp.headers.update({"Content-Security-Policy": ADMIN_CSP, "Cache-Control": "no-store", "X-Content-Type-Options": "nosniff",
                             "Referrer-Policy": "no-referrer", "X-Frame-Options": "DENY"})
        return resp

    def _form(self, error: str | None = None, token: str = "") -> str:
        t, _ = self._t()
        err = f'<span class="err" id="err-token">{e(error)}</span>' if error else ""
        inv = ' aria-invalid="true" aria-describedby="err-token"' if error else ""
        steps = "".join(f"<li>{e(t(k))}</li>" for k in ("step1", "step2", "step3"))
        return (f'<div class="card"><ol>{steps}</ol></div>'
                f'<form method="post" action="/setup"><input type="hidden" name="code" value="{e(self.code)}">'
                f'<div class="field"><label for="token">{e(t("token_label"))}</label>'
                f'<input type="text" id="token" name="token" autocomplete="off" spellcheck="false" value="{e(token)}"{inv}>'
                f'<span class="hint">{e(t("token_hint"))}</span>{err}</div>'
                f'<button class="btn btn--primary" type="submit">{e(t("check"))}</button></form>')

    def _authorised(self, code: str | None) -> bool:
        return not self.finished and bool(code) and _secrets.compare_digest(self.code, code)

    async def page(self, request: web.Request):
        t, _ = self._t()
        if not self._authorised(request.query.get("code")):
            return self._html(f'<div class="card"><p>{e(t("closed"))}</p></div>', 403)
        return self._html(self._form())

    async def submit(self, request: web.Request):
        t, _ = self._t()
        data = await request.post()
        if not self._authorised(data.get("code")):
            return self._html(f'<div class="card"><p>{e(t("closed"))}</p></div>', 403)
        token = str(data.get("token", "")).strip()
        if not TOKEN_RE.match(token):
            return self._html(self._form(t("bad_format")), 400)
        username = await self.get_me(token)
        if not username:
            return self._html(self._form(t("rejected")), 400)
        raw = self.store.load_raw()
        raw["telegram_bot_username"] = username
        try:
            self.store.save(raw)
        except ConfigError as err:
            return self._html(self._form(str(err)), 400)
        claim = ClaimCode()
        self.secrets.update(telegram_token=token, claim_code=claim.code, claim_expires=claim.expires.isoformat())
        self.finished = True
        if self.on_done:
            asyncio.get_running_loop().call_later(1.0, self.on_done)   # restart into the full bot after this page is sent
        body = (f'<div class="flash flash--ok">{e(t("done").replace("{bot}", "@" + username))}</div>'
                f'<div class="card"><p>{e(t("claim"))}</p><p style="font-size:28px;font-weight:700;letter-spacing:.08em">/claim {e(claim.code)}</p>'
                f'<p class="hint">{e(t("claim_hint"))}</p>'
                f'<a class="btn btn--primary" href="https://t.me/{e(username)}" target="_blank" rel="noopener">{e(t("open_bot"))}</a></div>')
        return self._html(body)

    def app(self) -> web.Application:
        app = web.Application(client_max_size=64 * 1024)
        app.router.add_get("/setup", self.page)
        app.router.add_post("/setup", self.submit)
        return app
