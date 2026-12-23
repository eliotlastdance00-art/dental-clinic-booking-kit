"""Channel adapters. Each adapter maps its messenger to the engine's Incoming/Reply types and can send Outbound
messages. The Dispatcher routes messages to other chats (reminders, alerts) to the right channel, through a queue in the
database, so that a message survives a network failure and a restart."""
from __future__ import annotations

import logging
from collections.abc import Callable
from datetime import datetime, timedelta
from typing import Protocol

from ..core.messages import Outbound
from ..send_queue import Item, SendQueue

log = logging.getLogger("dental-bot")


class Undeliverable(Exception):
    """This chat will never take this message (the patient blocked the bot, the chat does not exist)."""


class ChannelDown(Exception):
    """The messenger cannot be reached, or asks to slow down: nothing can be sent through it now."""

    def __init__(self, reason: str, retry_after: float = 0):
        super().__init__(reason)
        self.retry_after = retry_after          # seconds


class Channel(Protocol):
    name: str

    async def send(self, out: Outbound) -> None:
        """Raises Undeliverable or ChannelDown when it knows; any other error is tried again a limited number of times."""


class Dispatcher:
    def __init__(self, queue: SendQueue) -> None:
        self.channels: dict[str, Channel] = {}
        self.queue = queue
        self._busy: set[tuple[str, str]] = set()        # chats being sent to right now, so no message goes out twice
        self._down: set[str] = set()                    # logged once, not every minute
        self._paused: dict[str, datetime] = {}

    def add(self, channel: Channel) -> None:
        self.channels[channel.name] = channel

    def put(self, outs: list[Outbound]) -> None:
        """Store messages; the next deliver() sends them."""
        self.queue.put(outs)

    def collect(self, make: Callable[[], list[Outbound]]) -> None:
        """Store the messages of the engine's background job together with its notes that they were made."""
        self.queue.collect(make)

    async def send_all(self, outs: list[Outbound]) -> int:
        """Store the messages and try them now. Failures are logged, never raised. Returns how many were sent."""
        self.put(outs)
        return await self.deliver({(o.channel, o.chat) for o in outs})

    async def deliver(self, only: set[tuple[str, str]] | None = None) -> int:
        """Send what is due, `only` to these chats when given. Returns how many were sent."""
        self.queue.tidy()
        sent, stopped = 0, set()
        for chat in self.queue.due_chats():
            if chat[0] in stopped or chat in self._busy or only is not None and chat not in only or self._is_paused(chat[0]):
                continue
            self._busy.add(chat)
            try:
                while item := self.queue.next(*chat):
                    if await self._send(item):
                        sent += 1
            except ChannelDown:
                stopped.add(chat[0])
            finally:
                self._busy.discard(chat)
        return sent

    def _is_paused(self, channel: str) -> bool:
        return channel in self._paused and self._paused[channel] > self.queue.now()

    async def _send(self, item: Item) -> bool:
        """One message. The log names no chat: a chat id is patient data."""
        name = item.out.channel
        ch = self.channels.get(name)
        if ch is None:
            log.warning("No adapter for channel %r, a message was dropped", name)
            self.queue.refuse(item)
            return False
        try:
            await ch.send(item.out)
        except Undeliverable as e:
            log.info(f"A message through {name} was refused: {e}")
            self.queue.refuse(item)
            return False
        except ChannelDown as e:
            if name not in self._down:
                log.warning(f"{name} takes no messages now ({e}), they wait and are tried again")
            self._down.add(name)
            self._paused[name] = self.queue.now() + timedelta(seconds=e.retry_after)
            self.queue.wait(item)
            raise
        except Exception as e:  # one broken chat must not stop the others
            log.warning(f"A message through {name} failed: {type(e).__name__}")
            self.queue.retry(item)
            return False
        self.queue.sent(item)
        if name in self._down:
            self._down.discard(name)
            log.info(f"{name} takes messages again")
        return True
