"""The connection to Telegram. It is made in the background and tried again until it works, so the website, the chat and
the reminders never wait for it."""
from __future__ import annotations

import asyncio
import contextlib
import logging
import time
from collections.abc import Callable

from telegram.error import InvalidToken, TelegramError
from telegram.ext import Application
from telegram.request import HTTPXRequest

from .telegram import TelegramChannel

log = logging.getLogger("dental-bot")
API = "https://api.telegram.org/bot"
FIRST_PAUSE, LONGEST_PAUSE = 5, 60       # seconds between tries to connect
SILENT = 60                              # seconds without an answer: a working connection answers every 10 seconds


class _Updates(HTTPXRequest):
    """Reports the HTTP status of every answer to the bot's permanent question "anything new?"."""

    def __init__(self, on_status: Callable[[int], None]):
        super().__init__()
        self._on_status = on_status

    async def do_request(self, *args, **kwargs):
        status, body = await super().do_request(*args, **kwargs)
        self._on_status(status)
        return status, body


class TelegramLink:
    def __init__(self, token: str, channel: TelegramChannel, *, base_url: str = API,
                 on_blocked: Callable[[], None] | None = None, clock: Callable[[], float] = time.monotonic):
        self.channel, self.clock, self.on_blocked = channel, clock, on_blocked
        self.refused = False
        self._answered: float | None = None          # when Telegram answered last
        self._since = clock()
        self._down = False                           # logged once per outage
        self.app = (Application.builder().token(token).base_url(base_url).job_queue(None)
                    .get_updates_request(_Updates(self._on_status)).build())
        channel.register(self.app)

    # ---------- state, for the health report ----------
    def report(self) -> tuple[str, int]:
        """(state, seconds since Telegram answered last, or since the start)."""
        silent = int(self.clock() - (self._since if self._answered is None else self._answered))
        if self.refused:
            return "refused", silent
        return ("connected" if self._answered is not None and silent <= SILENT else "unreachable"), silent

    def _on_answer(self) -> None:
        if self._down or self._answered is None:
            log.info("Telegram is connected")
        self._answered, self._down = self.clock(), False

    def _on_status(self, status: int) -> None:
        if status == 200:
            self._on_answer()
        elif status in (401, 404):                   # withdrawn while running: the library stops asking
            self._on_refused()

    def _on_refused(self) -> None:
        if not self.refused:
            log.error("Telegram refused the bot token. Check it with @BotFather and restart")
        self.refused = True

    def _on_error(self, e: TelegramError) -> None:
        if not self._down:                           # the type only: the text of an error can contain the token
            log.warning(f"Telegram cannot be reached ({type(e).__name__}). It is tried again; everything else keeps working")
        self._down = True

    # ---------- connecting ----------
    async def run(self) -> None:
        """Connect, then receive messages until close(). Returns at once when Telegram does not know the token."""
        pause = FIRST_PAUSE
        while True:
            try:
                await self.app.initialize()
                break
            except InvalidToken:
                self._on_refused()
                return
            except TelegramError as e:
                first = not self._down
                self._on_error(e)
                if first and self.on_blocked:
                    self.on_blocked()
            await asyncio.sleep(pause)
            pause = min(pause * 2, LONGEST_PAUSE)
        self._on_answer()
        self.channel.bot = self.app.bot
        await self.app.start()
        await self.app.updater.start_polling(bootstrap_retries=-1, error_callback=self._on_error)      # -1: no limit

    async def close(self) -> None:
        self.channel.bot = None
        for running, stop in ((self.app.updater.running, self.app.updater.stop), (self.app.running, self.app.stop)):
            if running:
                with contextlib.suppress(TelegramError):     # stopping repeats the error that ended the connection
                    await stop()
        await self.app.shutdown()
