"""Daily copies of the database, restoring them, and the database's own version number (#84)."""
import asyncio
import hashlib
import json
import os
import signal
import sqlite3
import stat
import subprocess
import sys
import zipfile
from datetime import datetime, timedelta

import pytest

from bot import __main__ as program
from bot import backup_cli
from bot.backup import KEEP, BackupError, Backups
from bot.config import ROOT
from bot.core.health import Health
from bot.files import act_as_owner, hold
from bot.storage import VERSION, NewerDatabase, Storage
from helpers import dispatcher_for
from test_plans_health import At, book, clinic
from test_without_telegram import Program

NOW = datetime(2030, 1, 7, 12, 0)


class Clinic:
    """One installation in a temporary folder, with a clock the test moves."""

    def __init__(self, folder):
        self.folder, self.now = folder, NOW
        self.path = folder / "clinic.db"
        self.db = Storage(self.path)
        self.backups = Backups(self.path, folder, folder / "backups", now=lambda: self.now)

    def book(self, day=1, user="1"):
        return book(self.db, NOW + timedelta(days=day), user=user)

    def damage(self):
        """Overwrite the middle of the file, as a failing disk would."""
        self.db.db.close()
        size = self.path.stat().st_size
        with open(self.path, "r+b") as f:
            f.seek(4096)
            f.write(os.urandom(size - 4096))

    def rows(self):
        db = Storage(self.path)
        try:
            return [r["user_key"] for r in db.all_appointments()]
        finally:
            db.db.close()


@pytest.fixture
def c(tmp_path):
    return Clinic(tmp_path)


def mode(path):
    return stat.S_IMODE(path.stat().st_mode)


# ---------- the issue's own test ----------
def test_a_damaged_database_comes_back_from_the_copy(c):
    c.book(user="1")
    c.book(day=2, user="2")
    c.backups.make()
    c.damage()
    with pytest.raises(sqlite3.DatabaseError):
        Storage(c.path).all_appointments()
    done = c.backups.restore(c.backups.copies()[0])
    assert c.rows() == ["telegram:1", "telegram:2"] and done.bookings == 2


# ---------- making copies ----------
def test_a_copy_is_whole_private_and_made_while_the_bot_writes(c):
    (c.folder / "doctor.json").write_text('{"name": "Dr"}')
    (c.folder / "secrets.json").write_text('{"telegram_token": "123:secret"}')
    c.book()
    with c.db.transaction():                                # someone is in the middle of a change: it is not in the copy
        c.db.set_note("half", "x")
        copy = c.backups.make()
    assert mode(copy.path) == 0o600 and mode(c.folder / "backups") == 0o700
    with zipfile.ZipFile(copy.path) as z:
        assert sorted(z.namelist()) == ["clinic.db", "doctor.json", "manifest.json"]      # no tokens, no password
        manifest = json.loads(z.read("manifest.json"))
        assert manifest["files"]["clinic.db"] == hashlib.sha256(z.read("clinic.db")).hexdigest()
    assert manifest["database_version"] == VERSION
    assert [p.name for p in (c.folder / "backups").iterdir()] == [copy.path.name]          # nothing half-made is left


def test_one_copy_a_day_and_the_last_fourteen_are_kept(c):
    c.book()
    assert c.backups.daily() and c.backups.daily() is None
    c.now += timedelta(hours=13)                            # 01:00: a new day, but not night work yet
    assert c.backups.daily() is None
    c.now += timedelta(hours=2)
    assert c.backups.daily()
    for _ in range(20):
        c.now += timedelta(days=1)
        assert c.backups.daily()
    days = [x.made_at.date() for x in c.backups.copies()]
    assert KEEP == 14 and len(days) == 14 and days[0] == c.now.date() and days == sorted(days, reverse=True)


