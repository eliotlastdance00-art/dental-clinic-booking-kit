"""HTTP routes of the website chat (thin: everything is decided by bot.channels.webchat and the engine).

POST /chat/api/send     {"text": "..."} or {"action": "svc:checkup"}, optional "lang"
                        -> {"token", "replies": [...], "close_keyboard", "last_id"}
GET  /chat/api/stream   Server-Sent Events with messages that arrive later (reminders ...). Each event's id is its
                        outbox id; send it back as `Last-Event-ID` (or ?after=) to continue without gaps. The widget
                        reads it with fetch(), because EventSource cannot send the X-Chat-Token header.
GET  /chat/api/inbox    ?after=<id>: the same messages as JSON, for browsers or proxies where the stream fails.

The visitor's token travels in the X-Chat-Token header. The first POST has none and gets one in the answer."""
from __future__ import annotations

import asyncio
import json
import os

from aiohttp import web

from ..channels.webchat import ChatError, WebChatChannel

MAX_BODY = 4 * 1024
HEARTBEAT = 20          # seconds between keep-alive comments on the stream
STREAM_LIFETIME = 300   # the stream closes after this; the widget reconnects with Last-Event-ID
STREAMS_PER_VISITOR = 2
STREAMS_TOTAL = 200
HEADER = "X-Chat-Token"
NO_STORE = {"Cache-Control": "no-store"}


def client_ip(request: web.Request) -> str:
    """The visitor's IP. Behind a reverse proxy (nginx, Caddy) set WEB_TRUST_PROXY=1 to read X-Forwarded-For."""
    if os.getenv("WEB_TRUST_PROXY", "").strip() in ("1", "true", "yes"):
        fwd = request.headers.get("X-Forwarded-For", "")
        if fwd:
            return fwd.split(",")[-1].strip()
    return request.remote or "?"


def _error(err: ChatError) -> web.Response:
    return web.json_response({"error": err.code}, status=err.status, headers=NO_STORE)


def _after(request: web.Request) -> int:
    raw = request.headers.get("Last-Event-ID") or request.query.get("after") or "0"
    return int(raw) if raw.isdigit() else 0


class ChatRoutes:
    def __init__(self, chat: WebChatChannel):
        self.chat = chat
        self.open_streams = 0

    async def send(self, request: web.Request) -> web.Response:
        if not self.chat.enabled:
            raise web.HTTPNotFound()
        if request.content_type != "application/json":   # a plain HTML form from another site cannot post here
            return _error(ChatError(415, "json_only"))
        if (request.content_length or 0) > MAX_BODY:
            return _error(ChatError(413, "too_long"))
        raw = await request.content.read(MAX_BODY + 1)
        if len(raw) > MAX_BODY:
            return _error(ChatError(413, "too_long"))
        try:
            body = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, ValueError):
            return _error(ChatError(400, "bad_json"))
        try:
            res = await self.chat.handle(request.headers.get(HEADER), body, client_ip(request))
        except ChatError as err:
            return _error(err)
        return web.json_response({"token": res.token, "replies": res.replies, "close_keyboard": res.close_keyboard,
                                  "last_id": res.last_id}, headers=NO_STORE)

    def _visitor(self, request: web.Request) -> str:
        if not self.chat.enabled:
            raise web.HTTPNotFound()
        return self.chat.visitor(request.headers.get(HEADER))

    async def inbox(self, request: web.Request) -> web.Response:
        try:
            token = self._visitor(request)
        except ChatError as err:
            return _error(err)
        items = [{"id": i, **payload} for i, payload in self.chat.pending(token, _after(request))]
        return web.json_response({"messages": items}, headers=NO_STORE)

    async def stream(self, request: web.Request) -> web.StreamResponse:
        try:
            token = self._visitor(request)
        except ChatError as err:
            return _error(err)
        if self.chat.streams[token] >= STREAMS_PER_VISITOR or self.open_streams >= STREAMS_TOTAL:
            return _error(ChatError(429, "too_many_streams"))
        resp = web.StreamResponse(headers={"Content-Type": "text/event-stream", "Cache-Control": "no-store",
                                           "X-Accel-Buffering": "no", "X-Content-Type-Options": "nosniff"})
        self.chat.streams[token] += 1
        self.open_streams += 1
        ev = self.chat.watch(token)
        try:
            await resp.prepare(request)
            await resp.write(b"retry: 3000\n\n")
            last = _after(request)
            loop = asyncio.get_running_loop()
            ends = loop.time() + STREAM_LIFETIME
            while loop.time() < ends:
                ev.clear()
                for i, payload in self.chat.pending(token, last):
                    data = json.dumps(payload, ensure_ascii=False)
                    await resp.write(f"id: {i}\nevent: message\ndata: {data}\n\n".encode())
                    last = i
                try:
                    await asyncio.wait_for(ev.wait(), timeout=min(HEARTBEAT, max(0.0, ends - loop.time())))
                except asyncio.TimeoutError:
                    await resp.write(b": ping\n\n")
        except ConnectionResetError:   # the visitor closed the page
            pass
        finally:
            self.chat.unwatch(token, ev)
            self.chat.streams[token] -= 1
            if not self.chat.streams[token]:
                del self.chat.streams[token]
            self.open_streams -= 1
        return resp

    def register(self, app: web.Application) -> None:
        app.router.add_post("/chat/api/send", self.send)
        app.router.add_get("/chat/api/stream", self.stream)
        app.router.add_get("/chat/api/inbox", self.inbox)
