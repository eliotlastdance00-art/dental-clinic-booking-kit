"""Admin v2.7 (issue #57): saved / error messages that are seen and announced, the first bad field focused, and the
unsaved-changes script wired into every settings form."""
import asyncio
import re

from aiohttp import CookieJar
from aiohttp.test_utils import TestClient, TestServer

from bot.admin.auth import Auth
from bot.admin.store import SettingsStore
from bot.web import views
from bot.web.server import AdminApp

T = lambda key: key  # noqa: E731


def page(body, flash=None):
    return views.layout(T, doctor="Dr", active="contacts", body=body, csrf="x", flash=flash, langs=[])


def test_saved_message_is_a_status_at_the_top_and_next_to_save():
    body = views.form("/admin/contacts", "x", '<input name="phone" value="1">', T)
    html = page(body, ("ok", "Saved."))
    assert '<div class="flash flash--ok" role="status" id="flash">Saved.</div>' in html
    assert re.search(r'<div class="sticky"><button class="btn btn--primary" type="submit">save</button>'
                     r'<span class="save-note save-note--ok" aria-hidden="true">Saved.</span></div>', html)
    assert html.index('id="flash"') < html.index('<form method="post" action="/admin/contacts"')   # the top one comes first
    assert "autofocus" not in html and "<!--save-note-->" not in html


def test_error_message_is_an_alert_and_the_first_bad_field_gets_the_cursor():
    body = views.form("/admin/contacts", "x", '<input name="a" aria-invalid="true"><input name="b" aria-invalid="true">', T)
    html = page(body, ("error", "Please fix the marked fields."))
    assert 'role="alert"' in html and 'role="status"' not in html
    assert '<input name="a" aria-invalid="true" autofocus>' in html and '<input name="b" aria-invalid="true">' in html
    assert 'save-note--error' in html


def test_no_message_leaves_no_placeholder():
    html = page(views.form("/admin/contacts", "x", "", T))
    assert "<!--save-note-->" not in html and 'class="flash' not in html and "save-note" not in html.split("</style>")[1]


def test_only_settings_forms_are_watched_and_both_scripts_load():
    html = page(views.form("/admin/contacts", "x", "", T))
    assert '<script src="/admin/dirty.js" defer></script>' in html and '<script src="/admin/admin.js" defer></script>' in html
    forms = re.findall(r"<form[^>]*>", html)
    watched = [f for f in forms if "data-dirty" in f]
    assert watched == ['<form method="post" action="/admin/contacts" data-dirty>']     # not logout, not the language switch


# ---------- through the server ----------
def run(tmp_path, scenario):
    site = tmp_path / "site"
    site.mkdir(exist_ok=True)
    (site / "index.html").write_text("x", encoding="utf-8")
    store, auth = SettingsStore(path=tmp_path / "doctor.json"), Auth()
    app = AdminApp(store, auth, site_dir=site, uploads_dir=tmp_path / "u").app()

    async def go():
        async with TestClient(TestServer(app), cookie_jar=CookieJar(unsafe=True)) as c:
            await c.get(f"/admin/login?t={auth.new_link_token()}", allow_redirects=False)
            return await scenario(c)
    return asyncio.run(go())


def test_bad_contacts_focus_the_phone_and_a_save_says_so(tmp_path):
    async def s(c):
        html = await (await c.get("/admin/contacts")).text()
        csrf = re.search(r'name="csrf" value="([^"]+)"', html).group(1)
        bad = await c.post("/admin/contacts", data={"csrf": csrf, "phone": "abc", "address_en": "Street 1", "map_url": "", "telegram_bot_username": ""})
        good = await c.post("/admin/contacts", data={"csrf": csrf, "phone": "+993 61 234567", "address_en": "Street 1", "map_url": "",
                                                     "telegram_bot_username": ""})
        js = await c.get("/admin/dirty.js")
        return bad.status, await bad.text(), good.status, await good.text(), js.status, js.headers["Content-Type"], await js.text()
    bad_status, bad, good_status, good, js_status, js_type, js = run(tmp_path, s)
    assert bad_status == 400 and 'role="alert"' in bad
    assert re.search(r'<input type="tel" id="phone" name="phone" value="abc" aria-invalid="true"[^>]*autofocus', bad)
    assert good_status == 200 and 'role="status"' in good and "save-note--ok" in good          # followed the redirect
    assert js_status == 200 and js_type.startswith("text/javascript") and "beforeunload" in js


def test_every_settings_page_has_one_watched_form_with_a_save_bar(tmp_path):
    pages = ["/admin/profile", "/admin/contacts", "/admin/hours", "/admin/services", "/admin/appearance", "/admin/prices", "/admin/chat",
             "/admin/campaigns"]

    async def s(c):
        return {p: await (await c.get(p)).text() for p in pages}
    for path, html in run(tmp_path, s).items():
        assert html.count("data-dirty") == 1, path
        assert re.search(r'<div class="sticky">.*?btn--primary', html, re.S), path
