"""Plans (feature flags) and the health check."""
import asyncio
import copy
import json
import time
from datetime import date, datetime, timedelta

import pytest

from bot.admin.store import SettingsStore
from bot.config import ConfigError, resolve, validate
from bot.core import Engine, Incoming
from bot.core.health import Health
from bot.core.plans import FEATURES, PLANS, RETIRED, package_of, plan_features
from bot.storage import Storage
from helpers import general_clinic

BASE = general_clinic()


def clinic(package, **overrides):
    raw = {k: v for k, v in BASE.items() if k != "features"}
    raw["package"] = package
    if overrides:
        raw["features"] = overrides
    c = resolve(raw)
    validate(c)
    return c


class At(Engine):
    def __init__(self, *a, now, **kw):
        super().__init__(*a, **kw)
        self._now = now

    def now(self):
        return self._now


def book(db, start, user="1", created=datetime(2030, 1, 1, 8, 0)):
    return db.book(user_key=f"telegram:{user}", channel="telegram", chat_key=user, lang="en", service_id="checkup",
                   start=start, end=start + timedelta(minutes=30), name="Ann", phone="+1", now=created)


# ---------- plans ----------
def test_plans_add_features_step_by_step():
    basic, standard, premium = (plan_features(p) for p in PLANS)
    assert basic["web_chat"] and basic["export"] and basic["symptom_helper"] and basic["price_estimate"]
    assert not basic["waitlist"] and not basic["recall"] and not basic["campaigns"]
    assert standard["waitlist"] and standard["recall"] and standard["stats"] and not standard["ai_assistant"]
    assert all(premium.values())
    on = [{f for f, x in p.items() if x} for p in (basic, standard, premium)]
    assert on[0] < on[1] < on[2]


def test_single_features_can_be_switched():
    c = clinic("standard", video=False, ai_assistant=True)
    assert c["features"]["video"] is False and c["features"]["ai_assistant"] is True and c["features"]["waitlist"]


@pytest.mark.parametrize("raw, expected", [
    ({"plan": "standard"}, "basic"), ({"plan": "pro"}, "standard"), ({"plan": "ultra"}, "premium"),     # old files
    ({"package": "basic"}, "basic"), ({"package": "standard"}, "standard"), ({"package": "premium"}, "premium"),
    ({"package": "standard", "plan": "standard"}, "standard"),                                          # the new key wins
    ({}, "basic")])
def test_old_and_new_plan_names(raw, expected):
    base = {k: v for k, v in BASE.items() if k not in ("features", "package", "plan")}
    c = resolve({**base, **raw})
    validate(c)
    assert package_of(raw) == c["package"] == expected and "plan" not in c
    assert c["features"] == plan_features(expected)
    assert resolve(c)["package"] == expected                  # reading twice must not translate twice


def test_unknown_old_plan_is_reported():
    base = {k: v for k, v in BASE.items() if k not in ("features", "package")}
    with pytest.raises(ConfigError, match="must be one of"):
        validate(resolve({**base, "plan": "gold"}))


def test_old_files_may_still_switch_removed_features():
    c = clinic("standard", **{f: True for f in RETIRED})
    assert set(c["features"]) == set(FEATURES)


def test_undo_to_an_old_settings_file(tmp_path):
    base = {k: v for k, v in BASE.items() if k not in ("features", "package")}
    path = tmp_path / "doctor.json"
    path.write_text(json.dumps({**base, "plan": "standard"}), encoding="utf-8")
    store = SettingsStore(path=path)
    assert store.resolved()["package"] == "basic"
    store.save({**base, "package": "standard"})
    assert store.resolved()["package"] == "standard"
    assert store.undo()["package"] == "basic"                 # the old "standard" is not the new one


@pytest.mark.parametrize("raw, msg", [({"package": "gold"}, "must be one of basic, standard, premium"), ({"features": {"teleport": True}}, "teleport"),
                                      ({"features": {"waitlist": "yes"}}, "true/false")])
def test_bad_plan_settings_are_rejected(raw, msg):
    c = copy.deepcopy(BASE)
    c.update(raw)
    with pytest.raises(ConfigError, match=msg):
        validate(c)


