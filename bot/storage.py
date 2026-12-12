"""SQLite storage for patients' language choice and appointments."""
from __future__ import annotations

import sqlite3
from datetime import date, datetime, timedelta
from pathlib import Path

FMT = "%Y-%m-%dT%H:%M"

SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
    user_id INTEGER PRIMARY KEY,
    lang    TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS appointments (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id    INTEGER NOT NULL,
    chat_id    INTEGER NOT NULL,
    lang       TEXT NOT NULL,
    service_id TEXT NOT NULL,
    doctor_id  TEXT NOT NULL,
    start      TEXT NOT NULL,
    end        TEXT NOT NULL,
    name       TEXT NOT NULL,
    phone      TEXT NOT NULL,
    status     TEXT NOT NULL DEFAULT 'booked',
    created_at TEXT NOT NULL,
    reminders  TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS idx_appt_doctor_start ON appointments (doctor_id, start);
CREATE INDEX IF NOT EXISTS idx_appt_user ON appointments (user_id, start);
"""


def _dt(s: str) -> datetime:
    return datetime.strptime(s, FMT)


class Storage:
    def __init__(self, path: str | Path):
        if str(path) != ":memory:":
            Path(path).parent.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(str(path), isolation_level=None, check_same_thread=False)
        self.db.row_factory = sqlite3.Row
        self.db.executescript(SCHEMA)

    # ---- language ----
    def get_lang(self, user_id: int) -> str | None:
        row = self.db.execute("SELECT lang FROM users WHERE user_id = ?", (user_id,)).fetchone()
        return row["lang"] if row else None

    def set_lang(self, user_id: int, lang: str) -> None:
        self.db.execute("INSERT INTO users (user_id, lang) VALUES (?, ?) "
                        "ON CONFLICT(user_id) DO UPDATE SET lang = excluded.lang", (user_id, lang))

    # ---- appointments ----
    def busy(self, doctor_id: str, day: date) -> list[tuple[datetime, datetime]]:
        lo = datetime(day.year, day.month, day.day).strftime(FMT)
        hi = (datetime(day.year, day.month, day.day) + timedelta(days=1)).strftime(FMT)
        rows = self.db.execute("SELECT start, end FROM appointments WHERE doctor_id = ? AND status = 'booked' "
                               "AND start < ? AND end > ?", (doctor_id, hi, lo)).fetchall()
        return [(_dt(r["start"]), _dt(r["end"])) for r in rows]

    def book(self, *, user_id: int, chat_id: int, lang: str, service_id: str, doctor_id: str,
             start: datetime, end: datetime, name: str, phone: str, now: datetime) -> int | None:
        """Insert an appointment unless it overlaps another one for the same doctor. Atomic."""
        s, e = start.strftime(FMT), end.strftime(FMT)
        cur = self.db.cursor()
        cur.execute("BEGIN IMMEDIATE")
        try:
            clash = cur.execute("SELECT 1 FROM appointments WHERE doctor_id = ? AND status = 'booked' "
                                "AND start < ? AND end > ? LIMIT 1", (doctor_id, e, s)).fetchone()
            if clash:
                cur.execute("ROLLBACK")
                return None
            cur.execute("INSERT INTO appointments (user_id, chat_id, lang, service_id, doctor_id, start, end, name, phone, created_at) "
                        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                        (user_id, chat_id, lang, service_id, doctor_id, s, e, name, phone, now.strftime(FMT)))
            new_id = cur.lastrowid
            cur.execute("COMMIT")
            return new_id
        except Exception:
            cur.execute("ROLLBACK")
            raise

    def upcoming_for_user(self, user_id: int, now: datetime) -> list[sqlite3.Row]:
        return self.db.execute("SELECT * FROM appointments WHERE user_id = ? AND status = 'booked' AND start > ? "
                               "ORDER BY start", (user_id, now.strftime(FMT))).fetchall()

    def cancel(self, appt_id: int, user_id: int, now: datetime) -> sqlite3.Row | None:
        """Cancel a future appointment that belongs to user_id. Returns the row, or None."""
        row = self.db.execute("SELECT * FROM appointments WHERE id = ? AND user_id = ? AND status = 'booked' AND start > ?",
                              (appt_id, user_id, now.strftime(FMT))).fetchone()
        if row:
            self.db.execute("UPDATE appointments SET status = 'cancelled' WHERE id = ?", (appt_id,))
        return row

    def day_schedule(self, day: date) -> list[sqlite3.Row]:
        lo = datetime(day.year, day.month, day.day).strftime(FMT)
        hi = (datetime(day.year, day.month, day.day) + timedelta(days=1)).strftime(FMT)
        return self.db.execute("SELECT * FROM appointments WHERE status = 'booked' AND start >= ? AND start < ? "
                               "ORDER BY start, doctor_id", (lo, hi)).fetchall()

    # ---- reminders ----
    def due_reminders(self, now: datetime, hours: list[float]) -> list[tuple[sqlite3.Row, float]]:
        """Reminders whose time has come. Reminders that were already in the past when the
        appointment was booked are marked as handled without being sent."""
        due = []
        rows = self.db.execute("SELECT * FROM appointments WHERE status = 'booked' AND start > ?", (now.strftime(FMT),)).fetchall()
        for r in rows:
            sent = set(filter(None, r["reminders"].split(",")))
            start, created = _dt(r["start"]), _dt(r["created_at"])
            for h in hours:
                key = f"{h:g}"
                remind_at = start - timedelta(hours=h)
                if key in sent or remind_at > now:
                    continue
                if created >= remind_at:
                    self.mark_reminded(r["id"], h)  # booked too late for this reminder
                    continue
                due.append((r, h))
        return due

    def mark_reminded(self, appt_id: int, h: float) -> None:
        row = self.db.execute("SELECT reminders FROM appointments WHERE id = ?", (appt_id,)).fetchone()
        sent = set(filter(None, row["reminders"].split(","))) | {f"{h:g}"}
        self.db.execute("UPDATE appointments SET reminders = ? WHERE id = ?", (",".join(sorted(sent)), appt_id))
