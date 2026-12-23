"""Admin v2.6 (issue #56): one editable list for services and education: Add, Remove (with Undo), Move up / down.
All buttons are submit buttons of the page's form, so everything here runs without JavaScript."""
import asyncio
import json
import re

import pytest
from aiohttp import CookieJar
from aiohttp.test_utils import TestClient, TestServer

from bot.admin import lists
from bot.admin.auth import Auth
from bot.admin.forms import SimpleForm
from bot.admin.store import SettingsStore
from bot.config import public_clinic
from bot.web import views
from bot.web.server import AdminApp
from bot.web.site_builder import build_site

T = lambda key: key  # noqa: E731


# ---------- the list operations ----------
def test_parse_accepts_only_the_four_actions():
    assert lists.parse("add") == ("add", 0) and lists.parse("up:2") == ("up", 2) and lists.parse("remove:10") == ("remove", 10)
    for bad in ["", "up", "add:1", "delete:1", "up:-1", "up:1000", "down:x", None]:
        assert lists.parse(bad) is None


def test_apply_moves_and_removes_every_column_together():
    form = SimpleForm({"a": ["1", "2", "3"], "b": ["x", "y"], "other": "keep", "list_op": "up:1"})
    moved, at = lists.apply(form, ["a", "b"], "up", 1)
    assert moved.getall("a") == ["2", "1", "3"] and moved.getall("b") == ["y", "x", ""] and at == 0
    assert moved.get("other") == "keep" and moved.getall("list_op") == []
    gone, at = lists.apply(form, ["a", "b"], "remove", 0)
    assert gone.getall("a") == ["2", "3"] and gone.getall("b") == ["y", ""] and at is None
    same, at = lists.apply(form, ["a", "b"], "up", 0)                # the first row cannot go up
    assert same.getall("a") == ["1", "2", "3"] and at == 0
    same, at = lists.apply(form, ["a", "b"], "down", 2)
    assert same.getall("a") == ["1", "2", "3"] and at == 2
    _, at = lists.apply(form, ["a", "b"], "remove", 7)               # out of range: nothing changes
    assert at is None


# ---------- the shared row ----------
def test_row_has_name_left_meta_right_and_accessible_tools():
    html = views.list_item(T, i=0, n=2, anchor="svc-0", title="Braces", meta="150 TMT", body="<p>fields</p>", open_=False)
    assert re.search(r'<summary><span class="item__name">Braces</span><span class="item__meta">150 TMT</span></summary>', html)
    assert ' open' not in html.split(">")[0]
    tools = re.findall(r'<button [^>]*name="list_op" value="([^"]+)" formnovalidate aria-label="([^"]+)"( disabled)?', html)
    assert tools == [("up:0", "list_up: Braces", " disabled"), ("down:0", "list_down: Braces", ""), ("remove:0", "list_remove: Braces", "")]
    assert 'role="group"' in html


def test_enter_in_a_field_saves_instead_of_moving_a_row():
    html = views.form("/admin/services", "tok", views.list_item(T, i=0, n=1, anchor="a", title="x", meta="", body="", open_=True), T)
    first_button = re.search(r"<button[^>]*>", html).group(0)
    assert 'class="vh"' in first_button and "name=" not in first_button      # the form's default button is a plain Save


def test_no_permanent_empty_row():
    get = lambda n, d="": d  # noqa: E731
    html = views.profile(T, ["en"], get, lambda n: [], {}, "x")
    assert "edu-0" not in html and "edu_none" in html and 'value="add"' in html
    html = views.profile(T, ["en"], get, lambda n: [], {}, "x", add=True)
    assert re.search(r'<details class="item" id="edu-0" open>', html) and "edu_new" in html
    rows = [{"id": "a", "price": 1, "duration": 30, "name": {"en": "A"}, "description": {}}]
    html = views.services(T, ["en"], rows, "TMT", {}, "x")
    assert html.count('<details class="item"') == 1 and "add_service" not in html and "svc_add" in html


# ---------- pages ----------
@pytest.fixture
def panel(tmp_path):
    site = tmp_path / "site"
    site.mkdir()
    (site / "index.html").write_text("x", encoding="utf-8")
    built = tmp_path / "public"
    store = SettingsStore(path=tmp_path / "doctor.json", on_saved=lambda c: build_site(built, c))
    auth = Auth()
    make = lambda: AdminApp(store, auth, site_dir=site, uploads_dir=tmp_path / "u").app()  # noqa: E731  one app per event loop
    return dict(make=make, auth=auth, store=store, built=built)


