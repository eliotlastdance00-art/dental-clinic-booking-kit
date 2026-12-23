"""Website chat: the adapter (tokens, limits, JSON, outbox) and its HTTP routes over a real test server."""
import asyncio
import copy
import json
from datetime import datetime, timedelta

import pytest
from aiohttp.test_utils import TestClient, TestServer

from bot.admin.auth import Auth
from bot.admin.store import SettingsStore
from bot.channels.webchat import ChatError, RateLimit, WebChatChannel, hash_token, reply_json, safe_html
from bot.config import load_clinic, resolve, validate
from bot.core import Engine
from bot.core.messages import Button, Outbound, Reply
from bot.storage import Storage
from bot.web import chat as chat_mod
from bot.web.server import AdminApp
from helpers import dispatcher_for

IP = "10.0.0.1"


class Clock(Engine):
    def now(self):
        return datetime(2030, 1, 7, 9, 0)   # Monday 09:00


def clinic(package="standard", **features):
    raw = copy.deepcopy(load_clinic())
    raw["features"] = features
    raw["package"] = package
    c = resolve(raw)
    validate(c)
    return c


class Sent:
    """Stands in for the Telegram channel: records what the doctor would get."""
    name = "telegram"

    def __init__(self):
        self.out = []

    async def send(self, out):
        self.out.append(out)


def setup(package="standard", chat_on=True, **limits):
    db = Storage(":memory:")
    engine = Clock(clinic(package, web_chat=chat_on), db, owners=[("telegram", "900")])
    dispatcher = dispatcher_for(engine)
    tg = Sent()
    dispatcher.add(tg)
    return engine, WebChatChannel(engine, dispatcher, **limits), tg


def send(chat, body, token=None, ip=IP):
    return asyncio.run(chat.handle(token, body, ip))


def actions(res, i=0):
    return [b.get("action") for row in res.replies[i]["buttons"] for b in row]


# ---------- adapter ----------
def test_only_bold_and_italic_survive():
    assert safe_html("<b>Dr</b> <i>x</i> <script>alert(1)</script> <a href=x>y</a>") == \
        "<b>Dr</b> <i>x</i> &lt;script>alert(1)&lt;/script> &lt;a href=x>y&lt;/a>"


def test_reply_json_keeps_buttons_and_drops_files():
    r = reply_json(Reply("Hi", [[Button("Book", "book"), Button("Map", url="https://example.com")]], ask_phone=True,
                         file=("all.csv", b"secret")))
    assert r == {"html": "Hi", "buttons": [[{"label": "Book", "action": "book"}, {"label": "Map", "url": "https://example.com"}]],
                 "ask_phone": True}


def test_full_booking_from_the_website_reaches_the_doctor():
    engine, chat, tg = setup()
    first = send(chat, {"text": "/start", "lang": "en"})
    token = first.token
    assert len(token) == 32 and engine.db.has_web_token(hash_token(token))
    assert not engine.db.has_web_token(token)
    send(chat, {"action": "lang:en"}, token)
    res = send(chat, {"action": "svc:consult"}, token)
    assert actions(res)[:2] == ["early:2030-01-07T10:00", "other"]
    send(chat, {"action": "early:2030-01-07T10:00"}, token)
    res = send(chat, {"text": "Ann Smith"}, token)
    assert res.replies[0]["ask_phone"]
    res = send(chat, {"text": "+993 61 234567"}, token)
    assert res.close_keyboard and "10:00" in res.replies[0]["html"]
    res = send(chat, {"action": "confirm"}, token)
    assert "booked" in res.replies[0]["html"]
    vid = hash_token(token)
    row = engine.db.upcoming_for_user(f"webchat:{vid}", engine.now())[0]
    assert (row["channel"], row["chat_key"], row["name"]) == ("webchat", vid, "Ann Smith")
    assert [(o.channel, o.chat) for o in tg.out] == [("telegram", "900")] and "Ann Smith" in tg.out[0].reply.text