def test_after_a_break_the_copy_does_not_wait_for_the_night(c):
    c.backups.daily()
    c.now = datetime(2030, 1, 11, 0, 30)                    # the server was off for three days
    assert c.backups.daily()


def test_copies_of_another_kind_do_not_push_out_the_daily_ones(c):
    c.book()
    c.backups.daily()
    for _ in range(16):
        c.now += timedelta(minutes=1)
        c.backups.make("manual")
    kinds = [x.kind for x in c.backups.copies()]
    assert kinds.count("manual") == 14 and kinds.count("daily") == 1


def test_a_damaged_database_is_noticed_and_the_good_copies_stay(c):
    c.book()
    for _ in range(14):
        c.backups.daily()
        c.now += timedelta(days=1)
    good = c.backups.copies()
    c.damage()
    assert c.backups.daily() is None and c.backups.error == "the database is damaged"
    assert c.backups.copies() == good


def test_no_room_on_the_disk_is_reported(c, monkeypatch):
    def full(*a, **kw):
        raise OSError(28, "No space left on device")
    monkeypatch.setattr(zipfile.ZipFile, "write", full)
    assert c.backups.daily() is None and "No space left on device" in c.backups.error
    assert c.backups.copies() == []
    monkeypatch.undo()
    assert c.backups.daily() and c.backups.error is None


# ---------- restoring ----------
def test_restoring_keeps_what_was_there_before(c):
    c.book(user="1")
    copy = c.backups.make()
    c.book(day=2, user="2")
    c.db.db.close()
    done = c.backups.restore(copy)
    assert c.rows() == ["telegram:1"] and mode(c.path) == 0o600
    kept = Storage(done.before / "clinic.db")
    assert [r["user_key"] for r in kept.all_appointments()] == ["telegram:1", "telegram:2"] and mode(done.before) == 0o700


def test_a_left_over_journal_is_not_applied_to_the_restored_database(c):
    c.book(user="1")
    copy = c.backups.make()
    c.db.db.close()
    journal = c.folder / "clinic.db-journal"
    journal.write_bytes(b"left by a crash")
    done = c.backups.restore(copy)
    assert not journal.exists() and (done.before / "clinic.db-journal").read_bytes() == b"left by a crash"
    assert c.rows() == ["telegram:1"]


def test_a_database_that_cannot_even_be_read_is_replaced(c):
    """A failing disk: the old file is moved aside without reading it."""
    c.book(user="1")
    copy = c.backups.make()
    c.db.db.close()
    c.path.chmod(0)
    done = c.backups.restore(copy)
    assert c.rows() == ["telegram:1"] and (done.before / "clinic.db").exists()


def test_settings_and_plan_come_back_only_when_missing_or_asked_for(c):
    doctor, plan = c.folder / "doctor.json", c.folder / "plan.json"
    doctor.write_text('{"v": 1}')
    plan.write_text('{"p": 1}')
    copy = c.backups.make()
    c.db.db.close()
    doctor.write_text('{"v": 2}')
    plan.unlink()
    done = c.backups.restore(copy)
    assert (doctor.read_text(), plan.read_text()) == ('{"v": 2}', '{"p": 1}') and done.files == ["clinic.db", "plan.json"]
    done = c.backups.restore(copy, settings=True)
    assert doctor.read_text() == '{"v": 1}' and (done.before / "doctor.json").read_text() == '{"v": 2}'