def test_basic_plan_hides_standard_features_in_the_bot():
    db = Storage(":memory:")
    db.set_lang("telegram:5", "en")
    now = datetime(2030, 1, 7, 9, 0)
    e = At(clinic("basic"), db, owners=[("telegram", "900")], now=now)
    # a full day offers no waiting list on Basic
    for i in range(18):
        t = datetime(2030, 1, 8, 9, 0) + timedelta(minutes=30 * i)
        if not (13 <= t.hour < 14):
            book(db, t, user=str(100 + i))
    e.handle(Incoming("telegram", "5", "5", action="svc:checkup"))
    turn = e.handle(Incoming("telegram", "5", "5", action="day:2030-01-08"))
    assert "wl" not in [b.action for row in turn.replies[0].buttons for b in row]
    assert "not included in your plan" in e.handle(Incoming("telegram", "900", "900", text="/stats")).replies[0].text
    # no feedback request and no recall on Basic
    book(db, datetime(2029, 6, 1, 10, 0), user="7", created=datetime(2029, 5, 1))
    book(db, datetime(2030, 1, 7, 7, 0), user="8")
    assert [o.reply.text for o in e.tick() if "rate" in o.reply.text or "months" in o.reply.text] == []


def test_standard_plan_offers_the_waiting_list():
    db = Storage(":memory:")
    db.set_lang("telegram:5", "en")
    e = At(clinic("standard"), db, now=datetime(2030, 1, 7, 9, 0))
    for i in range(18):
        t = datetime(2030, 1, 8, 9, 0) + timedelta(minutes=30 * i)
        if not (13 <= t.hour < 14):
            book(db, t, user=str(100 + i))
    e.handle(Incoming("telegram", "5", "5", action="svc:checkup"))
    turn = e.handle(Incoming("telegram", "5", "5", action="day:2030-01-08"))
    assert turn.replies[0].buttons[0][0].action == "wl"


# ---------- health ----------
def test_health_ok_then_degraded_by_overdue_reminders():
    db = Storage(":memory:")
    e = At(clinic("standard"), db, now=datetime(2030, 1, 7, 9, 0))
    h = Health(e, instance_id="test", jobs_expected=False)
    r = h.report()
    assert r["status"] == "ok" and r["plan"] == "standard" and "waitlist" in r["features"] and r["instance_id"] == "test"
    book(db, datetime(2030, 1, 8, 8, 0))          # its 24 h reminder was due at 08:00 today, it is now 09:00
    r = h.report()
    assert r["status"] == "degraded" and r["overdue_reminders"] == 1
    e.tick()                                       # the job catches up
    assert h.report()["status"] == "ok"


def test_health_notices_a_stuck_background_job_and_a_broken_database():
    db = Storage(":memory:")
    e = At(clinic("standard"), db, now=datetime(2030, 1, 7, 9, 0))
    h = Health(e)
    h.started = time.monotonic() - 3600            # running for an hour, the job never ran
    assert "not running" in " ".join(h.report()["problems"])
    db.db.close()
    assert h.report()["status"] == "down"


def test_health_http_endpoint_and_heartbeat():
    db = Storage(":memory:")
    h = Health(At(clinic("standard"), db, now=datetime(2030, 1, 7, 9, 0)), instance_id="dr-test", jobs_expected=False)
    received = []

    async def monitor(reader, writer):           # a stand-in for the central panel
        head = b""
        while not head.endswith(b"\r\n\r\n"):
            head += await reader.read(1)
        length = int([l for l in head.decode().split("\r\n") if l.lower().startswith("content-length")][0].split(":")[1])
        received.append((head.decode(), json.loads(await reader.readexactly(length))))
        writer.write(b"HTTP/1.1 204 No Content\r\nContent-Length: 0\r\nConnection: close\r\n\r\n")
        await writer.drain()
        writer.close()

    async def scenario():
        server = await h.serve("127.0.0.1", 0)
        port = server.sockets[0].getsockname()[1]
        reader, writer = await asyncio.open_connection("127.0.0.1", port)
        writer.write(b"GET /health HTTP/1.1\r\nHost: x\r\n\r\n")
        await writer.drain()
        raw = await reader.read()
        writer.close()
        mon = await asyncio.start_server(monitor, "127.0.0.1", 0)
        ok = await h.heartbeat(f"http://127.0.0.1:{mon.sockets[0].getsockname()[1]}/beat", token="s3cret")
        server.close(); mon.close()
        return raw, ok

    raw, ok = asyncio.run(scenario())
    assert raw.startswith(b"HTTP/1.1 200 OK") and json.loads(raw.split(b"\r\n\r\n", 1)[1])["instance_id"] == "dr-test"
    assert ok and "authorization: bearer s3cret" in received[0][0].lower() and received[0][1]["status"] == "ok"
