"""The doctor logs in with a password, so the panel does not depend on Telegram (#83)."""
import asyncio
import json
import os
import re
import stat
import unicodedata
from datetime import datetime, timedelta

import pytest
from aiohttp import CookieJar
from aiohttp.test_utils import TestClient, TestServer

from bot.admin.auth import Auth
from bot.admin.password import PASSWORD_MIN, LoginLink, Password, PasswordError, TryLimit
from bot.admin.store import SettingsStore
from bot.web.server import AdminApp

GOOD = "dört gök alma howluda"
OTHER = "winter bicycle lamp river"


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.delenv("WEB_TRUST_PROXY", raising=False)
    site = tmp_path / "site"
    site.mkdir()
    (site / "index.html").write_text("<h1>public</h1>", encoding="utf-8")
    store = SettingsStore(path=tmp_path / "doctor.json")
    raw = store.load_raw()
    raw["owner_language"] = "en"
    store.save(raw)
    auth = Auth()
    admin = AdminApp(store, auth, site_dir=site, uploads_dir=tmp_path / "u")
    return dict(app=admin.app(), admin=admin, auth=auth, tmp=tmp_path, password=Password(tmp_path / "admin_password.json"),
                link=LoginLink(tmp_path / "password_link.json"))


def run(env, scenario):
    async def go():
        async with TestClient(TestServer(env["app"]), cookie_jar=CookieJar(unsafe=True)) as client:
            return await scenario(client)
    return asyncio.run(go())


def post(client, path, **data):
    return client.post(path, data=data, allow_redirects=False)


async def csrf(client, path="/admin/password"):
    return re.search(r'name="csrf" value="([^"]+)"', await (await client.get(path)).text()).group(1)


# ---------- the password file ----------
def test_a_password_is_kept_as_a_salted_hash_in_a_private_file(tmp_path):
    p = Password(tmp_path / "p.json")
    assert not p.exists() and not p.check(GOOD)
    p.set(GOOD)
    assert p.exists() and p.check(GOOD) and not p.check(GOOD + "x") and not p.check("")
    first = (tmp_path / "p.json").read_text()
    assert "alma" not in first and stat.S_IMODE(os.stat(tmp_path / "p.json").st_mode) == 0o600
    p.set(GOOD)
    assert (tmp_path / "p.json").read_text() != first                    # a new salt every time


def test_letters_typed_differently_are_the_same_password(tmp_path):
    p = Password(tmp_path / "p.json")
    p.set("ýadyňda saklanýan söz")
    assert p.check(unicodedata.normalize("NFD", "ýadyňda saklanýan söz"))            # the same letters, composed by another keyboard


@pytest.mark.parametrize("value, why", [("a" * (PASSWORD_MIN - 1), "pw_short"), ("a1" * 200, "pw_long"), ("123456789012345678", "pw_weak"),
                                        ("aaaaaaaaaaaaaaaaaaa", "pw_weak"), ("abcabcabcabcabcabc", "pw_weak")])
def test_easy_passwords_are_refused(tmp_path, value, why):
    p = Password(tmp_path / "p.json")
    with pytest.raises(PasswordError) as e:
        p.set(value)
    assert str(e.value) == why and not p.exists()


def test_a_damaged_file_lets_nobody_in(tmp_path):
    (tmp_path / "p.json").write_text("{broken")
    p = Password(tmp_path / "p.json")
    assert p.exists() and not p.check(GOOD)


# ---------- the provider's link ----------
def test_the_link_works_once_until_it_expires(tmp_path):
    now = [datetime(2030, 1, 1, 9)]
    link = LoginLink(tmp_path / "l.json", clock=lambda: now[0])
    old, token = link.create(), link.create()
    assert not link.valid(old) and link.valid(token) and not link.valid("") and not link.valid("ä")      # only the newest one
    assert token not in (tmp_path / "l.json").read_text()
    assert link.use(token) and not link.use(token) and not link.valid(token)
    token = link.create()
    now[0] += timedelta(hours=25)
    assert not link.valid(token) and not link.use(token)


def test_wrong_tries_block_one_address_for_a_while():
    now = [0.0]
    limit = TryLimit(clock=lambda: now[0])
    for _ in range(5):
        assert not limit.blocked("1.2.3.4")
        limit.wrong("1.2.3.4")
    assert limit.blocked("1.2.3.4") and not limit.blocked("1.2.3.5")
    now[0] += 15 * 60 + 1
    assert not limit.blocked("1.2.3.4")
    for i in range(5):
        limit.wrong(f"2001:db8:1:2::{i}")
    assert limit.blocked("2001:db8:1:2:ffff::1") and not limit.blocked("2001:db8:1:3::1")    # one IPv6 home is one address


