"""Channel-neutral messages exchanged between the engine and channel adapters (Telegram, website chat, WhatsApp ...).

Texts use a small HTML subset (<b>, <i>) that adapters convert for their channel."""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime


@dataclass(frozen=True)
class Incoming:
    """Something a patient (or the doctor) did in a chat."""
    channel: str                 # "telegram", "webchat", "whatsapp" ...
    user: str                    # id inside the channel, e.g. Telegram user id
    chat: str                    # where replies go (same as user in private chats)
    text: str | None = None      # typed text or a command such as "/start book_consult"
    action: str | None = None    # id of a pressed button, e.g. "svc:consult"
    phone: str | None = None     # phone number shared with the channel's "share contact" feature
    lang_hint: str | None = None  # language reported by the channel (e.g. Telegram language_code)
    display_name: str = ""       # name shown by the channel, used for urgent call-backs
    origin: str | None = None    # keyed hash of the network address (website chat), for the bookings-per-day limit
    campaign: str | None = None  # ad campaign code the patient came with (website chat); Telegram sends it in /start

    @property
    def user_key(self) -> str:
        return f"{self.channel}:{self.user}"


@dataclass(frozen=True)
class Button:
    label: str
    action: str | None = None    # sent back as Incoming.action
    url: str | None = None       # opens a link instead


@dataclass
class Reply:
    text: str
    buttons: list[list[Button]] = field(default_factory=list)
    ask_phone: bool = False      # show the channel's "share my phone number" control
    file: tuple[str, bytes] | None = None   # (file name, content), e.g. the CSV export
    sender: str = "bot"          # "doctor" when the doctor wrote it himself (answers from Telegram)


@dataclass
class Outbound:
    """A message to another chat: alerts to the doctor, reminders, waiting-list offers."""
    channel: str
    chat: str
    reply: Reply
    until: datetime | None = None   # useless from then on (clinic time), if it could not be sent before
    appt: int | None = None         # only useful while this appointment is booked


@dataclass
class Turn:
    """What the engine answers to one Incoming."""
    replies: list[Reply] = field(default_factory=list)
    pushes: list[Outbound] = field(default_factory=list)
    close_keyboard: bool = False  # the phone was received: remove the "share phone" control
