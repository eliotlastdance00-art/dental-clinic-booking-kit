"""Admin v2.2 (issue #52): language tabs, only the main language required, fallback to it on the site and in the bot,
and "copy from the main language" that never overwrites."""
import asyncio
import copy
import json
import re

import pytest
from aiohttp import CookieJar
from aiohttp.test_utils import TestClient, TestServer

from bot.admin import forms as F
from bot.admin.auth import Auth
from bot.admin.store import SettingsStore
from bot.config import ROOT, load_clinic, public_clinic, resolve, text, validate
from bot.core import Engine, Incoming
from bot.storage import Storage
from bot.web import views
from bot.web.server import AdminApp, missing_translations

TEMPLATE = json.loads((ROOT / "config" / "clinic.json").read_text(encoding="utf-8"))
T = lambda key: key  # noqa: E731


def partly_translated():
    """The bundled config with some Russian and Turkmen texts left empty (main language: English)."""
    raw = copy.deepcopy(TEMPLATE)
    raw["doctor"]["name"]["ru"] = ""
    raw["doctor"]["bio"]["tk"] = "   "
    raw["address"]["ru"] = ""
    c = resolve(raw, fill=False)
    raw["services"] = copy.deepcopy(c["services"])
    raw["services"][0]["description"]["ru"] = ""
    raw["services"][0]["name"].pop("tk")
    return raw


# ---------- only the main language is required ----------
def test_only_the_main_language_is_required_in_every_form():
    main_only = {"name_en": "Dr. A", "address_en": "Street 1", "phone": "+993 61 123456"}
    _, errors = F.apply_profile(TEMPLATE, F.SimpleForm(main_only))
    assert errors == {}
    _, errors = F.apply_contacts(TEMPLATE, F.SimpleForm(main_only))
    assert errors == {}
    _, errors = F.apply_contacts(TEMPLATE, F.SimpleForm({**main_only, "address_en": "", "address_ru": "Улица 1"}))
    assert errors == {"address_en": "main_required"}
    services = load_clinic()["services"][:1]
    row = {"service_id": [services[0]["id"]], "price": ["10"], "duration": ["30"], "name_en": ["Check-up"], "name_ru": [""],
           "name_tk": [""], "desc_en": [""], "desc_ru": [""], "desc_tk": [""]}
    new, errors = F.apply_services(TEMPLATE, services, F.SimpleForm(row))
    assert errors == {} and new["services"][0]["name"] == {"en": "Check-up", "ru": "", "tk": ""}
    _, errors = F.apply_services(TEMPLATE, services, F.SimpleForm({**row, "name_en": [""], "name_ru": ["Осмотр"]}))
    assert errors == {"name_0": "main_required"}


def test_validation_needs_only_the_main_language():
    raw = partly_translated()
    validate(resolve(raw))
    raw["doctor"]["name"]["en"] = ""
    with pytest.raises(Exception, match="main language"):
        validate(resolve(raw))


# ---------- fallback ----------
def test_empty_languages_fall_back_to_the_main_language_for_the_site():
    raw = partly_translated()
    c = resolve(raw)
    assert c["doctor"]["name"]["ru"] == raw["doctor"]["name"]["en"]
    assert c["doctor"]["bio"]["tk"] == raw["doctor"]["bio"]["en"]
    assert c["address"]["ru"] == raw["address"]["en"]
    assert c["services"][0]["description"]["ru"] == raw["services"][0]["description"]["en"]
    assert c["services"][0]["name"]["tk"] == raw["services"][0]["name"]["en"]
    pub = public_clinic(c)                                   # what build_site.sh and the admin's site build write
    assert pub["doctor"]["name"]["ru"] == raw["doctor"]["name"]["en"]
    assert resolve(raw, fill=False)["address"]["ru"] == ""   # the admin forms still see the empty field


def test_empty_languages_fall_back_to_the_main_language_in_the_bot():
    raw = partly_translated()
    e = Engine(resolve(raw), Storage(":memory:"), owners=[])
    e.db.set_lang("telegram:5", "tk")
    turn = e.handle(Incoming("telegram", "5", "5", action="book"))
    en_name = raw["services"][0]["name"]["en"]
    assert any(en_name in b.label for row in turn.replies[0].buttons for b in row)
    e.db.set_lang("telegram:6", "ru")
    info = e.handle(Incoming("telegram", "6", "6", action="services")).replies[0].text
    assert raw["services"][0]["description"]["en"][:20] in info


def test_text_skips_empty_translations():
    assert text({"en": "", "ru": "Привет"}, "tk", fallback="en") == "Привет"
    assert text({"en": "Hello", "ru": ""}, "ru", fallback="en") == "Hello"


def test_old_configs_load_unchanged():
    raw = copy.deepcopy(TEMPLATE)                            # every language filled, as before #52
    assert resolve(raw) == resolve(raw, fill=False)
    assert load_clinic() == resolve(TEMPLATE)
    validate(load_clinic())