def test_what_patients_type_is_escaped():
    engine, chat, _ = setup()
    token = send(chat, {"action": "svc:consult", "lang": "en"}).token
    send(chat, {"action": "early:2030-01-07T10:00"}, token)
    send(chat, {"text": "<img src=x onerror=alert(1)>"}, token)
    res = send(chat, {"text": "+99361234567"}, token)
    assert "<img" not in res.replies[0]["html"] and "&lt;img" in res.replies[0]["html"]


def test_doctor_commands_and_claim_are_not_available_on_the_website():
    engine, chat, _ = setup()
    engine.owners = []
    claimed = []
    engine.claim = type("C", (), {"check": lambda self, code: True})()
    engine.on_owner = lambda ch, c: claimed.append((ch, c))
    token = send(chat, {"text": "/claim ABCD1234"}).token
    for cmd in ["/claim ABCD1234", "/today", "/export", "/admin", "/stats 30"]:
        res = send(chat, {"text": cmd}, token)
        assert all(not r.get("file") for r in res.replies) and "only for the doctor" not in res.replies[0]["html"]
    assert claimed == [] and engine.owners == []


def test_tokens_must_be_issued_by_the_server():
    _, chat, _ = setup()
    for bad in ["", "short", "x" * 32, "../" + "a" * 29]:
        with pytest.raises(ChatError) as e:
            send(chat, {"text": "hi"}, bad)
        assert e.value.status == 401


@pytest.mark.parametrize("body, status", [({"text": "x" * 501}, 413), ({"action": ""}, 400), ({"action": "a" * 65}, 400),
                                          ({"text": 5}, 400), ([1, 2], 400), ({}, 400)])
def test_bad_messages_are_refused(body, status):
    _, chat, _ = setup()
    token = send(chat, {"text": "hi"}).token
    with pytest.raises(ChatError) as e:
        send(chat, body, token)
    assert e.value.status == status


def test_rate_limits():
    _, chat, _ = setup(per_visitor=3, per_ip=100, new_per_ip=2)
    token = send(chat, {"text": "hi"}).token
    send(chat, {"text": "hi"}, token)
    send(chat, {"text": "hi"}, token)
    with pytest.raises(ChatError) as e:
        send(chat, {"text": "hi"}, token)
    assert e.value.status == 429
    send(chat, {"text": "hi"})                    # second new visitor from this IP
    with pytest.raises(ChatError):
        send(chat, {"text": "hi"})                # third is too many
    send(chat, {"text": "hi"}, ip="10.0.0.2")     # another IP is fine


def test_rate_limit_window_moves():
    t = [0.0]
    rl = RateLimit(2, 60, clock=lambda: t[0])
    assert rl.allow("a") and rl.allow("a") and not rl.allow("a")
    t[0] = 61
    assert rl.allow("a")


def test_chat_is_off_without_the_feature():
    _, chat, _ = setup(chat_on=False)
    with pytest.raises(ChatError) as e:
        send(chat, {"text": "hi"})
    assert e.value.status == 404


def test_later_messages_wait_in_the_outbox():
    engine, chat, _ = setup()
    token = send(chat, {"text": "hi"}).token
    vid = hash_token(token)
    asyncio.run(chat.dispatcher.send_all([Outbound("webchat", vid, Reply("Reminder <b>tomorrow</b>", [[Button("I'll come", "att:1")]]))]))
    items = chat.pending(vid, 0)
    assert len(items) == 1 and items[0][1]["html"] == "Reminder <b>tomorrow</b>"
    assert chat.pending(vid, items[0][0]) == []
    assert chat.pending("someone-else", 0) == []
    engine.db.outbox_add("webchat", vid, {"html": "old"}, engine.now() - timedelta(days=8))
    asyncio.run(chat.send(Outbound("webchat", vid, Reply("new"))))
    assert [p["html"] for _, p in chat.pending(vid, 0)] == ["Reminder <b>tomorrow</b>", "new"]   # older than 7 days pruned


