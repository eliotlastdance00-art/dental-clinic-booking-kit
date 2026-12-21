"""Website chat adapter: JSON from the doctor's own website -> Incoming, Reply / Outbound -> JSON.

No business rules here: booking, texts and checks all come from the engine, exactly as on Telegram.

- Patients are anonymous. Their first message gets a random token from the server, which the widget keeps in
  localStorage and sends back in the `X-Chat-Token` header (no cookie). Only a hash of the token is stored.
- Messages that arrive later (reminders, waiting-list offers) go to the SQLite outbox. The widget reads them through
  a stream or by polling, so nothing is lost when the connection drops.
- Limits: message size, messages per minute per visitor and per IP, new visitors per IP.
- Commands for the doctor (/today, /claim ...) are not passed on: the website is for patients only."""
from __future__ import annotations

import asyncio
import hashlib
import re
import secrets
import time
from collections import defaultdict, deque
from dataclasses import dataclass
from datetime import timedelta

from ..core.engine import Engine
from ..core.messages import Incoming, Outbound, Reply, Turn
from . import Dispatcher

NAME = "webchat"
TOKEN_RE = re.compile(r"^[A-Za-z0-9_-]{32}$")      # secrets.token_urlsafe(24)
MAX_TEXT = 500
MAX_ACTION = 64
PATIENT_COMMANDS = {"/start", "/book", "/cancel", "/language"}
OUTBOX_DAYS = 7
_TAG = re.compile(r"<(?!/?(?:b|i)>)")              # every "<" that does not open/close <b> or <i>


def safe_html(text: str) -> str:
    """Keep only <b> and <i>. The engine already escapes what patients and doctors type; this is a second guard,
    so the widget can show the text as HTML."""
    return _TAG.sub("&lt;", text)


def reply_json(reply: Reply) -> dict:
    """One engine Reply as JSON for the widget. Files (CSV export) are for the doctor only and are not sent."""
    rows = []
    for row in reply.buttons:
        out = []
        for b in row:
            if b.url:
                out.append({"label": b.label, "url": b.url})
            elif b.action:
                out.append({"label": b.label, "action": b.action})
        if out:
            rows.append(out)
    return {"html": safe_html(reply.text), "buttons": rows, "ask_phone": bool(reply.ask_phone)}


def hash_token(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


class RateLimit:
    """At most `limit` events per `window` seconds per key (sliding window, kept in memory)."""

    def __init__(self, limit: int, window: float, clock=time.monotonic):
        self.limit, self.window, self.clock = limit, window, clock
        self.hits: dict[str, deque] = defaultdict(deque)

    def allow(self, key: str) -> bool:
        now = self.clock()
        q = self.hits[key]
        while q and q[0] <= now - self.window:
            q.popleft()
        if len(q) >= self.limit:
            return False
        q.append(now)
        if len(self.hits) > 10_000:   # forget idle keys so memory stays small
            for k in [k for k, v in self.hits.items() if not v]:
                del self.hits[k]
        return True


class ChatError(Exception):
    """A request the adapter refuses. `status` is the HTTP status the web layer returns."""

    def __init__(self, status: int, code: str):
        super().__init__(code)
        self.status, self.code = status, code


@dataclass
class Result:
    token: str
    replies: list[dict]
    close_keyboard: bool
    last_id: int          # newest outbox id for this visitor; the stream starts after it


class WebChatChannel:
    name = NAME

    def __init__(self, engine: Engine, dispatcher: Dispatcher, *, clock=time.monotonic,
                 per_visitor: int = 30, per_ip: int = 120, new_per_ip: int = 20):
        self.engine = engine
        self.dispatcher = dispatcher
        self.visitor_limit = RateLimit(per_visitor, 60, clock)
        self.ip_limit = RateLimit(per_ip, 60, clock)
        self.new_limit = RateLimit(new_per_ip, 3600, clock)
        self.waiters: dict[str, set[asyncio.Event]] = defaultdict(set)
        self.streams: dict[str, int] = defaultdict(int)
        dispatcher.add(self)

    @property
    def enabled(self) -> bool:
        return self.engine.has("web_chat")

    # ---------- visitors ----------
    def visitor(self, token: str | None) -> str:
        """The visitor's token, checked. Raises ChatError for a missing, malformed or unknown token."""
        if not token or not TOKEN_RE.match(token):
            raise ChatError(401, "bad_token")
        if not self.engine.db.has_web_token(hash_token(token)):
            raise ChatError(401, "unknown_token")
        return token

    def new_visitor(self, ip: str) -> str:
        if not self.new_limit.allow(ip):
            raise ChatError(429, "too_many_visitors")
        token = secrets.token_urlsafe(24)
        self.engine.db.add_web_token(hash_token(token), self.engine.now())
        return token

    # ---------- receiving ----------
    def to_incoming(self, token: str, body: dict) -> Incoming:
        lang = body.get("lang")
        base = dict(channel=NAME, user=token, chat=token, lang_hint=lang if isinstance(lang, str) and len(lang) <= 8 else None)
        action, text = body.get("action"), body.get("text")
        if action is not None:
            if not isinstance(action, str) or not 0 < len(action) <= MAX_ACTION:
                raise ChatError(400, "bad_action")
            return Incoming(action=action, **base)
        if not isinstance(text, str):
            raise ChatError(400, "bad_text")
        text = text.strip()
        if len(text) > MAX_TEXT:
            raise ChatError(413, "too_long")
        if text.startswith("/") and text.split(" ")[0].split("@")[0].lower() not in PATIENT_COMMANDS:
            text = ""     # doctor commands are not available here; the engine answers with the patient help
        return Incoming(text=text, **base)

    async def handle(self, token: str | None, body: object, ip: str) -> Result:
        """One message or button press from the website. Returns the engine's replies for this visitor."""
        if not self.enabled:
            raise ChatError(404, "off")
        if not isinstance(body, dict):
            raise ChatError(400, "bad_body")
        if not self.ip_limit.allow(ip):
            raise ChatError(429, "slow_down")
        token = self.new_visitor(ip) if token is None else self.visitor(token)
        if not self.visitor_limit.allow(token):
            raise ChatError(429, "slow_down")
        turn: Turn = self.engine.handle(self.to_incoming(token, body))
        await self.dispatcher.send_all(turn.pushes)
        return Result(token, [reply_json(r) for r in turn.replies], turn.close_keyboard,
                      self.engine.db.outbox_last_id(NAME, token))

    # ---------- later messages ----------
    async def send(self, out: Outbound) -> None:
        """Called by the dispatcher (reminders, waiting-list offers ...): keep it in the outbox and wake the stream."""
        db, now = self.engine.db, self.engine.now()
        db.outbox_add(NAME, out.chat, reply_json(out.reply), now)
        db.outbox_prune(now - timedelta(days=OUTBOX_DAYS))
        for ev in list(self.waiters.get(out.chat, ())):
            ev.set()

    def pending(self, token: str, after: int) -> list[tuple[int, dict]]:
        return self.engine.db.outbox_after(NAME, token, max(0, after))

    def watch(self, token: str) -> asyncio.Event:
        ev = asyncio.Event()
        self.waiters[token].add(ev)
        return ev

    def unwatch(self, token: str, ev: asyncio.Event) -> None:
        self.waiters[token].discard(ev)
        if not self.waiters[token]:
            del self.waiters[token]