def run(panel, scenario):
    async def go():
        async with TestClient(TestServer(panel["make"]()), cookie_jar=CookieJar(unsafe=True)) as c:
            await c.get(f"/admin/login?t={panel['auth'].new_link_token()}", allow_redirects=False)
            return await scenario(c)
    return asyncio.run(go())


def fields(html):
    """The form as the browser would post it: every named field in order (checkboxes only when checked)."""
    out = []
    for tag in re.findall(r"<(?:input|textarea)[^>]*>(?:[^<]*</textarea>)?", html):
        name = re.search(r'name="([^"]+)"', tag)
        if not name or 'type="file"' in tag or (('type="checkbox"' in tag or 'type="radio"' in tag) and "checked" not in tag):
            continue
        if tag.startswith("<textarea"):
            value = re.search(r">([^<]*)</textarea>", tag).group(1)
        else:
            m = re.search(r'value="([^"]*)"', tag)
            value = m.group(1) if m else ""
        out.append((name.group(1), value.replace("&amp;", "&").replace("&quot;", '"').replace("&#x27;", "'")))
    return out


async def post_op(c, page_path, op, change=None):
    html = await (await c.get(page_path)).text()
    form = re.search(r'<form method="post" action="' + page_path + r'" data-dirty>.*?</form>', html, re.S).group(0)
    data = [(k, v) for k, v in fields(form)]
    if change:
        data = change(data)
    data.append(("list_op", op))
    return await c.post(page_path, data=data, allow_redirects=False)


def site_services(panel):
    return [s["id"] for s in json.loads((panel["built"] / "data" / "clinic.json").read_text(encoding="utf-8"))["services"]]


def test_services_move_down_saves_the_order_and_the_site_follows(panel):
    before = [s["id"] for s in panel["store"].resolved()["services"]]

    async def s(c):
        r = await post_op(c, "/admin/services", "down:0")
        page = await (await c.get(r.headers["Location"])).text()
        return r, page
    r, page = run(panel, s)
    after = [s["id"] for s in panel["store"].resolved()["services"]]
    assert r.status == 303 and r.headers["Location"] == "/admin/services?saved=1&open=1#svc-1"
    assert after == [before[1], before[0]] + before[2:]
    assert site_services(panel) == after                              # the public site gets the new order
    assert re.search(r'<details class="item" id="svc-1" open>', page)    # the moved row stays open where it went


def test_services_remove_and_undo(panel):
    before = [s["id"] for s in panel["store"].resolved()["services"]]

    async def s(c):
        r = await post_op(c, "/admin/services", "remove:2")
        page = await (await c.get(r.headers["Location"])).text()
        csrf = re.search(r'name="csrf" value="([^"]+)"', page).group(1)
        u = await c.post("/admin/undo", data={"csrf": csrf, "back": "/admin/services"}, allow_redirects=False)
        return r, page, u
    r, page, u = run(panel, s)
    assert r.headers["Location"] == "/admin/services?removed=1"
    assert 'class="undo-bar"' in page and 'name="back" value="/admin/services"' in page and "Removed and saved" in page
    assert u.headers["Location"] == "/admin/services?undone=1"
    assert [s["id"] for s in panel["store"].resolved()["services"]] == before


def test_services_add_shows_one_empty_open_row_and_saves_nothing(panel):
    async def s(c):
        r = await post_op(c, "/admin/services", "add")
        return r.status, await r.text()
    status, html = run(panel, s)
    n = len(panel["store"].resolved()["services"])
    assert status == 200 and html.count('<details class="item"') == n + 1
    assert re.search(rf'<details class="item" id="svc-{n}" open>', html)
    assert not panel["store"].versions()                              # nothing saved

    async def fill(c):
        def add_row(data):
            return data + [("service_id", "whitening"), ("price", "300"), ("duration", "45")] + \
                [(f"name_{x}", "Whitening") for x in ("en", "ru", "tk")] + [(f"desc_{x}", "Brighter teeth") for x in ("en", "ru", "tk")]
        return await post_op(c, "/admin/services", "up:%d" % n, change=add_row)    # typed into the new row, then moved it up
    r = run(panel, fill)
    ids = [s["id"] for s in panel["store"].resolved()["services"]]
    assert r.status == 303 and ids[-2] == "whitening" and len(ids) == n + 1