def test_reminders_for_website_bookings_go_to_the_outbox():
    engine, chat, _ = setup()
    vid = hash_token(send(chat, {"text": "hi", "lang": "en"}).token)
    start = datetime(2030, 1, 9, 10, 0)
    engine.db.book(user_key=f"webchat:{vid}", channel="webchat", chat_key=vid, lang="en", service_id="consult",
                   start=start, end=start + timedelta(minutes=30), name="Ann", phone="+1", now=engine.now())

    class DayBefore(Clock):
        def now(self):
            return start - timedelta(hours=23)

    outs = DayBefore(engine.c, engine.db, owners=engine.owners).tick()
    web = [o for o in outs if o.channel == "webchat"]
    assert web and web[0].chat == vid
    asyncio.run(chat.dispatcher.send_all(web))
    msg = chat.pending(vid, 0)[0][1]
    assert any(b["action"].startswith("att:") for row in msg["buttons"] for b in row)   # "Will you come?" buttons


# ---------- HTTP ----------
@pytest.fixture
def server(tmp_path):
    site = tmp_path / "site"
    site.mkdir()
    (site / "index.html").write_text("<h1>public</h1>", encoding="utf-8")
    engine, chat, tg = setup()
    app = AdminApp(SettingsStore(path=tmp_path / "doctor.json", on_saved=lambda c: None), Auth(), site_dir=site,
                   uploads_dir=tmp_path / "uploads", chat=chat).app()
    return dict(app=app, engine=engine, chat=chat, tg=tg)


def run(app, scenario):
    async def go():
        async with TestClient(TestServer(app)) as client:
            return await scenario(client)
    return asyncio.run(go())


def test_http_send_issues_a_token_and_answers(server):
    async def s(client):
        r = await client.post("/chat/api/send", json={"text": "/start", "lang": "ru"})
        assert r.status == 200 and r.headers["Cache-Control"] == "no-store"
        data = await r.json()
        assert len(data["token"]) == 32 and data["replies"][0]["buttons"] and "last_id" not in data
        r = await client.post("/chat/api/send", json={"action": "lang:en"}, headers={"X-Chat-Token": data["token"]})
        assert (await r.json())["token"] == data["token"]
    run(server["app"], s)


def test_http_refuses_forms_big_bodies_and_bad_tokens(server):
    async def s(client):
        r = await client.post("/chat/api/send", data={"text": "hi"})            # an HTML form from another site
        assert r.status == 415
        r = await client.post("/chat/api/send", data="{" + " " * 5000 + "}", headers={"Content-Type": "application/json"})
        assert r.status == 413
        r = await client.post("/chat/api/send", data="{nope", headers={"Content-Type": "application/json"})
        assert r.status == 400 and (await r.json())["error"] == "bad_json"
        r = await client.post("/chat/api/send", json={"text": "hi"}, headers={"X-Chat-Token": "A" * 32})
        assert r.status == 401
        r = await client.get("/chat/api/inbox")
        assert r.status == 401
    run(server["app"], s)


def test_http_inbox_and_stream(server, monkeypatch):
    monkeypatch.setattr(chat_mod, "STREAM_LIFETIME", 0.5)
    monkeypatch.setattr(chat_mod, "HEARTBEAT", 0.1)
    chat = server["chat"]

    async def s(client):
        token = (await (await client.post("/chat/api/send", json={"text": "hi"})).json())["token"]
        h = {"X-Chat-Token": token}
        vid = hash_token(token)
        await chat.send(Outbound("webchat", vid, Reply("first")))
        first_id = chat.pending(vid, 0)[0][0]
        inbox = await (await client.get("/chat/api/inbox?after=0", headers=h)).json()
        assert [(m["id"], m["html"]) for m in inbox["messages"]] == [(first_id, "first")]

        r = await client.get("/chat/api/stream", headers={**h, "Last-Event-ID": str(first_id)})
        assert r.headers["Content-Type"].startswith("text/event-stream") and r.headers["X-Accel-Buffering"] == "no"
        await asyncio.sleep(0.05)
        await chat.send(Outbound("webchat", vid, Reply("second")))      # arrives while the stream is open
        body = (await r.read()).decode()
        assert "first" not in body and '"html": "second"' in body and f"id: {first_id + 1}" in body
        assert ": ping" in body and body.startswith("retry: 3000")
    run(server["app"], s)