# ---------- over HTTP ----------
def test_first_password_through_the_provider_link_without_telegram(env):
    async def s(client):
        token = env["link"].create()
        url = f"/admin/new-password?t={token}"
        r = await client.get(url)
        assert r.status == 200 and "Set-Cookie" not in r.headers and r.headers["Cache-Control"] == "no-store"
        assert (await client.get(url)).status == 200                     # a messenger that previews the link does not use it up
        r = await post(client, "/admin/new-password", t=token, new=GOOD, repeat="something else entirely")
        assert r.status == 400 and GOOD not in await r.text()
        r = await post(client, "/admin/new-password", t=token, new=GOOD, repeat=GOOD)
        assert r.status == 303 and r.headers["Location"] == "/admin/"
        assert "HttpOnly" in r.headers["Set-Cookie"] and "SameSite=Strict" in r.headers["Set-Cookie"]
        assert (await client.get("/admin/")).status == 200
        assert (await client.get(url)).status == 403
        assert (await post(client, "/admin/new-password", t=token, new=OTHER, repeat=OTHER)).status == 403
        client.session.cookie_jar.clear()
        assert (await client.get("/admin/")).status == 403
        assert (await post(client, "/admin/login", password=GOOD)).status == 303
        assert (await client.get("/admin/")).status == 200
    run(env, s)


def test_guessing_is_blocked_even_when_all_tries_come_at_once(env):
    env["password"].set(GOOD)

    async def s(client):
        answers = await asyncio.gather(*(post(client, "/admin/login", password=f"guess number {i} of many") for i in range(12)))
        codes = [r.status for r in answers]
        assert codes.count(403) <= 5 and set(codes) == {403, 429}
        while (r := await post(client, "/admin/login", password="one more guess at it")).status == 403:
            pass
        r = await post(client, "/admin/login", password=GOOD)
        assert r.status == 429 and "15 minutes" in await r.text() and "Set-Cookie" not in r.headers
        ok = await client.get(f"/admin/login?t={env['auth'].new_link_token()}", allow_redirects=False)
        assert ok.status == 303                                           # the link from the bot still opens the panel
    run(env, s)


def test_a_right_password_forgets_the_wrong_tries(env):
    env["password"].set(GOOD)

    async def s(client):
        for _ in range(3):
            for _ in range(4):
                assert (await post(client, "/admin/login", password="not this one at all")).status == 403
            assert (await post(client, "/admin/login", password=GOOD)).status == 303
    run(env, s)


def test_no_password_set_means_no_password_login(env):
    async def s(client):
        assert (await post(client, "/admin/login", password="")).status == 403
        page = await (await client.get("/admin/login")).text()
        assert 'type="password"' not in page and "/admin" in page
        r = await client.post("/admin/login", data=b"x" * 100_000, headers={"Content-Type": "application/x-www-form-urlencoded"})
        assert r.status == 413
    run(env, s)


def test_the_panel_asks_for_a_login_and_shows_the_form(env):
    env["password"].set(GOOD)

    async def s(client):
        r = await client.get("/admin/bookings")
        html = await r.text()
        assert r.status == 403 and 'action="/admin/login"' in html and 'autocomplete="current-password"' in html
    run(env, s)


def test_changing_the_password_needs_the_old_one_and_logs_out_other_devices(env):
    env["password"].set(GOOD)
    other = env["auth"].open()

    async def s(client):
        await post(client, "/admin/login", password=GOOD)
        c = await csrf(client)
        assert (await post(client, "/admin/password", current=GOOD, new=OTHER, repeat=OTHER)).status == 403          # no CSRF token
        r = await post(client, "/admin/password", csrf=c, new=OTHER, repeat=OTHER)
        assert r.status == 400 and env["password"].check(GOOD)
        r = await post(client, "/admin/password", csrf=c, current=GOOD, new=OTHER, repeat=OTHER)
        assert r.status == 303 and env["password"].check(OTHER) and not env["password"].check(GOOD)
        assert (await client.get("/admin/")).status == 200 and env["auth"].session(other) is None
    run(env, s)


def test_a_forgotten_password_is_replaced_after_a_login_with_the_bot_link(env):
    env["password"].set(GOOD)

    async def s(client):
        await client.get(f"/admin/login?t={env['auth'].new_link_token()}")
        c = await csrf(client)
        assert 'name="current"' not in await (await client.get("/admin/password")).text()
        assert (await post(client, "/admin/password", csrf=c, new=OTHER, repeat=OTHER)).status == 303
        assert env["password"].check(OTHER)
    run(env, s)


def test_overview_suggests_a_password_until_there_is_one(env):
    async def s(client):
        await client.get(f"/admin/login?t={env['auth'].new_link_token()}")
        hint = 'class="notice"><p>'
        assert hint in await (await client.get("/admin/")).text()
        env["password"].set(GOOD)
        assert hint not in await (await client.get("/admin/")).text()
    run(env, s)


def test_a_password_never_reaches_the_settings_or_their_versions(env):
    env["password"].set(GOOD)
    for f in env["tmp"].rglob("*.json"):
        assert "alma" not in f.read_text(encoding="utf-8")
    assert "password" not in json.dumps(env["admin"].store.load_raw())


def test_the_provider_command_prints_a_link_the_running_panel_accepts(env, monkeypatch, capsys):
    from bot.__main__ import password_link_cli
    monkeypatch.setenv("DATA_DIR", str(env["tmp"]))
    monkeypatch.setenv("ADMIN_BASE_URL", "https://dr.example/")
    password_link_cli()
    token = re.search(r"https://dr\.example/admin/new-password\?t=(\S+)", capsys.readouterr().out).group(1)

    async def s(client):
        assert (await post(client, "/admin/new-password", t=token, new=GOOD, repeat=GOOD)).status == 303
    run(env, s)
