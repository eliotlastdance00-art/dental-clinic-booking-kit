"""Channel adapters. Each adapter maps its messenger to the engine's Incoming/Reply types and can send Outbound
messages. The Dispatcher routes messages produced by background jobs (reminders, alerts) to the right channel."""
from __future__ import annotations

import logging
from typing import Protocol

from ..core.messages import Outbound

log = logging.getLogger("dental-bot")


class Channel(Protocol):
    name: str

    async def send(self, out: Outbound) -> None: ...


class Dispatcher:
    def __init__(self) -> None:
        self.channels: dict[str, Channel] = {}

    def add(self, channel: Channel) -> None:
        self.channels[channel.name] = channel

    async def send_all(self, outs: list[Outbound]) -> int:
        """Send each message through its channel. Failures are logged, never raised.
        The log names no chat: a chat id is patient data. Returns how many were sent."""
        sent = 0
        for out in outs:
            ch = self.channels.get(out.channel)
            if ch is None:
                log.warning("No adapter for channel %r, a message was dropped", out.channel)
                continue
            try:
                await ch.send(out)
                sent += 1
            except Exception as e:  # one broken chat must not stop the others
                log.warning(f"A message through {out.channel} failed: {type(e).__name__}")
        return sent
