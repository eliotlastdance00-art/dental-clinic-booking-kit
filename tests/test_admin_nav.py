"""Admin v2.1 (issue #58): grouped side menu, phone menu that works without JavaScript, and the panel language switch."""
import asyncio
import re

import pytest
from aiohttp import CookieJar
from aiohttp.test_utils import TestClient, TestServer

from bot.admin.auth import Auth
from bot.admin.store import SettingsStore
from bot.web import views
from bot.web.server import AdminApp

T = lambda key: key  # noqa: E731  texts are their keys, so the tests read the structure


@pytest.fixture
def env(tmp_path):
    site = tmp_path / "site"
    site.mkdir()
    (site / "index.html").write_text("<h1>public</h1>", encoding="utf-8")
    store = SettingsStore(path=tmp_path / "doctor.json")
    auth = Auth()
    return dict(app=AdminApp(store, auth, site_dir=site, uploads_dir=tmp_path / "u").app(), store=store, auth=auth)


def run(env, scenario):
    async def go():
        async with TestClient(TestServer(env["app"]), cookie_jar=CookieJar(unsafe=True)) as client:
            await client.get(f"/admin/login?t={env['auth'].new_link_token()}", allow_redirects=False)
            return await scenario(client)
    return asyncio.run(go())


def csrf_in(html):
    return re.search(r'name="csrf" value="([^"]+)"', html).group(1)


def side(html):
    return re.search(r'<aside class="side">(.*?)</aside>', html, re.S).group(1)


# ---------- menu ----------
def test_groups_and_items_render_in_order():
    html = views.layout(T, doctor="Dr", active="hours", body="", csrf="x", langs=[("en", "English")])
    menu = side(html)
    titles = re.findall(r'<p class="nav__title"[^>]*>([^<]+)</p>', menu)
    assert titles == ["nav_group_work", "nav_group_site", "nav_group_settings"]
    assert re.findall(r'<a href="([^"]+)"', menu) == ["/admin/", "/admin/bookings", "/admin/chat", "/admin/campaigns",
                                                      "/admin/profile", "/admin/contacts", "/admin/hours", "/admin/services",
                                                      "/admin/media", "/admin/appearance", "/admin/prices", "/admin/password"]
    assert sorted(views.SECTIONS) == sorted(["dashboard", "profile", "contacts", "hours", "services", "appearance", "prices",
                                            "media", "chat", "campaigns", "bookings", "password"])                          # every page is in the menu


def test_active_page_is_marked_in_both_menus_and_the_nav_has_a_name():
    for active in views.SECTIONS:
        html = views.layout(T, doctor="Dr", active=active, body="", csrf="x", langs=[])
        current = re.findall(r'<a href="([^"]+)" aria-current=page>', html)
        assert current == [views.href(active)] * 2                  # side bar and phone menu, nothing else
        assert html.count('<nav class="nav" aria-label="menu_label">') == 2
        assert '<span class="mbar__here">nav_' + active in html     # the phone bar names the page
    assert "<details><summary>" in html and "menu</span></summary>" in html     # opens without JavaScript


def test_ids_stay_unique_with_two_menus():
    html = views.layout(T, doctor="Dr", active="dashboard", body="", csrf="x", langs=[])
    ids = re.findall(r' id="([^"]+)"', html)
    assert len(ids) == len(set(ids))


# ---------- panel language ----------
def test_switch_offers_only_the_clinics_languages_and_marks_the_current_one():
    html = views.layout(T, doctor="Dr", active="hours", body="", csrf="tok", lang="ru",
                        langs=[("tk", "Türkmençe"), ("ru", "Русский"), ("en", "English")])
    form = re.search(r'<form class="langsw".*?</form>', html, re.S).group(0)
    assert re.findall(r'value="(\w\w)" lang', form) == ["tk", "ru", "en"]
    assert re.findall(r'<button[^>]*aria-current=true>(\w+)</button>', form) == ["RU"]
    assert 'name="back" value="/admin/hours"' in form and 'name="csrf" value="tok"' in form
    assert views.lang_switch(T, langs=[("en", "English")], current="en", here="/admin/", csrf="x") == ""   # one language: no switch


def test_language_switch_saves_and_goes_back(env):
    async def s(client):
        html = await (await client.get("/admin/hours")).text()
        assert '<html lang="en"' in html and "<h1>Hours</h1>" in html
        r = await client.post("/admin/language", data={"csrf": csrf_in(html), "lang": "tk", "back": "/admin/hours"},
                              allow_redirects=False)
        assert r.status == 303 and r.headers["Location"] == "/admin/hours"
        assert env["store"].load_raw()["owner_language"] == "tk"
        html = await (await client.get("/admin/hours")).text()
        assert '<html lang="tk"' in html and "Iş wagty" in html and "Bölümler" in html
    run(env, s)


def test_language_switch_refuses_a_bad_token_and_a_foreign_language(env):
    async def s(client):
        html = await (await client.get("/admin/")).text()
        before = env["store"].load_raw().get("owner_language")
        r = await client.post("/admin/language", data={"csrf": "forged", "lang": "ru", "back": "/admin/"}, allow_redirects=False)
        assert r.status == 403
        for bad in ["de", "", "RU", "../en"]:
            r = await client.post("/admin/language", data={"csrf": csrf_in(html), "lang": bad, "back": "/admin/"},
                                  allow_redirects=False)
            assert r.status == 400
        assert env["store"].load_raw().get("owner_language") == before
    run(env, s)


def test_only_admin_pages_are_a_way_back(env):
    async def s(client):
        html = await (await client.get("/admin/")).text()
        for back in ["https://evil.example/", "//evil.example", "/admin/../x", "/admin/nope", ""]:
            r = await client.post("/admin/language", data={"csrf": csrf_in(html), "lang": "ru", "back": back}, allow_redirects=False)
            assert r.status == 303 and r.headers["Location"] == "/admin/"
    run(env, s)


def test_a_clinic_with_two_languages_offers_two(env):
    raw = env["store"].load_raw()
    raw["languages"] = ["tk", "ru"]
    raw["default_language"] = "tk"
    raw["owner_language"] = "tk"
    env["store"].save(raw)

    async def s(client):
        html = await (await client.get("/admin/")).text()
        assert re.findall(r'name="lang" value="(\w+)"', html) == ["tk", "ru"] * 2      # the header and the phone menu
        r = await client.post("/admin/language", data={"csrf": csrf_in(html), "lang": "en", "back": "/admin/"}, allow_redirects=False)
        assert r.status == 400
    run(env, s)