def test_http_streams_per_visitor_are_limited(server, monkeypatch):
    monkeypatch.setattr(chat_mod, "STREAM_LIFETIME", 0.3)
    monkeypatch.setattr(chat_mod, "HEARTBEAT", 0.1)

    async def s(client):
        token = (await (await client.post("/chat/api/send", json={"text": "hi"})).json())["token"]
        h = {"X-Chat-Token": token}
        a = await client.get("/chat/api/stream", headers=h)
        b = await client.get("/chat/api/stream", headers=h)
        c = await client.get("/chat/api/stream", headers=h)
        assert (a.status, b.status, c.status) == (200, 200, 429)
        await a.read(), await b.read()
        assert server["chat"].streams == {} and server["chat"].waiters == {}
    run(server["app"], s)


def test_http_chat_routes_are_off_without_the_feature(tmp_path):
    site = tmp_path / "site"
    site.mkdir()
    engine, chat, _ = setup(chat_on=False)
    app = AdminApp(SettingsStore(path=tmp_path / "d.json", on_saved=lambda c: None), Auth(), site_dir=site,
                   uploads_dir=tmp_path / "u", chat=chat).app()

    async def s(client):
        assert (await client.post("/chat/api/send", json={"text": "hi"})).status == 404
        assert (await client.get("/chat/api/stream")).status == 404
    run(app, s)


def test_no_chat_routes_without_the_bot(tmp_path):
    site = tmp_path / "site"
    site.mkdir()
    app = AdminApp(SettingsStore(path=tmp_path / "d.json", on_saved=lambda c: None), Auth(), site_dir=site,
                   uploads_dir=tmp_path / "u").app()

    async def s(client):
        assert (await client.post("/chat/api/send", json={"text": "hi"})).status in (404, 405)
    run(app, s)


async def _post(client, body, token=None):
    r = await client.post("/chat/api/send", json=body, headers={"X-Chat-Token": token} if token else {})
    assert r.status == 200, await r.text()
    return await r.json()


async def _book_ann(client):
    """Ann books today 10:00 through the API, as the widget would. Returns her token and appointment id."""
    token = (await _post(client, {"action": "svc:consult", "lang": "en"}))["token"]
    for body in [{"action": "early:2030-01-07T10:00"}, {"text": "Ann Smith"}, {"text": "+99361234567"}]:
        await _post(client, body, token)
    done = await _post(client, {"action": "confirm"}, token)
    assert "booked" in done["replies"][0]["html"]
    return token


def test_http_booking_and_cancellation(server):
    engine, tg = server["engine"], server["tg"]

    async def s(client):
        ann = await _book_ann(client)
        mine = await _post(client, {"action": "my"}, ann)
        cxl = [b["action"] for row in mine["replies"][0]["buttons"] for b in row if b.get("action", "").startswith("cxl:")]
        assert len(cxl) == 1
        done = await _post(client, {"action": cxl[0]}, ann)
        assert "cancelled" in done["replies"][0]["html"].lower()
        assert engine.db.upcoming_for_user(f"webchat:{hash_token(ann)}", engine.now()) == []
        assert [o.reply.text for o in tg.out][-1].count("Ann Smith") == 1        # the doctor heard about the cancellation
        assert len(tg.out) == 2                                                    # new booking + cancellation
    run(server["app"], s)


def test_http_one_patient_cannot_see_or_cancel_anothers(server, monkeypatch):
    monkeypatch.setattr(chat_mod, "STREAM_LIFETIME", 0.4)
    monkeypatch.setattr(chat_mod, "HEARTBEAT", 0.1)
    engine, chat = server["engine"], server["chat"]

    async def s(client):
        ann = await _book_ann(client)
        appt_id = engine.db.upcoming_for_user(f"webchat:{hash_token(ann)}", engine.now())[0]["id"]
        await chat.send(Outbound("webchat", hash_token(ann), Reply("Private note for Ann")))
        bob = (await _post(client, {"text": "/start", "lang": "en"}))["token"]
        hb = {"X-Chat-Token": bob}

        # Bob's inbox and stream are empty, even when he asks from the very first message
        assert (await (await client.get("/chat/api/inbox?after=0", headers=hb)).json())["messages"] == []
        stream = (await (await client.get("/chat/api/stream", headers={**hb, "Last-Event-ID": "0"})).read()).decode()
        assert "Ann" not in stream and "data:" not in stream
        # Bob's "my appointments" is empty and a forged cancel button does nothing
        assert "Ann" not in (await _post(client, {"action": "my"}, bob))["replies"][0]["html"]
        await _post(client, {"action": f"cxl:{appt_id}"}, bob)
        await _post(client, {"action": f"att:{appt_id}"}, bob)
        row = engine.db.get(appt_id)
        assert row["status"] == "booked" and not row["confirmed"]
        # Ann still sees her own message
        ha = {"X-Chat-Token": ann}
        assert [m["html"] for m in (await (await client.get("/chat/api/inbox", headers=ha)).json())["messages"]] == ["Private note for Ann"]
    run(server["app"], s)


