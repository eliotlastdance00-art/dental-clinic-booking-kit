"""Closed days that still have bookings: who is booked there, who has been told, and whom the doctor has to call.

A patient who was told keeps the booking until they choose another time or cancel it. So nobody drops off the list without
an answer, and the doctor sees whom to call. What was said is kept in booking_log (action 'told', see Storage.tell).
This module only reads."""
from __future__ import annotations

import sqlite3
from collections.abc import Collection
from dataclasses import dataclass
from datetime import date, datetime

from .slots import is_closed
from .storage import Storage

NOT_TOLD, TOLD = "not_told", "told"
CALL = ("no_chat",              # the doctor added the booking for a patient who called
        "site_only",            # told in the website chat: seen only when the patient opens the website again
        "not_delivered",        # the patient blocked the bot, or the message was given up
        "reopened")             # told that the day is closed, but it is open again


@dataclass(frozen=True)
class Case:
    row: sqlite3.Row
    day: date
    state: str


def cases(clinic: dict, db: Storage, now: datetime, closing: Collection[date] = ()) -> list[Case]:
    """Coming bookings that need the doctor's attention, by time. `closing`: days that are about to be closed."""
    told, closed, out = db.told(), {}, []
    for row in db.coming(now):
        day = date.fromisoformat(row["start"][:10])
        if day not in closed:
            closed[day] = day in closing or is_closed(clinic, day, db.is_blocked)
        state = _state(row, closed[day], told.get(row["id"]))
        if state:
            out.append(Case(row, day, state))
    return out


def _state(row: sqlite3.Row, closed: bool, arrived: bool | None) -> str | None:
    """`arrived`: did the message reach the patient; None = nobody told them."""
    if arrived is None:
        return (NOT_TOLD if row["chat_key"] else "no_chat") if closed else None
    if row["confirmed"]:            # since the message: they come anyway
        return None
    if not closed:
        return "reopened" if arrived else None
    if not arrived:
        return "not_delivered"
    return "site_only" if row["channel"] == "webchat" else TOLD
