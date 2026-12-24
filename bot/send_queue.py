"""Messages to other chats (reminders, alerts, offers) wait here until their messenger has taken them.

A message is stored first and sent second, so a network failure or a restart does not lose it. It is delivered at least
once: when the messenger took it but its answer got lost, the patient may see it twice, which is better than never.
A message that is given up keeps only the fact that it was: its chat and text are erased at once.

This is not the website chat's `outbox`, which the visitor's browser reads from."""
from __future__ import annotations

import json
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta

from .core.messages import Button, Outbound, Reply
from .storage import FMT, Storage

KEEP = timedelta(days=3)               # for messages without their own end (Outbound.until)
MAX_TRIES = 10                         # for errors we do not know; about 5 hours with the pauses below
LONGEST_PAUSE = 60                     # minutes
DOWN_PAUSE = 2                         # minutes before the same message is tried again while its messenger is down
LATE = timedelta(minutes=10)           # waiting longer than this is a problem in the health report
COUNTED = timedelta(hours=24)          # how long the health report counts a message that was given up


@dataclass(frozen=True)
class Item:
    id: int
    tries: int
    out: Outbound


def _dump(reply: Reply) -> str:
    if reply.file:
        raise ValueError("a file can only be a direct answer, it cannot wait in the queue")
    return json.dumps({"text": reply.text, "buttons": [[[b.label, b.action, b.url] for b in row] for row in reply.buttons],
                       "ask_phone": reply.ask_phone, "sender": reply.sender}, ensure_ascii=False)


def _load(payload: str) -> Reply:
    d = json.loads(payload)
    return Reply(d["text"], [[Button(*b) for b in row] for row in d["buttons"]], ask_phone=d["ask_phone"], sender=d["sender"])


class SendQueue:
    def __init__(self, storage: Storage, now: Callable[[], datetime]):
        self.storage, self.now = storage, now

    @property
    def db(self):
        return self.storage.db

    def _at(self, plus: timedelta = timedelta()) -> str:
        return (self.now() + plus).strftime(FMT)

    # ---------- in ----------
    def put(self, outs: list[Outbound]) -> None:
        if not outs:
            return
        now = self._at()
        rows = [(o.channel, o.chat, _dump(o.reply), now, (o.until or self.now() + KEEP).strftime(FMT), now, o.appt) for o in outs]
        with self.storage.transaction():
            self.db.executemany("INSERT INTO send_queue (channel, chat_key, payload, created_at, until, next_at, appt_id) "
                                "VALUES (?, ?, ?, ?, ?, ?, ?)", rows)

    def collect(self, make: Callable[[], list[Outbound]]) -> None:
        """Run `make` (which marks messages as sent) and store its messages in one transaction: both or neither."""
        with self.storage.transaction():
            self.put(make())

    # ---------- out ----------
    def tidy(self) -> None:
        """Drop what is no longer useful, and forget old failures."""
        self.db.execute("DELETE FROM send_queue WHERE state = 'waiting' AND appt_id IS NOT NULL AND appt_id NOT IN "
                        "(SELECT id FROM appointments WHERE status = 'booked')")
        for r in self.db.execute("SELECT id FROM send_queue WHERE state = 'waiting' AND until <= ?", (self._at(),)).fetchall():
            self.give_up(r["id"], "failed")
        self.db.execute("DELETE FROM send_queue WHERE state != 'waiting' AND ended_at <= ?", (self._at(-COUNTED),))

    def due_chats(self) -> list[tuple[str, str]]:
        """Chats whose oldest message may be tried now. Those that were never tried, or longest ago, come first."""
        rows = self.db.execute("SELECT channel, chat_key FROM send_queue WHERE id IN (SELECT MIN(id) FROM send_queue "
                               "WHERE state = 'waiting' GROUP BY channel, chat_key) AND next_at <= ? ORDER BY next_at, id", (self._at(),))
        return [(r["channel"], r["chat_key"]) for r in rows.fetchall()]

    def next(self, channel: str, chat: str) -> Item | None:
        """The oldest message of a chat, unless it has to wait: a newer one never overtakes it."""
        r = self.db.execute("SELECT * FROM send_queue WHERE state = 'waiting' AND channel = ? AND chat_key = ? ORDER BY id LIMIT 1",
                            (channel, chat)).fetchone()
        if r is None or r["next_at"] > self._at():
            return None
        return Item(r["id"], r["tries"], Outbound(channel, chat, _load(r["payload"])))

    def sent(self, item: Item) -> None:
        self.db.execute("DELETE FROM send_queue WHERE id = ?", (item.id,))

    def wait(self, item: Item) -> None:
        """The messenger is down: not the message's fault, so it does not count as a try."""
        self.db.execute("UPDATE send_queue SET next_at = ? WHERE id = ?", (self._at(timedelta(minutes=DOWN_PAUSE)), item.id))

    def retry(self, item: Item) -> None:
        """An error we do not know: try again after 2, 4, 8 ... minutes, then give up."""
        tries = item.tries + 1
        if tries >= MAX_TRIES:
            self.give_up(item.id, "failed")
            return
        pause = timedelta(minutes=min(2 ** tries, LONGEST_PAUSE))
        self.db.execute("UPDATE send_queue SET tries = ?, next_at = ? WHERE id = ?", (tries, self._at(pause), item.id))

    def refuse(self, item: Item) -> None:
        self.give_up(item.id, "refused")

    def give_up(self, item_id: int, state: str) -> None:
        appt = self.db.execute("SELECT appt_id FROM send_queue WHERE id = ?", (item_id,)).fetchone()["appt_id"]
        if appt is not None:
            self.storage.tell_failed(appt, self.now())       # if it said that the day is closed, the doctor has to call
        self.db.execute("UPDATE send_queue SET state = ?, ended_at = ?, chat_key = '', payload = '', appt_id = NULL WHERE id = ?",
                        (state, self._at(), item_id))


# ---------- for the health report: numbers only ----------
def counts(storage: Storage, now: datetime) -> dict[str, int]:
    """waiting: not sent yet. In the last 24 hours, failed: useless before it could be sent, or an unknown error;
    refused: the patient blocked the bot, or the chat does not exist."""
    got = {r["state"]: r["n"] for r in storage.db.execute(
        "SELECT state, COUNT(*) AS n FROM send_queue WHERE state = 'waiting' OR ended_at > ? GROUP BY state",
        ((now - COUNTED).strftime(FMT),))}
    return {state: got.get(state, 0) for state in ("waiting", "failed", "refused")}


def late(storage: Storage, now: datetime) -> int:
    return storage.db.execute("SELECT COUNT(*) FROM send_queue WHERE state = 'waiting' AND created_at <= ?",
                              ((now - LATE).strftime(FMT),)).fetchone()[0]
