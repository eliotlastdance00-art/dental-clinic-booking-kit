"""SQLite storage: patients, conversation state, appointments, waiting list, closed days (one doctor per database).

Patients are identified by a channel-qualified key such as "telegram:123456" so the same tables serve every channel
(Telegram, website chat, WhatsApp ...). Old columns (user_id, chat_id, doctor_id) are kept so databases created by
earlier versions still open; they are migrated to the new columns on start."""
from __future__ import annotations

import json
import sqlite3
from collections.abc import Callable
from contextlib import contextmanager, suppress
from datetime import date, datetime, timedelta
from pathlib import Path

FMT = "%Y-%m-%dT%H:%M"
DOCTOR = "doctor"
PANEL = "panel"         # channel of a booking the doctor added for a patient who called; it has no chat (chat_key "")
JUST_TOLD = timedelta(hours=3)      # after a message that the day is closed, a reminder this soon would only repeat it
VERSION = 1      # of the tables below, kept in the database. Raise it with every change of SCHEMA or _migrate


class NewerDatabase(Exception):
    """The database was made by a newer version of the kit."""


class BookingLimit(Exception):
    """book() refused: the patient (or this phone number, or this network origin today) has too many bookings."""


def phone_key(phone: str) -> str:
    """One form per phone number for the limits: digits only, without an international "00" prefix.
    "+993 61 234567", "99361234567" and "0099361234567" are the same number."""
    digits = "".join(ch for ch in str(phone) if ch.isdigit())
    return digits[2:] if digits.startswith("00") else digits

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
CREATE TABLE IF NOT EXISTS contacts (
    user_key TEXT PRIMARY KEY,
    lang     TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS sessions (
    user_key   TEXT PRIMARY KEY,
    state      TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS web_tokens (
    token_hash TEXT PRIMARY KEY,
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS meta (
    key   TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS arrivals (
    user_key   TEXT PRIMARY KEY,            -- the patient's first ad campaign, kept once
    campaign   TEXT NOT NULL,
    first_at   TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS talks (
    user_key   TEXT PRIMARY KEY,            -- the patient
    request_id INTEGER NOT NULL,
    channel    TEXT NOT NULL,
    chat_key   TEXT NOT NULL,
    lang       TEXT NOT NULL,
    until      TEXT NOT NULL                -- the conversation ends here unless someone writes again
);
CREATE TABLE IF NOT EXISTS requests (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    user_key   TEXT NOT NULL,
    channel    TEXT NOT NULL,
    chat_key   TEXT NOT NULL,
    lang       TEXT NOT NULL,
    kind       TEXT NOT NULL,              -- 'question' | 'unfinished'
    text       TEXT,
    service_id TEXT,
    step       TEXT,
    phone      TEXT,
    created_at TEXT NOT NULL,
    status     TEXT NOT NULL DEFAULT 'new', -- 'new' | 'done'
    notified   INTEGER NOT NULL DEFAULT 0,
    done_at    TEXT
);
CREATE TABLE IF NOT EXISTS booking_log (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,  -- changes made in the admin panel, so each can be undone
    appt_id    INTEGER NOT NULL,
    action     TEXT NOT NULL,              -- 'add' | 'confirm' | 'cancel' | 'visited' | 'no_show'; the patient's 'move'; 'told': see tell()
    before     TEXT NOT NULL,              -- JSON: the fields as they were
    reason     TEXT,
    at         TEXT NOT NULL,
    undone_at  TEXT
);
CREATE TABLE IF NOT EXISTS usage (
    month      TEXT NOT NULL,              -- YYYY-MM at the clinic
    kind       TEXT NOT NULL,              -- see bot/usage.py
    n          INTEGER NOT NULL,
    PRIMARY KEY (month, kind)
);
CREATE TABLE IF NOT EXISTS outbox (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    channel    TEXT NOT NULL,
    chat_key   TEXT NOT NULL,
    payload    TEXT NOT NULL,
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS send_queue (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,  -- messages on their way to a messenger, see bot/send_queue.py
    channel    TEXT NOT NULL,
    chat_key   TEXT NOT NULL,              -- erased with the payload when the message is given up
    payload    TEXT NOT NULL,
    created_at TEXT NOT NULL,
    until      TEXT NOT NULL,              -- useless from then on
    next_at    TEXT NOT NULL,              -- not tried before
    tries      INTEGER NOT NULL DEFAULT 0,
    appt_id    INTEGER,                    -- dropped when this appointment is no longer booked
    state      TEXT NOT NULL DEFAULT 'waiting', -- 'waiting' | 'failed' | 'refused'; a sent message is deleted
    ended_at   TEXT
);
CREATE INDEX IF NOT EXISTS idx_appt_start ON appointments (start);
CREATE INDEX IF NOT EXISTS idx_appt_user ON appointments (user_id, start);
CREATE INDEX IF NOT EXISTS idx_outbox_chat ON outbox (channel, chat_key, id);
CREATE INDEX IF NOT EXISTS idx_send_queue ON send_queue (state, channel, chat_key, id);
"""


def _dt(s: str) -> datetime:
    return datetime.strptime(s, FMT)


def _due_by(moment: datetime, start: datetime, hours: list[float]) -> str:
    """The reminders (as in appointments.reminders) of a visit at `start` whose time has come by `moment`."""
    return ",".join(sorted(f"{h:g}" for h in hours if start - timedelta(hours=h) <= moment))


def _make_private(path: Path) -> None:
    """It holds patients' names and phones: only the server's user may read it. SQLite's journal gets the same rights."""
    path.parent.mkdir(parents=True, exist_ok=True)
    if not path.exists():
        path.touch(mode=0o600)
    with suppress(OSError):          # it belongs to another user, who gave us access
        path.chmod(0o600)


class Storage:
    def __init__(self, path: str | Path, before_upgrade: Callable[[], object] | None = None):
        """`before_upgrade` runs before the tables of an existing database are changed; when it fails, nothing is changed."""
        if str(path) != ":memory:":
            _make_private(Path(path))
        self.db = sqlite3.connect(str(path), isolation_level=None, check_same_thread=False)
        self.db.row_factory = sqlite3.Row
        try:
            self._upgrade(before_upgrade)
        except BaseException:
            self.db.close()
            raise

    def _upgrade(self, before: Callable[[], object] | None) -> None:
        version = self.db.execute("PRAGMA user_version").fetchone()[0]       # 0: new, or made before versions were kept
        if version > VERSION:
            raise NewerDatabase(f"version {version}, this kit knows {VERSION}")
        if version == VERSION:
            return
        if before and self.db.execute("SELECT 1 FROM sqlite_master LIMIT 1").fetchone():
            before()
        self.db.executescript(SCHEMA)
        self._migrate()
        self.db.execute(f"PRAGMA user_version = {VERSION}")      # last: an interrupted upgrade starts again

    @contextmanager
    def transaction(self):
        """All changes inside are saved together, or none. Inside another transaction it is part of that one.
        No `await` inside: other tasks share this connection."""
        if self.db.in_transaction:
            yield
            return
        self.db.execute("BEGIN IMMEDIATE")
        try:
            yield
        except BaseException:
            self.db.execute("ROLLBACK")
            raise
        self.db.execute("COMMIT")

    def _migrate(self) -> None:
        """Bring the tables of any earlier version up to date (safe to run again)."""
        have = {r["name"] for r in self.db.execute("PRAGMA table_info(appointments)")}
        for col, ddl in [("confirmed", "INTEGER NOT NULL DEFAULT 0"), ("feedback_sent", "INTEGER NOT NULL DEFAULT 0"),
                         ("rating", "INTEGER"), ("recall_sent", "INTEGER NOT NULL DEFAULT 0"),
                         ("user_key", "TEXT"), ("channel", "TEXT"), ("chat_key", "TEXT"),
                         ("phone_key", "TEXT"), ("origin", "TEXT"), ("campaign", "TEXT"),
                         ("attended", "INTEGER")]:     # 1 visited, 0 no-show, NULL not marked (the doctor marks it)
            if col not in have:
                self.db.execute(f"ALTER TABLE appointments ADD COLUMN {col} {ddl}")
        if "campaign" not in {r["name"] for r in self.db.execute("PRAGMA table_info(requests)")}:
            self.db.execute("ALTER TABLE requests ADD COLUMN campaign TEXT")
        have_wl = {r["name"] for r in self.db.execute("PRAGMA table_info(waitlist)")}
        for col in ["user_key", "channel", "chat_key"]:
            if col not in have_wl:
                self.db.execute(f"ALTER TABLE waitlist ADD COLUMN {col} TEXT")
        # rows written by the Telegram-only versions
        for table in ["appointments", "waitlist"]:
            self.db.execute(f"UPDATE {table} SET user_key = 'telegram:' || user_id, channel = 'telegram', "
                            f"chat_key = CAST(chat_id AS TEXT) WHERE user_key IS NULL")
        self.db.execute("INSERT OR IGNORE INTO contacts (user_key, lang) SELECT 'telegram:' || user_id, lang FROM users")
        self.db.execute("CREATE INDEX IF NOT EXISTS idx_appt_user_key ON appointments (user_key, start)")
        rows = self.db.execute("SELECT id, phone FROM appointments WHERE phone_key IS NULL").fetchall()
        for r in rows:
            self.db.execute("UPDATE appointments SET phone_key = ? WHERE id = ?", (phone_key(r["phone"]), r["id"]))
        self.db.execute("CREATE INDEX IF NOT EXISTS idx_appt_phone_key ON appointments (phone_key, start)")

    # ---- language ----
    def get_lang(self, user_key: str) -> str | None:
        row = self.db.execute("SELECT lang FROM contacts WHERE user_key = ?", (user_key,)).fetchone()
        return row["lang"] if row else None

    def set_lang(self, user_key: str, lang: str) -> None:
        self.db.execute("INSERT INTO contacts (user_key, lang) VALUES (?, ?) "
                        "ON CONFLICT(user_key) DO UPDATE SET lang = excluded.lang", (user_key, lang))

    # ---- conversation state (one open conversation per patient) ----
    def get_session(self, user_key: str) -> dict:
        row = self.db.execute("SELECT state FROM sessions WHERE user_key = ?", (user_key,)).fetchone()
        return json.loads(row["state"]) if row else {}

    def save_session(self, user_key: str, state: dict, now: datetime) -> None:
        if not state:
            self.db.execute("DELETE FROM sessions WHERE user_key = ?", (user_key,))
            return
        self.db.execute("INSERT INTO sessions (user_key, state, updated_at) VALUES (?, ?, ?) "
                        "ON CONFLICT(user_key) DO UPDATE SET state = excluded.state, updated_at = excluded.updated_at",
                        (user_key, json.dumps(state, sort_keys=True), now.strftime(FMT)))

    # ---- appointments ----
    def busy(self, day: date, besides: int | None = None) -> list[tuple[datetime, datetime]]:
        """The taken times of a day. `besides`: without this booking, which is being moved."""
        lo = datetime(day.year, day.month, day.day).strftime(FMT)
        hi = (datetime(day.year, day.month, day.day) + timedelta(days=1)).strftime(FMT)
        rows = self.db.execute("SELECT start, end FROM appointments WHERE status = 'booked' "
                               "AND start < ? AND end > ? AND id != ?", (hi, lo, besides or 0)).fetchall()
        return [(_dt(r["start"]), _dt(r["end"])) for r in rows]

    def book(self, *, user_key: str, channel: str, chat_key: str, lang: str, service_id: str,
             start: datetime, end: datetime, name: str, phone: str, now: datetime,
             limits: dict | None = None, origin: str | None = None, campaign: str | None = None,
             confirmed: bool = False) -> int | None:
        """Insert an appointment unless it overlaps another booked one. Atomic: the overlap and the limits are checked
        in the same transaction as the insert, so two quick requests cannot both pass.

        limits: {"patient": n, "phone": n, "origin_day": n}. Open bookings (future, not cancelled) per patient and per
        phone number; bookings made today from one network origin (website visitors' IP, hashed). Raises BookingLimit."""
        s, e = start.strftime(FMT), end.strftime(FMT)
        pkey = phone_key(phone)
        cur = self.db.cursor()
        cur.execute("BEGIN IMMEDIATE")
        try:
            clash = cur.execute("SELECT 1 FROM appointments WHERE status = 'booked' "
                                "AND start < ? AND end > ? LIMIT 1", (e, s)).fetchone()
            if clash:
                cur.execute("ROLLBACK")
                return None
            if limits and self._over_limit(cur, limits, user_key, pkey, origin, now):
                cur.execute("ROLLBACK")
                raise BookingLimit()
            cur.execute("INSERT INTO appointments (user_id, chat_id, user_key, channel, chat_key, lang, service_id, doctor_id, "
                        "start, end, name, phone, created_at, phone_key, origin, campaign, confirmed) "
                        "VALUES (0, 0, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                        (user_key, channel, chat_key, lang, service_id, DOCTOR, s, e, name, phone, now.strftime(FMT), pkey, origin, campaign,
                         int(confirmed)))
            new_id = cur.lastrowid
            cur.execute("COMMIT")
            return new_id
        except BookingLimit:
            raise
        except Exception:
            cur.execute("ROLLBACK")
            raise

    def move(self, appt_id: int, user_key: str, start: datetime, end: datetime, now: datetime,
             reminder_hours: list[float] = ()) -> sqlite3.Row | None:
        """Give a coming booking of this patient another time. Returns the booking as it was, or None when it is not
        theirs or the time is taken: then nothing has changed. The old time is held until the new one is written."""
        s, e = start.strftime(FMT), end.strftime(FMT)
        with self.transaction():
            row = self.db.execute("SELECT * FROM appointments WHERE id = ? AND user_key = ? AND status = 'booked' AND start > ?",
                                  (appt_id, user_key, now.strftime(FMT))).fetchone()
            if row is None or self.db.execute("SELECT 1 FROM appointments WHERE status = 'booked' AND start < ? AND end > ? AND id != ? "
                                              "LIMIT 1", (e, s, appt_id)).fetchone():
                return None
            # reminders start again for the new time; those whose moment has passed already are not sent late
            passed = _due_by(now, start, reminder_hours)
            self.db.execute("UPDATE appointments SET start = ?, end = ?, confirmed = 0, reminders = ? WHERE id = ?", (s, e, passed, appt_id))
            self.db.execute("DELETE FROM send_queue WHERE state = 'waiting' AND appt_id = ?", (appt_id,))    # they name the old time
            self.log_change(appt_id, "move", {"start": row["start"], "moved_to": s}, now)
        return row

    # ---- closed days that have bookings (bot/closing.py) ----
    def coming(self, now: datetime) -> list[sqlite3.Row]:
        return self.db.execute("SELECT * FROM appointments WHERE status = 'booked' AND start > ? ORDER BY start",
                               (now.strftime(FMT),)).fetchall()

    def tell(self, row: sqlite3.Row, now: datetime, reminder_hours: list[float] = ()) -> None:
        """Note that this patient is told that the day of the booking is closed. The booking stays until they answer, but
        an earlier "I'll come" no longer counts, and reminders that are waiting or due soon are not sent."""
        with self.transaction():
            self.db.execute("UPDATE appointments SET confirmed = 0, reminders = ? WHERE id = ?",
                            (_due_by(now + JUST_TOLD, _dt(row["start"]), reminder_hours), row["id"]))
            self.db.execute("DELETE FROM send_queue WHERE state = 'waiting' AND appt_id = ?", (row["id"],))
            self.log_change(row["id"], "told", {"start": row["start"]}, now)

    def told(self) -> dict[int, bool]:
        """Bookings whose patient was told that the day is closed: id -> did the message arrive (as far as we know).
        Only for the time they have now: after a move it starts anew."""
        rows = self.db.execute("SELECT a.id, l.undone_at FROM booking_log l JOIN appointments a ON a.id = l.appt_id WHERE l.action = 'told' "
                               "AND a.status = 'booked' AND json_extract(l.before, '$.start') = a.start ORDER BY l.id")
        return {r["id"]: r["undone_at"] is None for r in rows}

    def tell_failed(self, appt_id: int, now: datetime) -> None:
        self.db.execute("UPDATE booking_log SET undone_at = ? WHERE appt_id = ? AND action = 'told' AND undone_at IS NULL",
                        (now.strftime(FMT), appt_id))

    def end_unanswered(self, appt_id: int) -> None:
        """The time of a visit that could not take place has come, and the patient never answered."""
        self.db.execute("UPDATE appointments SET status = 'cancelled' WHERE id = ? AND attended IS NULL", (appt_id,))

    def times_moved(self, appt_id: int) -> int:
        return self.db.execute("SELECT COUNT(*) FROM booking_log WHERE appt_id = ? AND action = 'move'", (appt_id,)).fetchone()[0]

    def same_from_panel(self, service_id: str, start: datetime, name: str, phone: str) -> int | None:
        """The booking the doctor has just added with the same words: the button was pressed twice."""
        row = self.db.execute("SELECT id FROM appointments WHERE status = 'booked' AND channel = ? AND service_id = ? AND start = ? "
                              "AND name = ? AND phone_key = ?", (PANEL, service_id, start.strftime(FMT), name, phone_key(phone))).fetchone()
        return row["id"] if row else None

    @staticmethod
    def _over_limit(cur, limits: dict, user_key: str, pkey: str, origin: str | None, now: datetime) -> bool:
        n = now.strftime(FMT)
        open_q = "SELECT COUNT(*) FROM appointments WHERE status = 'booked' AND start > ? AND {} = ?"
        if limits.get("patient") and cur.execute(open_q.format("user_key"), (n, user_key)).fetchone()[0] >= limits["patient"]:
            return True
        if limits.get("phone") and pkey and cur.execute(open_q.format("phone_key"), (n, pkey)).fetchone()[0] >= limits["phone"]:
            return True
        if limits.get("origin_day") and origin:
            day = now.strftime("%Y-%m-%d")
            made = cur.execute("SELECT COUNT(*) FROM appointments WHERE origin = ? AND substr(created_at, 1, 10) = ?",
                               (origin, day)).fetchone()[0]
            if made >= limits["origin_day"]:
                return True
        return False

    def cancel_by_owner(self, appt_id: int, now: datetime) -> sqlite3.Row | None:
        """The doctor cancels any future booking (e.g. a false one). Returns the row, or None."""
        row = self.db.execute("SELECT * FROM appointments WHERE id = ? AND status = 'booked' AND start > ?",
                              (appt_id, now.strftime(FMT))).fetchone()
        if row:
            self.db.execute("UPDATE appointments SET status = 'cancelled' WHERE id = ?", (appt_id,))
        return row

    # ---- the doctor's changes from the admin panel (each one is logged and can be undone) ----
    def confirm_by_owner(self, appt_id: int, now: datetime) -> sqlite3.Row | None:
        """The doctor marks a future booking as confirmed (e.g. after a phone call). Returns the row as it was."""
        row = self.db.execute("SELECT * FROM appointments WHERE id = ? AND status = 'booked' AND confirmed = 0 AND start > ?",
                              (appt_id, now.strftime(FMT))).fetchone()
        if row:
            self.db.execute("UPDATE appointments SET confirmed = 1 WHERE id = ?", (appt_id,))
        return row

    def mark_attended(self, appt_id: int, attended: bool, now: datetime) -> sqlite3.Row | None:
        """Visited or no-show, for a booking that has started. Returns the row as it was."""
        row = self.db.execute("SELECT * FROM appointments WHERE id = ? AND status = 'booked' AND start <= ?",
                              (appt_id, now.strftime(FMT))).fetchone()
        if row and row["attended"] != int(attended):
            self.db.execute("UPDATE appointments SET attended = ? WHERE id = ?", (int(attended), appt_id))
            return row
        return None

    def restore_cancelled(self, appt_id: int, now: datetime) -> sqlite3.Row | None:
        """Undo a cancellation: only for a future time that nobody else has booked since. Atomic like book()."""
        cur = self.db.cursor()
        cur.execute("BEGIN IMMEDIATE")
        try:
            row = cur.execute("SELECT * FROM appointments WHERE id = ? AND status = 'cancelled' AND start > ?",
                              (appt_id, now.strftime(FMT))).fetchone()
            if row is None or cur.execute("SELECT 1 FROM appointments WHERE status = 'booked' AND start < ? AND end > ? LIMIT 1",
                                          (row["end"], row["start"])).fetchone():
                cur.execute("ROLLBACK")
                return None
            cur.execute("UPDATE appointments SET status = 'booked' WHERE id = ?", (appt_id,))
            cur.execute("COMMIT")
            return row
        except Exception:
            cur.execute("ROLLBACK")
            raise

    def set_fields(self, appt_id: int, fields: dict) -> None:
        """Put back fields saved in booking_log.before (cancel is undone with restore_cancelled)."""
        keep = {k: v for k, v in fields.items() if k in ("confirmed", "attended")}
        if keep:
            self.db.execute(f"UPDATE appointments SET {', '.join(f'{k} = ?' for k in keep)} WHERE id = ?", (*keep.values(), appt_id))

    def log_change(self, appt_id: int, action: str, before: dict, now: datetime, reason: str | None = None) -> int:
        cur = self.db.execute("INSERT INTO booking_log (appt_id, action, before, reason, at) VALUES (?, ?, ?, ?, ?)",
                              (appt_id, action, json.dumps(before), reason, now.strftime(FMT)))
        return int(cur.lastrowid)

    def recent_changes(self, limit: int = 10) -> list[sqlite3.Row]:
        return self.db.execute("SELECT l.*, a.start, a.name, a.service_id FROM booking_log l JOIN appointments a ON a.id = l.appt_id "
                               "WHERE l.action != 'told' ORDER BY l.id DESC LIMIT ?", (limit,)).fetchall()

    def get_change(self, log_id: int) -> sqlite3.Row | None:
        return self.db.execute("SELECT * FROM booking_log WHERE id = ?", (log_id,)).fetchone()

    def is_last_change(self, log_id: int, appt_id: int) -> bool:
        """Only the newest change of a booking can be undone, so undos never cross each other."""
        row = self.db.execute("SELECT MAX(id) AS m FROM booking_log WHERE appt_id = ? AND undone_at IS NULL", (appt_id,)).fetchone()
        return row["m"] == log_id

    def mark_undone(self, log_id: int, now: datetime) -> None:
        self.db.execute("UPDATE booking_log SET undone_at = ? WHERE id = ?", (now.strftime(FMT), log_id))

    def secret(self, name: str) -> str:
        """A random key kept in this database, created on first use (e.g. to hash visitors' IP addresses)."""
        import secrets
        row = self.db.execute("SELECT value FROM meta WHERE key = ?", (f"secret:{name}",)).fetchone()
        if row:
            return row["value"]
        self.db.execute("INSERT OR IGNORE INTO meta (key, value) VALUES (?, ?)", (f"secret:{name}", secrets.token_hex(32)))
        return self.db.execute("SELECT value FROM meta WHERE key = ?", (f"secret:{name}",)).fetchone()["value"]

    def note(self, key: str) -> str:
        """A small remembered value, "" when it was never set."""
        row = self.db.execute("SELECT value FROM meta WHERE key = ?", (key,)).fetchone()
        return row["value"] if row else ""

    def set_note(self, key: str, value: str) -> None:
        self.db.execute("INSERT INTO meta (key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value", (key, value))

    # ---- monthly counts (bot/usage.py) ----
    def usage_add(self, month: str, kind: str) -> None:
        self.db.execute("INSERT INTO usage (month, kind, n) VALUES (?, ?, 1) ON CONFLICT(month, kind) DO UPDATE SET n = n + 1", (month, kind))

    def usage_of(self, month: str) -> dict[str, int]:
        return {r["kind"]: r["n"] for r in self.db.execute("SELECT kind, n FROM usage WHERE month = ?", (month,))}

    def usage_first_month(self) -> str | None:
        return self.db.execute("SELECT MIN(month) FROM usage").fetchone()[0]

    def upcoming_for_user(self, user_key: str, now: datetime) -> list[sqlite3.Row]:
        return self.db.execute("SELECT * FROM appointments WHERE user_key = ? AND status = 'booked' AND start > ? "
                               "ORDER BY start", (user_key, now.strftime(FMT))).fetchall()

    def cancel(self, appt_id: int, user_key: str, now: datetime) -> sqlite3.Row | None:
        """Cancel a future appointment that belongs to user_key. Returns the row, or None."""
        row = self.db.execute("SELECT * FROM appointments WHERE id = ? AND user_key = ? AND status = 'booked' AND start > ?",
                              (appt_id, user_key, now.strftime(FMT))).fetchone()
        if row:
            self.db.execute("UPDATE appointments SET status = 'cancelled' WHERE id = ?", (appt_id,))
        return row

    def day_schedule(self, day: date) -> list[sqlite3.Row]:
        lo = datetime(day.year, day.month, day.day).strftime(FMT)
        hi = (datetime(day.year, day.month, day.day) + timedelta(days=1)).strftime(FMT)
        return self.db.execute("SELECT * FROM appointments WHERE status = 'booked' AND start >= ? AND start < ? "
                               "ORDER BY start", (lo, hi)).fetchall()

    # ---- reminders ----
    def due_reminders(self, now: datetime, hours: list[float]) -> list[tuple[sqlite3.Row, float]]:
        """Reminders whose time has come. Reminders that were already in the past when the
        appointment was booked are marked as handled without being sent."""
        due = []
        rows = self.db.execute("SELECT * FROM appointments WHERE status = 'booked' AND start > ? AND chat_key != ''",
                               (now.strftime(FMT),)).fetchall()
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

    def overdue_reminders(self, now: datetime, hours: list[float], grace_minutes: int = 10) -> int:
        """Reminders that should have gone out more than `grace_minutes` ago but were not sent (read-only)."""
        late = now - timedelta(minutes=grace_minutes)
        n = 0
        for r in self.db.execute("SELECT start, created_at, reminders FROM appointments WHERE status = 'booked' AND start > ? AND chat_key != ''",
                                 (now.strftime(FMT),)):
            sent = set(filter(None, r["reminders"].split(",")))
            start, created = _dt(r["start"]), _dt(r["created_at"])
            n += sum(1 for h in hours if f"{h:g}" not in sent and created < start - timedelta(hours=h) <= late)
        return n

    def ping(self) -> bool:
        return self.db.execute("SELECT 1").fetchone()[0] == 1

    def mark_reminded(self, appt_id: int, h: float) -> None:
        row = self.db.execute("SELECT reminders FROM appointments WHERE id = ?", (appt_id,)).fetchone()
        sent = set(filter(None, row["reminders"].split(","))) | {f"{h:g}"}
        self.db.execute("UPDATE appointments SET reminders = ? WHERE id = ?", (",".join(sorted(sent)), appt_id))

    # ---- attendance confirmation ----
    def confirm_attendance(self, appt_id: int, user_key: str, now: datetime) -> sqlite3.Row | None:
        row = self.db.execute("SELECT * FROM appointments WHERE id = ? AND user_key = ? AND status = 'booked' AND start > ?",
                              (appt_id, user_key, now.strftime(FMT))).fetchone()
        if row:
            self.db.execute("UPDATE appointments SET confirmed = 1 WHERE id = ?", (appt_id,))
        return row

    def future_bookings(self, service_ids: list[str], now: datetime) -> int:
        """Booked appointments still ahead for these services (they stay booked when a service is removed)."""
        if not service_ids:
            return 0
        marks = ",".join("?" * len(service_ids))
        return self.db.execute(f"SELECT COUNT(*) FROM appointments WHERE status = 'booked' AND start > ? AND service_id IN ({marks})",
                               (now.strftime(FMT), *service_ids)).fetchone()[0]

    def get(self, appt_id: int) -> sqlite3.Row | None:
        return self.db.execute("SELECT * FROM appointments WHERE id = ?", (appt_id,)).fetchone()

    # ---- closed days (vacation, conference, sick day) ----
    def add_block(self, day: date, now: datetime) -> bool:
        if self.is_blocked(day):
            return False
        self.db.execute("INSERT INTO blocks (day, doctor_id, created_at) VALUES (?, NULL, ?)", (day.isoformat(), now.strftime(FMT)))
        return True

    def remove_block(self, day: date) -> bool:
        cur = self.db.execute("DELETE FROM blocks WHERE day = ?", (day.isoformat(),))
        return cur.rowcount > 0

    def is_blocked(self, day: date) -> bool:
        return self.db.execute("SELECT 1 FROM blocks WHERE day = ? LIMIT 1", (day.isoformat(),)).fetchone() is not None

    def blocks_from(self, day: date) -> list[sqlite3.Row]:
        return self.db.execute("SELECT DISTINCT day FROM blocks WHERE day >= ? ORDER BY day", (day.isoformat(),)).fetchall()

    # ---- waitlist ----
    def add_waitlist(self, *, user_key: str, channel: str, chat_key: str, lang: str, service_id: str, day: date, now: datetime) -> bool:
        dup = self.db.execute("SELECT 1 FROM waitlist WHERE user_key = ? AND service_id = ? AND day = ? AND notified = 0",
                              (user_key, service_id, day.isoformat())).fetchone()
        if dup:
            return False
        self.db.execute("INSERT INTO waitlist (user_id, chat_id, user_key, channel, chat_key, lang, service_id, doctor_id, day, created_at) "
                        "VALUES (0, 0, ?, ?, ?, ?, ?, NULL, ?, ?)",
                        (user_key, channel, chat_key, lang, service_id, day.isoformat(), now.strftime(FMT)))
        return True

    def waiting_for(self, day: date) -> list[sqlite3.Row]:
        return self.db.execute("SELECT * FROM waitlist WHERE day = ? AND notified = 0 ORDER BY created_at, id",
                               (day.isoformat(),)).fetchall()

    def get_waitlist(self, wl_id: int) -> sqlite3.Row | None:
        return self.db.execute("SELECT * FROM waitlist WHERE id = ?", (wl_id,)).fetchone()

    def mark_waitlist_notified(self, wl_id: int) -> None:
        self.db.execute("UPDATE waitlist SET notified = 1 WHERE id = ?", (wl_id,))

    # ---- feedback after the visit ----
    def due_feedback(self, now: datetime, delay_hours: float) -> list[sqlite3.Row]:
        upper = (now - timedelta(hours=delay_hours)).strftime(FMT)
        lower = (now - timedelta(days=3)).strftime(FMT)  # don't ask about old visits (e.g. after downtime)
        return self.db.execute("SELECT * FROM appointments WHERE status = 'booked' AND feedback_sent = 0 AND end <= ? AND end >= ? AND chat_key != '' "
                               "AND (attended IS NULL OR attended = 1)",
                               (upper, lower)).fetchall()

    def mark_feedback_sent(self, appt_id: int) -> None:
        self.db.execute("UPDATE appointments SET feedback_sent = 1 WHERE id = ?", (appt_id,))

    def set_rating(self, appt_id: int, user_key: str, rating: int) -> sqlite3.Row | None:
        row = self.db.execute("SELECT * FROM appointments WHERE id = ? AND user_key = ? AND rating IS NULL", (appt_id, user_key)).fetchone()
        if row:
            self.db.execute("UPDATE appointments SET rating = ? WHERE id = ?", (rating, appt_id))
        return row

    # ---- recall (e.g. check-up every 6 months) ----
    def due_recalls(self, now: datetime, recall_months: dict[str, int]) -> list[sqlite3.Row]:
        out = []
        if not recall_months:
            return out
        marks = ",".join("?" * len(recall_months))
        rows = self.db.execute(f"SELECT * FROM appointments WHERE status = 'booked' AND recall_sent = 0 AND end <= ? AND service_id IN ({marks}) AND chat_key != '' "
                               "AND (attended IS NULL OR attended = 1)",
                               (now.strftime(FMT), *recall_months)).fetchall()
        for r in rows:
            due_at = _dt(r["end"]) + timedelta(days=round(30.44 * recall_months[r["service_id"]]))
            if due_at > now:
                continue
            later = self.db.execute("SELECT 1 FROM appointments WHERE (user_key = ? OR channel = ? AND phone_key = ?) "
                                    "AND status = 'booked' AND start > ? LIMIT 1", (r["user_key"], PANEL, r["phone_key"], r["end"])).fetchone()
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

    # ---- website chat: anonymous visitor tokens (stored hashed) ----
    def add_web_token(self, token_hash: str, now: datetime) -> None:
        self.db.execute("INSERT OR IGNORE INTO web_tokens (token_hash, created_at) VALUES (?, ?)",
                        (token_hash, now.strftime(FMT)))

    def has_web_token(self, token_hash: str) -> bool:
        return self.db.execute("SELECT 1 FROM web_tokens WHERE token_hash = ?", (token_hash,)).fetchone() is not None

    # ---- outbox: messages for channels without push (website chat), read by the visitor's next connection ----
    def outbox_add(self, channel: str, chat_key: str, payload: dict, now: datetime) -> int:
        cur = self.db.execute("INSERT INTO outbox (channel, chat_key, payload, created_at) VALUES (?, ?, ?, ?)",
                              (channel, chat_key, json.dumps(payload, ensure_ascii=False), now.strftime(FMT)))
        return int(cur.lastrowid)

    def outbox_after(self, channel: str, chat_key: str, after: int, limit: int = 50) -> list[tuple[int, dict]]:
        rows = self.db.execute("SELECT id, payload FROM outbox WHERE channel = ? AND chat_key = ? AND id > ? "
                               "ORDER BY id LIMIT ?", (channel, chat_key, after, limit)).fetchall()
        return [(int(r["id"]), json.loads(r["payload"])) for r in rows]

    def outbox_prune(self, before: datetime) -> int:
        return self.db.execute("DELETE FROM outbox WHERE created_at < ?", (before.strftime(FMT),)).rowcount

    # ---- open requests: questions for the doctor and unfinished bookings (nothing gets lost) ----
    def add_request(self, *, user_key: str, channel: str, chat_key: str, lang: str, kind: str, now: datetime,
                    text: str | None = None, service_id: str | None = None, step: str | None = None, phone: str | None = None,
                    campaign: str | None = None) -> int:
        cur = self.db.execute("INSERT INTO requests (user_key, channel, chat_key, lang, kind, text, service_id, step, phone, created_at, campaign) "
                              "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                              (user_key, channel, chat_key, lang, kind, text, service_id, step, phone, now.strftime(FMT), campaign))
        return int(cur.lastrowid)

    def questions_since(self, since: datetime) -> int:
        """Questions patients sent to the doctor since `since` (requests are kept for requests.keep_days)."""
        return self.db.execute("SELECT COUNT(*) FROM requests WHERE kind = 'question' AND created_at >= ?",
                               (since.strftime(FMT),)).fetchone()[0]

    def web_visitors_since(self, since: datetime) -> int:
        """New website-chat visitors since `since` (one per token the server issued)."""
        return self.db.execute("SELECT COUNT(*) FROM web_tokens WHERE created_at >= ?", (since.strftime(FMT),)).fetchone()[0]

    # ---- ad campaigns: the first code a patient came with ----
    def campaign_arrive(self, user_key: str, campaign: str, now: datetime) -> None:
        """Keep the first campaign only; later codes from the same patient do not replace it."""
        self.db.execute("INSERT OR IGNORE INTO arrivals (user_key, campaign, first_at) VALUES (?, ?, ?)",
                        (user_key, campaign, now.strftime(FMT)))

    def campaign_of(self, user_key: str) -> str | None:
        row = self.db.execute("SELECT campaign FROM arrivals WHERE user_key = ?", (user_key,)).fetchone()
        return row["campaign"] if row else None

    def campaign_arrivals(self, since: datetime) -> dict[str, int]:
        """Patients who first came with each campaign since `since` (the "conversations" an ad started)."""
        rows = self.db.execute("SELECT campaign, COUNT(*) AS n FROM arrivals WHERE first_at >= ? GROUP BY campaign",
                               (since.strftime(FMT),)).fetchall()
        return {r["campaign"]: r["n"] for r in rows}

    def get_request(self, req_id: int) -> sqlite3.Row | None:
        return self.db.execute("SELECT * FROM requests WHERE id = ?", (req_id,)).fetchone()

    def open_requests(self, limit: int = 30) -> list[sqlite3.Row]:
        return self.db.execute("SELECT * FROM requests WHERE status = 'new' ORDER BY id LIMIT ?", (limit,)).fetchall()

    def unnotified_requests(self) -> list[sqlite3.Row]:
        return self.db.execute("SELECT * FROM requests WHERE status = 'new' AND notified = 0 ORDER BY id").fetchall()

    def mark_requests_notified(self, ids: list[int]) -> None:
        self.db.executemany("UPDATE requests SET notified = 1 WHERE id = ?", [(i,) for i in ids])

    def request_done(self, req_id: int, now: datetime) -> sqlite3.Row | None:
        """Mark one open request done. Returns it, or None if it was already done or does not exist."""
        row = self.db.execute("SELECT * FROM requests WHERE id = ? AND status = 'new'", (req_id,)).fetchone()
        if row:
            self.db.execute("UPDATE requests SET status = 'done', done_at = ? WHERE id = ?", (now.strftime(FMT), req_id))
        return row

    def close_unfinished(self, user_key: str, now: datetime) -> None:
        """The patient finished the booking after all: their open "unfinished" requests are done."""
        self.db.execute("UPDATE requests SET status = 'done', done_at = ? WHERE user_key = ? AND kind = 'unfinished' AND status = 'new'",
                        (now.strftime(FMT), user_key))

    def prune_requests(self, before: datetime) -> int:
        return self.db.execute("DELETE FROM requests WHERE created_at < ?", (before.strftime(FMT),)).rowcount

    # ---- the doctor talks with a patient (answers from Telegram reach the website chat) ----
    def talk_start(self, row: sqlite3.Row, until: datetime) -> None:
        self.db.execute("INSERT INTO talks (user_key, request_id, channel, chat_key, lang, until) VALUES (?, ?, ?, ?, ?, ?) "
                        "ON CONFLICT(user_key) DO UPDATE SET request_id = excluded.request_id, channel = excluded.channel, "
                        "chat_key = excluded.chat_key, lang = excluded.lang, until = excluded.until",
                        (row["user_key"], row["id"], row["channel"], row["chat_key"], row["lang"], until.strftime(FMT)))

    def talk_for(self, user_key: str, now: datetime) -> sqlite3.Row | None:
        """The patient's conversation with the doctor, if it has not timed out."""
        return self.db.execute("SELECT * FROM talks WHERE user_key = ? AND until > ?", (user_key, now.strftime(FMT))).fetchone()

    def talk_by_request(self, request_id: int) -> sqlite3.Row | None:
        return self.db.execute("SELECT * FROM talks WHERE request_id = ?", (request_id,)).fetchone()

    def talk_extend(self, user_key: str, until: datetime) -> None:
        self.db.execute("UPDATE talks SET until = ? WHERE user_key = ?", (until.strftime(FMT), user_key))

    def talk_end(self, user_key: str) -> None:
        self.db.execute("DELETE FROM talks WHERE user_key = ?", (user_key,))

    def talks_ended(self, now: datetime) -> list[sqlite3.Row]:
        """Conversations that timed out; they are removed."""
        rows = self.db.execute("SELECT * FROM talks WHERE until <= ?", (now.strftime(FMT),)).fetchall()
        self.db.execute("DELETE FROM talks WHERE until <= ?", (now.strftime(FMT),))
        return rows

    def stale_sessions(self, before: datetime, steps: tuple[str, ...]) -> list[tuple[str, dict]]:
        """Sessions left in one of `steps` since `before` that have not been reminded yet."""
        marks = ",".join("?" * len(steps))
        rows = self.db.execute(f"SELECT user_key, state FROM sessions WHERE updated_at <= ? AND json_extract(state, '$.step') IN ({marks}) "
                               "AND json_extract(state, '$.nudged') IS NULL", (before.strftime(FMT), *steps)).fetchall()
        return [(r["user_key"], json.loads(r["state"])) for r in rows]

    def prune_sessions(self, before: datetime) -> int:
        """Forget conversations nobody touched since `before` (the patient starts again from the menu)."""
        return self.db.execute("DELETE FROM sessions WHERE updated_at < ?", (before.strftime(FMT),)).rowcount
