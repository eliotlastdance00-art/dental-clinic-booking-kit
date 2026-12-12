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
CREATE TABLE IF NOT EXISTS waitlist (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id    INTEGER NOT NULL,
    chat_id    INTEGER NOT NULL,
    lang       TEXT NOT NULL,
    service_id TEXT NOT NULL,
    doctor_id  TEXT,
    day        TEXT NOT NULL,
    created_at TEXT NOT NULL,
    notified   INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS blocks (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    day        TEXT NOT NULL,
    doctor_id  TEXT,
    created_at TEXT NOT NULL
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
        self._migrate()

    def _migrate(self) -> None:
        """Add columns introduced after the first release (safe to run on every start)."""
        have = {r["name"] for r in self.db.execute("PRAGMA table_info(appointments)")}
        for col, ddl in [("confirmed", "INTEGER NOT NULL DEFAULT 0"), ("feedback_sent", "INTEGER NOT NULL DEFAULT 0"),
                         ("rating", "INTEGER"), ("recall_sent", "INTEGER NOT NULL DEFAULT 0")]:
            if col not in have:
                self.db.execute(f"ALTER TABLE appointments ADD COLUMN {col} {ddl}")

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

    # ---- attendance confirmation ----
    def confirm_attendance(self, appt_id: int, user_id: int, now: datetime) -> sqlite3.Row | None:
        row = self.db.execute("SELECT * FROM appointments WHERE id = ? AND user_id = ? AND status = 'booked' AND start > ?",
                              (appt_id, user_id, now.strftime(FMT))).fetchone()
        if row:
            self.db.execute("UPDATE appointments SET confirmed = 1 WHERE id = ?", (appt_id,))
        return row

    def get(self, appt_id: int) -> sqlite3.Row | None:
        return self.db.execute("SELECT * FROM appointments WHERE id = ?", (appt_id,)).fetchone()

    # ---- blocked days (holidays, doctor leave) ----
    def add_block(self, day: date, doctor_id: str | None, now: datetime) -> bool:
        if self.db.execute("SELECT 1 FROM blocks WHERE day = ? AND doctor_id IS ?", (day.isoformat(), doctor_id)).fetchone():
            return False
        self.db.execute("INSERT INTO blocks (day, doctor_id, created_at) VALUES (?, ?, ?)", (day.isoformat(), doctor_id, now.strftime(FMT)))
        return True

    def remove_block(self, day: date, doctor_id: str | None) -> bool:
        cur = self.db.execute("DELETE FROM blocks WHERE day = ? AND doctor_id IS ?", (day.isoformat(), doctor_id))
        return cur.rowcount > 0

    def is_blocked(self, doctor_id: str, day: date) -> bool:
        return self.db.execute("SELECT 1 FROM blocks WHERE day = ? AND (doctor_id IS NULL OR doctor_id = ?) LIMIT 1",
                               (day.isoformat(), doctor_id)).fetchone() is not None

    def blocks_from(self, day: date) -> list[sqlite3.Row]:
        return self.db.execute("SELECT * FROM blocks WHERE day >= ? ORDER BY day, doctor_id", (day.isoformat(),)).fetchall()

    def count_on(self, day: date, doctor_id: str | None) -> int:
        lo = datetime(day.year, day.month, day.day).strftime(FMT)
        hi = (datetime(day.year, day.month, day.day) + timedelta(days=1)).strftime(FMT)
        q = "SELECT COUNT(*) FROM appointments WHERE status = 'booked' AND start >= ? AND start < ?"
        args = [lo, hi]
        if doctor_id:
            q += " AND doctor_id = ?"; args.append(doctor_id)
        return self.db.execute(q, args).fetchone()[0]

    # ---- waitlist ----
    def add_waitlist(self, *, user_id: int, chat_id: int, lang: str, service_id: str, doctor_id: str | None, day: date, now: datetime) -> bool:
        dup = self.db.execute("SELECT 1 FROM waitlist WHERE user_id = ? AND service_id = ? AND day = ? AND doctor_id IS ? AND notified = 0",
                              (user_id, service_id, day.isoformat(), doctor_id)).fetchone()
        if dup:
            return False
        self.db.execute("INSERT INTO waitlist (user_id, chat_id, lang, service_id, doctor_id, day, created_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
                        (user_id, chat_id, lang, service_id, doctor_id, day.isoformat(), now.strftime(FMT)))
        return True

    def waiting_for(self, day: date, doctor_id: str) -> list[sqlite3.Row]:
        return self.db.execute("SELECT * FROM waitlist WHERE day = ? AND notified = 0 AND (doctor_id IS NULL OR doctor_id = ?) "
                               "ORDER BY created_at, id", (day.isoformat(), doctor_id)).fetchall()

    def get_waitlist(self, wl_id: int) -> sqlite3.Row | None:
        return self.db.execute("SELECT * FROM waitlist WHERE id = ?", (wl_id,)).fetchone()

    def mark_waitlist_notified(self, wl_id: int) -> None:
        self.db.execute("UPDATE waitlist SET notified = 1 WHERE id = ?", (wl_id,))

    # ---- feedback after the visit ----
    def due_feedback(self, now: datetime, delay_hours: float) -> list[sqlite3.Row]:
        upper = (now - timedelta(hours=delay_hours)).strftime(FMT)
        lower = (now - timedelta(days=3)).strftime(FMT)  # don't ask about old visits (e.g. after downtime)
        return self.db.execute("SELECT * FROM appointments WHERE status = 'booked' AND feedback_sent = 0 AND end <= ? AND end >= ?",
                               (upper, lower)).fetchall()

    def mark_feedback_sent(self, appt_id: int) -> None:
        self.db.execute("UPDATE appointments SET feedback_sent = 1 WHERE id = ?", (appt_id,))

    def set_rating(self, appt_id: int, user_id: int, rating: int) -> sqlite3.Row | None:
        row = self.db.execute("SELECT * FROM appointments WHERE id = ? AND user_id = ? AND rating IS NULL", (appt_id, user_id)).fetchone()
        if row:
            self.db.execute("UPDATE appointments SET rating = ? WHERE id = ?", (rating, appt_id))
        return row

    # ---- recall (e.g. check-up every 6 months) ----
    def due_recalls(self, now: datetime, recall_months: dict[str, int]) -> list[sqlite3.Row]:
        out = []
        if not recall_months:
            return out
        marks = ",".join("?" * len(recall_months))
        rows = self.db.execute(f"SELECT * FROM appointments WHERE status = 'booked' AND recall_sent = 0 AND end <= ? AND service_id IN ({marks})",
                               (now.strftime(FMT), *recall_months)).fetchall()
        for r in rows:
            due_at = _dt(r["end"]) + timedelta(days=round(30.44 * recall_months[r["service_id"]]))
            if due_at > now:
                continue
            later = self.db.execute("SELECT 1 FROM appointments WHERE user_id = ? AND status = 'booked' AND start > ? LIMIT 1",
                                    (r["user_id"], r["end"])).fetchone()
            if later:  # the patient already came back or booked again
                self.mark_recall_sent(r["id"])
                continue
            out.append(r)
        return out

    def mark_recall_sent(self, appt_id: int) -> None:
        self.db.execute("UPDATE appointments SET recall_sent = 1 WHERE id = ?", (appt_id,))

    # ---- reporting ----
    def appointments_between(self, lo: datetime, hi: datetime) -> list[sqlite3.Row]:
        return self.db.execute("SELECT * FROM appointments WHERE start >= ? AND start < ? ORDER BY start",
                               (lo.strftime(FMT), hi.strftime(FMT))).fetchall()

    def all_appointments(self) -> list[sqlite3.Row]:
        return self.db.execute("SELECT * FROM appointments ORDER BY start").fetchall()
