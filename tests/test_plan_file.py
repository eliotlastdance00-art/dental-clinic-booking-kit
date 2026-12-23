"""The plan, its last day and its payments (#70): data/plan.json, the provider's command and the running bot."""
import asyncio
import json
import stat
from datetime import date, datetime

import pytest
from aiohttp import CookieJar
from aiohttp.test_utils import TestClient, TestServer

from bot.admin.auth import Auth
from bot.admin.store import SettingsStore
from bot.config import load_clinic, public_clinic
from bot.core import Engine
from bot.core.health import Health
from bot.plan_cli import main as cli
from bot.plan_file import PlanError, PlanFile, PlanWatch, add_months
from bot.storage import Storage
from bot.web.server import AdminApp

NOW = datetime(2026, 12, 23, 10, 0)
CLINIC = load_clinic()


@pytest.fixture
def file(tmp_path):
    return PlanFile(tmp_path / "plan.json")


def run(file, *argv, now=NOW):
    return cli(list(argv), file=file, clinic=CLINIC, now=now)


@pytest.mark.parametrize("day, months, expected", [("2026-12-23", 1, "2027-01-23"), ("2027-01-31", 1, "2027-02-28"),
                                                   ("2028-01-31", 1, "2028-02-29"), ("2026-11-30", 1, "2026-12-30"), ("2026-12-01", 12, "2027-12-01")])
def test_months(day, months, expected):
    assert add_months(date.fromisoformat(day), months).isoformat() == expected


def test_set_extend_upgrade_and_history(file, capsys):
    assert run(file, "set", "standard", "--months", "1", "--amount", "450.50", "--note", "cash") == 0
    assert "Standard until 2027-01-23 (31 day(s) left)" in capsys.readouterr().out
    assert run(file, "extend", "--months", "2", "--amount", "900", "--currency", "usd") == 0
    assert run(file, "set", "premium") == 0                                     # an upgrade keeps the last day
    plan = file.load()
    assert (plan["package"], plan["until"]) == ("premium", "2027-03-23")
    assert plan["history"][0] == {"at": "2026-12-23T10:00", "action": "set", "package": "standard", "until": "2027-01-23",
                                  "amount": "450.50", "currency": CLINIC["currency"]["base"], "note": "cash"}
    assert [h.get("amount") for h in plan["history"]] == ["450.50", "900", None] and plan["history"][1]["currency"] == "USD"
    capsys.readouterr()
    assert run(file, "history") == 0
    assert len(capsys.readouterr().out.splitlines()) == 3


def test_extend_after_the_end_counts_from_today(file):
    file.set("basic", now=NOW, months=1)
    assert file.extend(1, now=datetime(2027, 3, 10, 9, 0))["until"] == "2027-04-10"


@pytest.mark.parametrize("argv", [("set", "standard"), ("extend", "--months", "1"), ("set", "basic", "--months", "0"),
                                  ("set", "basic", "--until", "2026-12-01"), ("set", "basic", "--months", "1", "--amount", "NaN"),
                                  ("set", "basic", "--months", "1", "--amount", "-5"), ("set", "basic", "--months", "1", "--amount", "1.005"),
                                  ("set", "basic", "--months", "1", "--note", "x" * 201)])
def test_wrong_commands_write_nothing(file, argv, capsys):
    assert run(file, *argv) == 1
    assert "Error:" in capsys.readouterr().out and not file.path.exists()


def test_a_plan_without_an_end(file, capsys):
    assert run(file, "set", "basic", "--no-end") == 0 and "no end date" in capsys.readouterr().out
    assert run(file, "extend", "--months", "1") == 1


def test_only_the_servers_user_can_read_it(file):
    file.set("basic", now=NOW, months=1)
    assert [stat.S_IMODE(p.stat().st_mode) for p in (file.path, file.copy)] == [0o600, 0o600]


def test_without_a_file_the_settings_decide(tmp_path, file):
    store = SettingsStore(path=tmp_path / "doctor.json")
    assert file.load() is None and store.resolved()["package"] == "premium" and "package_until" not in store.resolved()


def test_undo_and_saving_do_not_touch_the_plan(tmp_path, file):
    store = SettingsStore(path=tmp_path / "doctor.json")
    raw = store.load_raw()
    file.set("basic", now=NOW, months=1)
    store.save({**raw, "phone": "+99360000001"})
    saved = json.loads(store.path.read_text(encoding="utf-8"))
    assert saved["package"] == "premium" and "package_until" not in saved        # the plan is never copied into the settings
    assert store.resolved()["package"] == "basic" and not store.resolved()["features"]["waitlist"]
    assert store.undo()["package"] == "basic" and file.load()["until"] == "2027-01-23"


def test_feature_switches_move_into_the_first_plan_file(file):
    clinic = {**CLINIC, "features": {**CLINIC["features"], "video": False}}
    assert cli(["set", "standard", "--months", "1"], file=file, clinic=clinic, now=NOW) == 0
    assert file.load()["features"] == {"video": False}


@pytest.mark.parametrize("broken", ["", "{", "[]", '{"package": "gold"}', '{"package": "basic", "until": "soon"}'])
def test_a_broken_file_uses_the_last_good_plan(file, broken):
    file.set("standard", now=NOW, months=1)
    file.path.write_text(broken, encoding="utf-8")
    assert file.load()["package"] == "standard"
    with pytest.raises(PlanError, match="broken"):                             # never write over a payment history we cannot read
        file.extend(1, now=NOW)
    file.copy.unlink()
    assert file.load() is None


def test_a_running_bot_notices_the_change(tmp_path, file, monkeypatch):
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    monkeypatch.delenv("CLINIC_CONFIG", raising=False)
    engine = Engine(load_clinic(), Storage(":memory:"), [])
    watch = PlanWatch(PlanFile(), lambda: engine.reload(load_clinic()), today=NOW.date)
    assert engine.has("waitlist") and not watch.check()
    file.set("basic", now=NOW, months=1)
    assert watch.check() and not engine.has("waitlist") and not watch.check()
    report = Health(engine, jobs_expected=False).report()
    assert (report["plan"], report["plan_until"]) == ("basic", "2027-01-23")
    assert "package_until" not in public_clinic(engine.c)                       # not for the public website


def test_a_failed_change_is_tried_again(file):
    calls = []

    def apply():
        calls.append(1)
        if len(calls) == 1:
            raise RuntimeError("settings are being written")
    watch = PlanWatch(file, apply, today=NOW.date)
    file.set("basic", now=NOW, months=1)
    assert [watch.check(), watch.check(), watch.check()] == [False, True, False]


def test_admin_panel_shows_the_plan_and_its_last_day(tmp_path, file):
    file.set("standard", now=NOW, until=date(2099, 1, 31))
    store, auth = SettingsStore(path=tmp_path / "doctor.json"), Auth()

    async def go():
        app = AdminApp(store, auth, site_dir=tmp_path, uploads_dir=tmp_path / "u").app()
        async with TestClient(TestServer(app), cookie_jar=CookieJar(unsafe=True)) as c:
            await c.get(f"/admin/login?t={auth.new_link_token()}", allow_redirects=False)
            return await (await c.get("/admin/")).text()
    html = asyncio.run(go())
    assert "<b>Standard</b>" in html and "<b>31.01.2099</b>" in html