def test_http_reminder_reaches_the_website_patient_by_stream_and_by_polling(server, monkeypatch):
    monkeypatch.setattr(chat_mod, "STREAM_LIFETIME", 0.6)
    monkeypatch.setattr(chat_mod, "HEARTBEAT", 0.1)
    engine, chat = server["engine"], server["chat"]
    start = datetime(2030, 1, 9, 10, 0)

    class DayBefore(Clock):
        def now(self):
            return start - timedelta(hours=23)

    async def s(client):
        ann = (await _post(client, {"text": "/start", "lang": "en"}))["token"]
        engine.db.book(user_key=f"webchat:{hash_token(ann)}", channel="webchat", chat_key=hash_token(ann), lang="en", service_id="consult",
                       start=start, end=start + timedelta(minutes=30), name="Ann", phone="+1", now=engine.now())
        h = {"X-Chat-Token": ann}
        r = await client.get("/chat/api/stream", headers={**h, "Last-Event-ID": "0"})
        await asyncio.sleep(0.05)
        # the background job, exactly as the bot runs it every minute: tick -> dispatcher -> channels
        sent = await chat.dispatcher.send_all(DayBefore(engine.c, engine.db, owners=engine.owners).tick())
        assert sent >= 1
        body = (await r.read()).decode()
        event = json.loads(next(line[6:] for line in body.splitlines() if line.startswith("data: ")))
        assert "Will you come" in event["html"] and any(b["action"].startswith("att:") for row in event["buttons"] for b in row)
        polled = (await (await client.get("/chat/api/inbox?after=0", headers=h)).json())["messages"]
        assert len(polled) == 1 and polled[0]["html"] == event["html"]
        # the patient answers "I'll come" with the button from the reminder
        att = next(b["action"] for row in polled[0]["buttons"] for b in row if b["action"].startswith("att:"))
        await _post(client, {"action": att}, ann)
        assert engine.db.get(int(att.split(":")[1]))["confirmed"]
    run(server["app"], s)


# ---------- review fixes ----------
def test_raw_token_is_stored_nowhere(server):
    """The token is a password for the patient's chat: only its hash may reach the database."""
    engine, chat = server["engine"], server["chat"]

    class DayBefore(Clock):
        def now(self):
            return datetime(2030, 1, 9, 10, 0) - timedelta(hours=23)

    async def s(client):
        ann = await _book_ann(client)                                         # appointment, contacts, doctor alert
        await _post(client, {"action": "lang:en"}, ann)                       # contacts row
        await _post(client, {"action": "my"}, ann)
        bob = (await _post(client, {"action": "svc:consult", "lang": "ru"}))["token"]
        await _post(client, {"action": "early:2030-01-07T11:00"}, bob)        # Bob stays in the middle: a session row
        vid = hash_token(ann)
        start = datetime(2030, 1, 9, 10, 0)
        engine.db.book(user_key=f"webchat:{vid}", channel="webchat", chat_key=vid, lang="en", service_id="consult",
                       start=start, end=start + timedelta(minutes=30), name="Ann", phone="+1", now=engine.now())
        await chat.dispatcher.send_all(DayBefore(engine.c, engine.db, owners=engine.owners).tick())   # outbox row
        assert chat.pending(vid, 0)
        return ann, bob

    ann, bob = run(server["app"], s)
    dump = "\n".join(engine.db.db.iterdump())
    tables = [r[0] for r in engine.db.db.execute("SELECT name FROM sqlite_master WHERE type = 'table'")]
    assert {"appointments", "contacts", "sessions", "outbox", "web_tokens"} <= set(tables)
    for token in (ann, bob):
        assert token not in dump
        assert hash_token(token) in dump
    for table, col in [("appointments", "user_key"), ("appointments", "chat_key"), ("outbox", "chat_key"),
                       ("sessions", "user_key"), ("contacts", "user_key")]:
        values = [r[0] for r in engine.db.db.execute(f"SELECT {col} FROM {table} WHERE {col} LIKE '%' || ? || '%' "
                                                     f"OR {col} LIKE '%' || ? || '%'", (hash_token(ann), hash_token(bob)))]
        assert values, (table, col)