def test_a_damaged_or_foreign_copy_changes_nothing(c, tmp_path):
    c.book(user="1")
    copy = c.backups.make()
    c.db.db.close()
    data = bytearray(copy.path.read_bytes())
    data[len(data) // 2] ^= 0xFF
    copy.path.write_bytes(data)
    before = c.path.read_bytes()
    with pytest.raises(BackupError):
        c.backups.restore(copy)
    strange = tmp_path / "x.zip"
    with zipfile.ZipFile(strange, "w") as z:
        z.writestr("../../evil.txt", "x")
    with pytest.raises(BackupError):
        c.backups.restore(c.backups.find(str(strange)))
    assert c.path.read_bytes() == before and not list(c.folder.glob("before-restore-*"))


def test_a_copy_whose_content_was_changed_is_refused(c, tmp_path):
    c.book()
    copy, changed = c.backups.make(), tmp_path / "changed.zip"
    c.db.db.close()
    with zipfile.ZipFile(copy.path) as old, zipfile.ZipFile(changed, "w") as new:
        for name in old.namelist():
            new.writestr(name, old.read(name).replace(b"Ann", b"Bob"))
    with pytest.raises(BackupError, match="damaged"):
        c.backups.restore(c.backups.find(str(changed)))


def test_a_copy_from_a_newer_kit_is_refused(c):
    c.db.db.execute(f"PRAGMA user_version = {VERSION + 1}")
    copy = c.backups.make()
    c.db.db.close()
    with pytest.raises(BackupError, match="newer"):
        c.backups.restore(copy)


def test_old_buttons_and_chat_positions_do_not_meet_new_rows(c):
    """Rows made after the copy are gone, but patients still hold their numbers: a number is never given out again."""
    copy = c.backups.make()
    lost = c.book(user="1")
    seen = c.db.outbox_add("webchat", "v", {"html": "x"}, NOW)
    c.db.db.close()
    c.backups.restore(copy)
    c.db = Storage(c.path)
    assert c.book(user="2") > lost and c.db.outbox_add("webchat", "v", {"html": "y"}, NOW) > seen


def test_nothing_is_restored_under_a_running_bot(c):
    copy = c.backups.make()
    running = hold(c.backups.lock, shared=True)
    with pytest.raises(BackupError, match="Stop the bot"):
        c.backups.restore(copy)
    running.close()
    c.db.db.close()
    assert c.backups.restore(copy)


# ---------- the version of the database ----------
def test_a_new_database_has_the_version_and_is_private(c):
    assert c.db.db.execute("PRAGMA user_version").fetchone()[0] == VERSION and mode(c.path) == 0o600


def test_an_existing_database_becomes_private(c):
    c.db.db.close()
    c.path.chmod(0o644)
    Storage(c.path)
    assert mode(c.path) == 0o600


def test_an_older_database_is_copied_before_the_upgrade(c):
    c.book(user="1")
    c.db.db.execute("DROP TABLE send_queue")                # as before #81
    c.db.db.execute("PRAGMA user_version = 0")
    c.db.db.close()
    calls = []

    def before():
        calls.append(c.backups.make("upgrade"))
    db = Storage(c.path, before_upgrade=before)
    assert db.db.execute("PRAGMA user_version").fetchone()[0] == VERSION and db.db.execute("SELECT * FROM send_queue").fetchall() == []
    db.db.close()
    Storage(c.path, before_upgrade=before).db.close()
    assert len(calls) == 1
    with zipfile.ZipFile(calls[0].path) as z:
        assert json.loads(z.read("manifest.json"))["database_version"] == 0


def test_without_a_copy_the_old_database_is_not_touched(c):
    c.db.db.execute("DROP TABLE send_queue")
    c.db.db.execute("PRAGMA user_version = 0")
    c.db.db.close()
    before = c.path.read_bytes()

    def fails():
        raise BackupError("no room")
    with pytest.raises(BackupError):
        Storage(c.path, before_upgrade=fails)
    assert c.path.read_bytes() == before


def test_a_new_database_needs_no_copy(tmp_path):
    Storage(tmp_path / "new.db", before_upgrade=lambda: pytest.fail("nothing to copy"))


def test_a_database_from_a_newer_kit_is_not_opened(c):
    c.db.db.execute(f"PRAGMA user_version = {VERSION + 1}")
    c.db.db.close()
    with pytest.raises(NewerDatabase):
        Storage(c.path)


def test_the_version_is_raised_with_every_change_of_the_tables():
    db = Storage(":memory:").db
    tables = [r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite_%' ORDER BY name")]
    shape = {t: [tuple(r)[1:] for r in db.execute(f"PRAGMA table_info({t})")] for t in tables}
    shape["indexes"] = [r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type = 'index' AND name NOT LIKE 'sqlite_%' ORDER BY name")]
    fingerprint = hashlib.sha256(json.dumps(shape).encode()).hexdigest()[:12]
    assert (VERSION, fingerprint) == (1, "b5f32e7a4cc5"), "the tables changed: raise VERSION in bot/storage.py, then write the new pair here"


# ---------- health ----------
def test_health_says_when_the_last_copy_was_made(c):
    c.book(day=30)
    e = At(clinic("standard"), c.db, now=NOW)
    h = Health(e, jobs_expected=False, backups=c.backups)
    assert h.report()["backup"] == {"last": None, "copies": 0}
    c.backups.daily()
    assert h.report()["backup"] == {"last": "2030-01-07T12:00", "copies": 1} and h.report()["problems"] == []
    e._now = c.now = NOW + timedelta(days=3)
    assert "the last copy of the database is 3 days old" in h.report()["problems"]
    c.backups.error = "the database is damaged"
    assert "the database could not be copied: the database is damaged" in h.report()["problems"]


def test_a_running_bot_without_any_copy_is_a_problem_after_a_while(c):
    h = Health(At(clinic("standard"), c.db, now=NOW), backups=c.backups)
    assert not [p for p in h.report()["problems"] if "copy" in p]
    h.started -= 3600
    assert "there is no copy of the database" in h.report()["problems"]


# ---------- the commands ----------
def cli(c, *argv):
    return backup_cli.main(list(argv), c.backups)


def test_commands_make_list_and_restore(c, capsys):
    c.book(user="1")
    assert cli(c, "backup") == 0 and cli(c, "backup", "list") == 0
    name = c.backups.copies()[0].path.name
    assert name in capsys.readouterr().out
    c.damage()
    assert cli(c, "restore", "latest") == 0
    out = capsys.readouterr().out
    assert "1 booking" in out and "before-restore-" in out and c.rows() == ["telegram:1"]
    assert cli(c, "restore", name) == 0


def test_commands_explain_what_is_wrong(c, capsys):
    assert cli(c, "restore", "latest") == 1 and "no copies" in capsys.readouterr().out.lower()
    c.book()
    cli(c, "backup")
    assert cli(c, "restore", "nothing.zip") == 1
    c.damage()
    assert cli(c, "backup") == 1 and "damaged" in capsys.readouterr().out


def test_a_copy_moved_to_a_new_server_restores_everything(c, tmp_path_factory, capsys):
    c.book(user="1")
    (c.folder / "doctor.json").write_text('{"v": 1}')
    copy = c.backups.make()
    new = tmp_path_factory.mktemp("new")
    there = Backups(new / "clinic.db", new, new / "backups")
    assert backup_cli.main(["restore", str(copy.path)], there) == 0
    db = Storage(new / "clinic.db")
    assert len(db.all_appointments()) == 1 and (new / "doctor.json").read_text() == '{"v": 1}'
    db.db.close()


def test_with_sudo_the_files_belong_to_the_user_of_the_bot(tmp_path, monkeypatch):
    """Otherwise the bot could not open the restored database (0600)."""
    became = []
    monkeypatch.setattr(os, "geteuid", lambda: 0)
    monkeypatch.setattr(os, "setegid", lambda g: became.append(("group", g)))
    monkeypatch.setattr(os, "seteuid", lambda u: became.append(("user", u)))
    act_as_owner(tmp_path / "not" / "yet" / "there")
    s = tmp_path.stat()
    assert became == [("group", s.st_gid), ("user", s.st_uid)]


def test_without_sudo_nothing_changes(tmp_path, monkeypatch):
    monkeypatch.setattr(os, "geteuid", lambda: 1000)
    monkeypatch.setattr(os, "seteuid", lambda u: pytest.fail("not root"))
    act_as_owner(tmp_path)


def _env(folder, **more):
    return {**os.environ, "DATA_DIR": str(folder), "DB_PATH": str(folder / "clinic.db"), "BACKUP_DIR": "", "WEB_PORT": "",
            "TELEGRAM_BOT_TOKEN": "", "OWNER_CHAT_ID": "", **more}


def test_the_program_restores_even_when_the_settings_are_damaged(c):
    c.book(user="1")
    c.backups.make()
    c.damage()
    (c.folder / "doctor.json").write_text("{broken")
    r = subprocess.run([sys.executable, "-m", "bot", "restore", "latest"], cwd=ROOT, env=_env(c.folder), capture_output=True, text=True, timeout=30)
    assert r.returncode == 0, r.stdout + r.stderr
    assert c.rows() == ["telegram:1"]


def test_a_damaged_database_at_the_start_names_the_way_out(c, monkeypatch):
    c.db.db.close()
    c.path.write_bytes(b"not a database at all" * 500)
    monkeypatch.setenv("DATA_DIR", str(c.folder))
    monkeypatch.setenv("DB_PATH", str(c.path))
    with pytest.raises(SystemExit) as e:
        program.build_engine()
    assert "python -m bot restore latest" in str(e.value)


def test_the_running_program_makes_copies_and_cannot_be_restored_over(tmp_path):
    env = _env(tmp_path, DB_PATH=str(tmp_path / "c.db"))
    restore = [sys.executable, "-m", "bot", "restore", "latest"]
    with Program(tmp_path, BACKUP_DIR="") as bot:
        assert "booked" in bot.book().lower()
        subprocess.run([sys.executable, "-m", "bot", "backup"], cwd=ROOT, env=env, check=True, capture_output=True, timeout=30)
        r = subprocess.run(restore, cwd=ROOT, env=env, capture_output=True, text=True, timeout=30)
        assert r.returncode == 1 and "Stop the bot first" in r.stdout
        bot.p.send_signal(signal.SIGKILL)                   # even a killed program lets go of the lock
        bot.p.wait(10)
        (tmp_path / "c.db").write_bytes(b"")
        r = subprocess.run(restore, cwd=ROOT, env=env, capture_output=True, text=True, timeout=30)
        assert r.returncode == 0 and "1 booking)" in r.stdout, r.stdout + r.stderr


def test_the_program_copies_an_old_database_before_it_upgrades(c, monkeypatch):
    c.book()
    c.db.db.execute("PRAGMA user_version = 0")
    c.db.db.close()
    monkeypatch.setenv("DATA_DIR", str(c.folder))
    monkeypatch.setenv("DB_PATH", str(c.path))
    monkeypatch.setenv("BACKUP_DIR", str(c.folder / "not a folder"))
    (c.folder / "not a folder").write_text("")
    with pytest.raises(SystemExit) as e:
        program.build_engine()
    assert "Nothing was changed" in str(e.value) and sqlite3.connect(c.path).execute("PRAGMA user_version").fetchone()[0] == 0
    monkeypatch.setenv("BACKUP_DIR", "")
    program.build_engine().db.db.close()
    assert [x.kind for x in c.backups.copies()] == ["upgrade"]


def test_the_nightly_copy_is_scheduled(c, monkeypatch):
    e = At(clinic("standard"), c.db, now=NOW)
    monkeypatch.setattr(program.jobs, "every", lambda seconds, work, first: (seconds, work))
    work = dict(program.background(e, dispatcher_for(e), None, Health(e, backups=c.backups), c.backups))
    asyncio.run(work[program.BACKUP_CHECK_SECONDS]())
    assert [x.kind for x in c.backups.copies()] == ["daily"]