def test_education_add_remove_reorder_and_site(panel):
    raw = panel["store"].load_raw()
    raw["doctor"]["education"] = [{"year": 2010, "text": {x: "University" for x in raw["languages"]}},
                                  {"year": 2015, "text": {x: "Residency" for x in raw["languages"]}},
                                  {"year": 2012, "text": {x: "Course" for x in raw["languages"]}}]
    panel["store"].save(raw)

    async def s(c):
        up = await post_op(c, "/admin/profile", "up:2")               # Course before Residency
        gone = await post_op(c, "/admin/profile", "remove:0")
        add = await post_op(c, "/admin/profile", "add")
        return up, gone, add.status, await add.text()
    up, gone, add_status, add_html = run(panel, s)
    assert up.headers["Location"] == "/admin/profile?saved=1&open=1#edu-1" and gone.headers["Location"] == "/admin/profile?removed=1"
    edu = panel["store"].load_raw()["doctor"]["education"]
    assert [(e["year"], e["text"]["en"]) for e in edu] == [(2012, "Course"), (2015, "Residency")]   # the doctor's order, not by year
    site = json.loads((panel["built"] / "data" / "clinic.json").read_text(encoding="utf-8"))
    assert [e["year"] for e in site["doctor"]["education"]] == [2012, 2015]
    assert add_status == 200 and re.search(r'<details class="item" id="edu-2" open>', add_html)
    summaries = re.findall(r'<span class="item__name">([^<]+)</span><span class="item__meta">(\d*)</span>', add_html)
    assert summaries[:2] == [("Course", "2012"), ("Residency", "2015")]


def test_unknown_list_action_is_refused(panel):
    async def s(c):
        bad = await post_op(c, "/admin/services", "explode:1")
        other = await post_op(c, "/admin/contacts", "add")
        return bad.status, other.status
    assert run(panel, s) == (400, 400)


def test_a_move_with_an_error_elsewhere_saves_nothing_and_keeps_the_typing(panel):
    async def s(c):
        def broken(data):
            i = [k for k, _ in data].index("price")
            data[i] = ("price", "abc")
            return data
        r = await post_op(c, "/admin/services", "down:1", change=broken)
        return r.status, await r.text()
    status, html = run(panel, s)
    assert status == 400 and 'value="abc"' in html and not panel["store"].versions()


def test_list_texts_exist_in_every_language():
    from bot.config import ROOT
    load = lambda lang: json.loads((ROOT / "locales" / f"{lang}.json").read_text(encoding="utf-8"))["admin"]  # noqa: E731
    keys = {"list_up", "list_down", "list_remove", "list_tools", "list_removed", "svc_add", "edu_add", "edu_new", "edu_none"}
    for lang in ("en", "ru", "tk"):
        assert keys <= {k for k, v in load(lang).items() if v}, lang


def test_public_clinic_keeps_the_order():
    c = {"services": [{"id": "b"}, {"id": "a"}], "doctor": {"education": [{"year": 2020}, {"year": 2001}]}}
    assert [s["id"] for s in public_clinic(c)["services"]] == ["b", "a"]


def test_new_service_without_a_description_is_marked_in_the_form():
    from bot.admin.forms import apply_services
    from bot.config import ROOT
    raw = json.loads((ROOT / "config" / "clinic.json").read_text(encoding="utf-8"))
    form = SimpleForm({"service_id": ["new"], "price": ["10"], "duration": ["30"], "name_en": ["New"], "desc_en": [""]})
    _, errors = apply_services(raw, [], form)
    assert errors == {"desc_0": "main_required"}