def test_http_reminder_is_not_skipped_when_the_patient_writes_first(server):
    """A reminder waits in the outbox; the patient sends a message before the widget reads it; it still arrives."""
    engine, chat = server["engine"], server["chat"]
    start = datetime(2030, 1, 9, 10, 0)

    class DayBefore(Clock):
        def now(self):
            return start - timedelta(hours=23)

    async def s(client):
        ann = (await _post(client, {"text": "/start", "lang": "en"}))["token"]
        vid = hash_token(ann)
        engine.db.book(user_key=f"webchat:{vid}", channel="webchat", chat_key=vid, lang="en", service_id="consult",
                       start=start, end=start + timedelta(minutes=30), name="Ann", phone="+1", now=engine.now())
        assert await chat.dispatcher.send_all(DayBefore(engine.c, engine.db, owners=engine.owners).tick()) >= 1
        answer = await _post(client, {"action": "my"}, ann)                  # the patient writes before reading
        assert set(answer) == {"token", "replies", "close_keyboard"}          # nothing that moves the widget's position
        h = {"X-Chat-Token": ann}
        polled = (await (await client.get("/chat/api/inbox?after=0", headers=h)).json())["messages"]
        assert len(polled) == 1 and "Will you come" in polled[0]["html"]
        r = await client.get("/chat/api/stream", headers={**h, "Last-Event-ID": "0"})
        body = (await r.read()).decode()
        assert "Will you come" in body and f"id: {polled[0]['id']}" in body
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(chat_mod, "STREAM_LIFETIME", 0.3)
        mp.setattr(chat_mod, "HEARTBEAT", 0.1)
        run(server["app"], s)


def test_rate_limit_forgets_idle_keys():
    t = [0.0]
    rl = RateLimit(5, 60, clock=lambda: t[0])
    for i in range(5000):                       # 5000 visitors or IPs, each seen once
        rl.allow(f"ip{i}")
    assert len(rl.hits) == 5000
    t[0] = 30
    rl.allow("late")
    assert len(rl.hits) == 5001                 # still inside the window: kept
    t[0] = 61
    rl.allow("new")
    assert set(rl.hits) == {"late", "new"}      # older than the window: forgotten
    t[0] = 200
    rl.allow("x")
    assert set(rl.hits) == {"x"}


@pytest.mark.parametrize("value", ["²", "٣", "-1", "1e3", "abc", " 5", "99999999999999999999999", str(2 ** 63)])
def test_http_bad_position_is_refused_not_a_crash(server, value):
    async def s(client):
        token = (await _post(client, {"text": "hi"}))["token"]
        h = {"X-Chat-Token": token}
        for path in ["/chat/api/inbox", "/chat/api/stream"]:
            r = await client.get(path, params={"after": value}, headers=h)
            assert r.status == 400 and (await r.json())["error"] == "bad_after", (path, value)
            if value.isascii() and value == value.strip():   # HTTP itself trims spaces around header values
                r = await client.get(path, headers={**h, "Last-Event-ID": value})
                assert r.status == 400, (path, value)
    run(server["app"], s)


def test_http_largest_position_is_fine(server):
    async def s(client):
        token = (await _post(client, {"text": "hi"}))["token"]
        r = await client.get("/chat/api/inbox", params={"after": str(2 ** 63 - 1)}, headers={"X-Chat-Token": token})
        assert r.status == 200 and (await r.json())["messages"] == []
    run(server["app"], s)
