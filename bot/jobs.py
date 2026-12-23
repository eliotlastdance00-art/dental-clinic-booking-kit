"""Background work of a running installation: reminders every minute, and whatever else repeats. It needs no messenger,
so it runs while Telegram cannot be reached and in installations without a bot."""
from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable, Callable

from .channels import Dispatcher
from .core.engine import Engine

log = logging.getLogger("dental-bot")
Work = Callable[[], Awaitable[object]]


async def every(seconds: float, work: Work, first: float) -> None:
    """Run `work` again and again, for ever. A failure is logged and the next run comes as usual."""
    await asyncio.sleep(first)
    while True:
        try:
            await work()
        except Exception:
            log.exception("Background work failed, it runs again in %s s", seconds)
        await asyncio.sleep(seconds)


def minute(engine: Engine, dispatcher: Dispatcher) -> Work:
    """What happens every minute: make the messages whose time has come, then send everything that is due."""
    async def work() -> None:
        for make in (engine.tick, engine.morning_due):
            try:
                dispatcher.collect(make)
            except Exception:                 # must not hold up the messages that already wait
                log.exception("Could not prepare messages")
        await dispatcher.deliver()
    return work