# ---------- removing a service that other settings use (review on #64) ----------
def test_removing_a_service_takes_it_out_of_symptoms_and_ad_links(tmp_path):
    from datetime import datetime, timedelta
    from bot.storage import Storage
    site = tmp_path / "site"
    site.mkdir()
    (site / "index.html").write_text("x", encoding="utf-8")
    built = tmp_path / "public"
    store = SettingsStore(path=tmp_path / "doctor.json", on_saved=lambda c: build_site(built, c))
    raw = store.load_raw()
    raw["campaigns"] = [{"code": "insta", "name": "Instagram", "service": "consult"}, {"code": "flyer", "name": "Flyer"}]
    store.save(raw)
    before = store.resolved()
    assert before["services"][0]["id"] == "consult"
    using = [s["id"] for s in before["symptoms"] if "consult" in s["services"]]
    assert using                                                     # the specialty's symptom helper uses it
    db = Storage(":memory:")
    now = datetime(2030, 1, 7, 9, 0)
    for h in (10, 11):
        db.book(user_key=f"u{h}", channel="telegram", chat_key="1", lang="en", service_id="consult", start=now + timedelta(hours=h),
                end=now + timedelta(hours=h, minutes=30), name="Demo", phone="+99360000000", now=now)
    auth = Auth()
    app = lambda: AdminApp(store, auth, site_dir=site, uploads_dir=tmp_path / "u", db=db, clock=lambda: now).app()  # noqa: E731

    async def go():
        async with TestClient(TestServer(app()), cookie_jar=CookieJar(unsafe=True)) as c:
            await c.get(f"/admin/login?t={auth.new_link_token()}", allow_redirects=False)
            r = await post_op(c, "/admin/services", "remove:0")
            page = await (await c.get(r.headers["Location"])).text()
            csrf = re.search(r'name="csrf" value="([^"]+)"', page).group(1)
            u = await c.post("/admin/undo", data={"csrf": csrf, "back": "/admin/services"}, allow_redirects=False)
            return r, page, u
    r, page, u = asyncio.run(go())
    loc = r.headers["Location"]
    assert r.status == 303 and loc.startswith("/admin/services?removed=1")
    assert f"&sym={len(using)}" in loc and "&ads=1" in loc and "&booked=2" in loc
    assert f"symptom helper on the site ({len(using)} symptoms changed)" in page
    assert "Ad links that opened it now open the main menu (1)" in page and "stay booked (2)" in page
    assert 'class="undo-bar" method="post" action="/admin/undo" role="status"' in page
    # undo brings the service, the symptoms (back to the specialty's) and the ad link's service back
    assert u.status == 303
    again = store.resolved()
    assert [s["id"] for s in again["services"]] == [s["id"] for s in before["services"]]
    assert again["symptoms"] == before["symptoms"] and again["campaigns"][0]["service"] == "consult"


def test_removal_keeps_every_symptom_valid_and_drops_empty_ones():
    from bot.admin.forms import apply_services, removal_effects
    from bot.config import ROOT, resolve, validate
    raw = json.loads((ROOT / "config" / "clinic.json").read_text(encoding="utf-8"))
    before = resolve(json.loads(json.dumps(raw)))
    keep = [s for s in before["services"] if s["id"] != "consult"]
    langs = raw["languages"]
    form = SimpleForm({"service_id": [s["id"] for s in keep], "price": [str(s["price"]) for s in keep],
                       "duration": [str(s["duration"]) for s in keep],
                       **{f"name_{x}": [s["name"].get(x, "") for s in keep] for x in langs},
                       **{f"desc_{x}": [s.get("description", {}).get(x, "") for s in keep] for x in langs}})
    new, errors = apply_services(raw, before["services"], form, before["symptoms"])
    assert not errors
    validate(resolve(new))                                           # the save would pass
    assert all("consult" not in s["services"] and s["services"] for s in new["symptoms"])
    only = [s["id"] for s in before["symptoms"] if s["services"] == ["consult"]]
    assert not {s["id"] for s in new["symptoms"]} & set(only)
    fx = removal_effects(before, new)
    assert fx["ids"] == ["consult"] and fx["symptoms"] == sum("consult" in s["services"] for s in before["symptoms"])
    # nothing removed: the symptom helper stays the specialty's (no copy pinned into the settings)
    new2, _ = apply_services(raw, before["services"], SimpleForm({
        "service_id": [s["id"] for s in before["services"]], "price": [str(s["price"]) for s in before["services"]],
        "duration": [str(s["duration"]) for s in before["services"]],
        **{f"name_{x}": [s["name"].get(x, "") for s in before["services"]] for x in langs},
        **{f"desc_{x}": [s.get("description", {}).get(x, "") for s in before["services"]] for x in langs}}), before["symptoms"])
    assert "symptoms" not in new2


def test_restoring_the_specialty_services_also_restores_its_symptoms():
    from bot.admin.forms import apply_services
    raw = {"languages": ["en"], "services": [{"id": "x"}], "symptoms": [{"id": "s", "services": ["x"]}]}
    new, errors = apply_services(raw, [], SimpleForm({"reset": "1"}))
    assert not errors and "services" not in new and "symptoms" not in new