# ---------- copy from the main language ----------
def test_copy_fills_only_empty_fields_and_never_overwrites():
    form = F.SimpleForm({"csrf": "x", "copy_lang": "ru", "name_en": "Dr. A", "name_ru": "Др. А", "bio_en": "About", "bio_ru": "",
                         "edu_text_en": ["MD", "PhD"], "edu_text_ru": ["Врач", ""], "edu_year": ["2010", "2015"]})
    out = F.copy_from_main(form, "ru", "en")
    assert out["name_ru"] == ["Др. А"] and out["bio_ru"] == ["About"] and out["edu_text_ru"] == ["Врач", "PhD"]
    assert "csrf" not in out and "copy_lang" not in out and out["edu_year"] == ["2010", "2015"]


def test_missing_counts_name_each_language():
    form = F.SimpleForm({"name_en": "A", "name_ru": "", "name_tk": "Ä", "bio_en": "", "bio_ru": "", "edu_text_en": ["x", "y"],
                         "edu_text_ru": ["x"], "edu_text_tk": ["x", "y"]})
    assert missing_translations(form, ["en", "ru", "tk"], "en") == {"ru": 2, "tk": 0}


# ---------- tabs in the page ----------
def test_tabs_mark_the_main_language_and_count_empty_fields():
    html = views.lang_tabs(T, ["tk", "ru", "en"], "en", {"tk": 2, "ru": 0})
    assert re.findall(r'data-tab="(\w+)"', html) == ["tk", "ru", "en"]
    assert "lang_main" in html.split('data-tab="en"')[1] and "lang_empty" in html.split('data-tab="tk"')[1]
    assert re.findall(r'name="copy_lang" value="(\w+)"', html) == ["tk"]          # only where something is empty
    assert views.lang_tabs(T, ["en"], "en", {}) == ""


@pytest.fixture
def env(tmp_path):
    site = tmp_path / "site"
    site.mkdir()
    (site / "index.html").write_text("<h1>public</h1>", encoding="utf-8")
    store = SettingsStore(path=tmp_path / "doctor.json")
    store.save(partly_translated())
    auth = Auth()
    return dict(app=AdminApp(store, auth, site_dir=site, uploads_dir=tmp_path / "u").app(), store=store, auth=auth)


def run(env, scenario):
    async def go():
        async with TestClient(TestServer(env["app"]), cookie_jar=CookieJar(unsafe=True)) as client:
            await client.get(f"/admin/login?t={env['auth'].new_link_token()}", allow_redirects=False)
            return await scenario(client)
    return asyncio.run(go())


def test_every_translatable_page_has_tabs_and_the_script(env):
    async def s(client):
        for page in ["profile", "contacts", "services", "chat"]:
            r = await client.get(f"/admin/{page}")
            html = await r.text()
            assert "data-ltabs" in html, page
            inputs = re.findall(r'<div class="lang" data-lang="(\w+)">', html)
            assert inputs and set(inputs) == {"en", "ru", "tk"}, page
            assert "script-src 'self'" in r.headers["Content-Security-Policy"]
        html = await (await client.get("/admin/contacts")).text()
        ru_tab = re.search(r'data-tab="ru".*?</button>', html, re.S).group(0)
        assert "1 empty" in ru_tab                                                   # the empty Russian address
        js = await client.get("/admin/admin.js")
        assert js.status == 200 and "javascript" in js.headers["Content-Type"] and "data-ltabs" in await js.text()
    run(env, s)


def test_copy_button_fills_the_form_and_saves_nothing(env):
    async def s(client):
        html = await (await client.get("/admin/profile")).text()
        csrf = re.search(r'name="csrf" value="([^"]+)"', html).group(1)
        before = env["store"].load_raw()
        form = {"csrf": csrf, "copy_lang": "ru", "name_en": "Dr. Leyla", "name_ru": "Др. Лейла", "name_tk": "",
                "bio_en": "About me", "bio_ru": "", "bio_tk": "", "title_en": "", "title_ru": "", "title_tk": "", "since": "2013"}
        r = await client.post("/admin/profile", data=form)
        html = await r.text()
        assert r.status == 200 and env["store"].load_raw() == before                # nothing saved
        assert 'name="name_ru" value="Др. Лейла"' in html                           # filled field kept
        assert re.search(r'<textarea id="bio_ru" name="bio_ru"[^>]*>About me</textarea>', html)
        assert 'data-active="ru"' in html and "flash--ok" in html
        for bad in ["en", "de"]:
            r = await client.post("/admin/profile", data={**form, "copy_lang": bad})
            assert r.status == 400
    run(env, s)


def test_hidden_rows_stay_hidden_despite_their_display_style():
    # the tabs hide rows with the hidden attribute; .lang rows and .btn set their own display, which must not win
    assert "[hidden]{display:none!important}" in views.CSS
