"""Admin panel over real HTTP (aiohttp test server): login, CSRF, headers, forms, uploads, XSS, public site."""
import asyncio
import json
import re

import pytest
from aiohttp import CookieJar, FormData
from aiohttp.test_utils import TestClient, TestServer

from bot.admin.auth import Auth
from bot.admin.store import SettingsStore
from bot.web.server import AdminApp

PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 64


@pytest.fixture
def env(tmp_path):
    site = tmp_path / "site"
    site.mkdir()
    (site / "index.html").write_text("<h1>public</h1>", encoding="utf-8")
    saved = []
    store = SettingsStore(path=tmp_path / "doctor.json", on_saved=saved.append)
    auth = Auth()
    app = AdminApp(store, auth, site_dir=site, uploads_dir=tmp_path / "uploads").app()
    return dict(app=app, store=store, auth=auth, saved=saved, tmp=tmp_path)


def run(env, scenario):
    async def go():
        async with TestClient(TestServer(env["app"]), cookie_jar=CookieJar(unsafe=True)) as client:
            return await scenario(client)
    return asyncio.run(go())


async def login(client, auth):
    r = await client.get(f"/admin/login?t={auth.new_link_token()}", allow_redirects=False)
    assert r.status == 303
    return r


async def csrf_of(client, path="/admin/contacts"):
    html = await (await client.get(path)).text()
    return re.search(r'name="csrf" value="([^"]+)"', html).group(1)


def test_admin_is_closed_without_a_login_link(env):
    async def s(client):
        r = await client.get("/admin/")
        assert r.status == 403 and "/admin" in await r.text()
        r = await client.get("/admin/login?t=forged", allow_redirects=False)
        assert r.status == 403
        assert r.headers["Cache-Control"] == "no-store" and "frame-ancestors 'none'" in r.headers["Content-Security-Policy"]
    run(env, s)


def test_login_link_sets_a_strict_cookie_and_works_once(env):
    async def s(client):
        token = env["auth"].new_link_token()
        r = await client.get(f"/admin/login?t={token}", allow_redirects=False)
        cookie = r.headers["Set-Cookie"]
        assert r.status == 303 and "HttpOnly" in cookie and "SameSite=Strict" in cookie and "Path=/admin" in cookie
        assert (await client.get(f"/admin/login?t={token}", allow_redirects=False)).status == 403
        r = await client.get("/admin/")
        assert r.status == 200 and "Premium" in await r.text() and r.headers["X-Content-Type-Options"] == "nosniff"
    run(env, s)


def test_posts_need_the_csrf_token(env):
    async def s(client):
        await login(client, env["auth"])
        r = await client.post("/admin/contacts", data={"phone": "+993 61 123456"})
        assert r.status == 403 and env["saved"] == []
    run(env, s)


def test_contacts_errors_then_save(env):
    async def s(client):
        await login(client, env["auth"])
        csrf = await csrf_of(client)
        bad = {"csrf": csrf, "phone": "call me", "address_en": "A", "address_ru": "A", "address_tk": "A", "map_url": "", "telegram_bot_username": ""}
        r = await client.post("/admin/contacts", data=bad)
        html = await r.text()
        assert r.status == 400 and 'aria-invalid="true"' in html and "Enter a phone number" in html and 'value="call me"' in html
        good = dict(bad, phone="+993 61 765432")
        r = await client.post("/admin/contacts", data=good, allow_redirects=False)
        assert r.status == 303 and r.headers["Location"] == "/admin/contacts?saved=1"
        assert env["store"].load_raw()["phone"] == "+993 61 765432" and env["saved"][-1]["phone"] == "+993 61 765432"
        assert "Saved." in await (await client.get("/admin/contacts?saved=1")).text()
    run(env, s)


def test_text_from_the_doctor_is_escaped(env):
    async def s(client):
        await login(client, env["auth"])
        csrf = await csrf_of(client, "/admin/profile")
        evil = '<script>alert(1)</script>'
        data = {"csrf": csrf, "name_en": evil, "name_ru": "Д-р", "name_tk": "Dr", "since": "2013"}
        assert (await client.post("/admin/profile", data=data, allow_redirects=False)).status == 303
        html = await (await client.get("/admin/profile")).text()
        assert evil not in html and "&lt;script&gt;alert(1)&lt;/script&gt;" in html
    run(env, s)


def test_services_and_undo(env):
    async def s(client):
        await login(client, env["auth"])
        html = await (await client.get("/admin/services")).text()
        csrf = re.search(r'name="csrf" value="([^"]+)"', html).group(1)
        ids = re.findall(r'name="service_id" value="([^"]*)"', html)
        prices = re.findall(r'name="price" value="([^"]*)"', html)
        durations = re.findall(r'name="duration" value="([^"]*)"', html)
        names = {l: re.findall(rf'name="name_{l}" value="([^"]*)"', html) for l in ("en", "ru", "tk")}
        form = [("csrf", csrf), ("remove", "retainer")]
        for i, sid in enumerate(ids):
            form += [("service_id", sid), ("price", prices[i]), ("duration", durations[i])]
            form += [(f"name_{l}", names[l][i]) for l in ("en", "ru", "tk")] + [(f"desc_{l}", "") for l in ("en", "ru", "tk")]
        r = await client.post("/admin/services", data=form, allow_redirects=False)
        assert r.status == 303, await r.text()
        assert "retainer" not in [x["id"] for x in env["store"].load_raw()["services"]]
        csrf = await csrf_of(client, "/admin/")
        r = await client.post("/admin/undo", data={"csrf": csrf}, allow_redirects=False)
        assert r.headers["Location"] == "/admin/?undone=1" and "services" not in env["store"].load_raw()
    run(env, s)


def test_photo_upload_checks_the_content(env):
    async def s(client):
        await login(client, env["auth"])
        csrf = await csrf_of(client, "/admin/media")
        fake = FormData(); fake.add_field("csrf", csrf); fake.add_field("file", b"GIF89a....", filename="me.png", content_type="image/png")
        r = await client.post("/admin/media/photo", data=fake)
        assert r.status == 400 and "This file type is not allowed" in await r.text()
        real = FormData(); real.add_field("csrf", csrf); real.add_field("file", PNG, filename="me.jpg", content_type="image/jpeg")
        r = await client.post("/admin/media/photo", data=real, allow_redirects=False)
        assert r.status == 303 and env["store"].load_raw()["doctor"]["photo"] == "media/photo.png"
        assert (env["tmp"] / "uploads" / "photo.png").read_bytes() == PNG
    run(env, s)


def test_public_site_and_logout(env):
    async def s(client):
        r = await client.get("/")
        assert r.status == 200 and "public" in await r.text() and "script-src 'self'" in r.headers["Content-Security-Policy"]
        assert (await client.get("/health")).status == 404
        await login(client, env["auth"])
        csrf = await csrf_of(client, "/admin/")
        await client.post("/admin/logout", data={"csrf": csrf}, allow_redirects=False)
        assert (await client.get("/admin/")).status == 403
    run(env, s)
