"""#66: one standard on every admin page: a field's label is above it, in the same block, and nothing sits beside a field."""
import asyncio
from html.parser import HTMLParser

import pytest
from aiohttp import CookieJar
from aiohttp.test_utils import TestClient, TestServer

from bot.admin.auth import Auth
from bot.admin.store import SettingsStore
from bot.web import views
from bot.web.server import AdminApp

VOID = {"input", "meta", "br", "img", "link", "path"}
BLOCKS = {"field", "lang"}


class Fields(HTMLParser):
    """Collects (name, problem) for every visible field that breaks the standard."""

    def __init__(self):
        super().__init__()
        self.stack, self.labels, self.bad, self.seen, self.ids = [], [], [], 0, []

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        classes = set((a.get("class") or "").split())
        if a.get("id"):
            self.ids.append(a["id"])
        if tag == "label" and self.stack and self.stack[-1][1] & BLOCKS:
            self.stack[-1][2].append(a.get("for"))
        if tag in ("input", "select", "textarea") and a.get("type") not in ("hidden", "checkbox", "radio"):
            self.seen += 1
            if "hm" in classes:                       # the hours table: named by its column title and an aria-label
                if not a.get("aria-label") or not any("hday__times" in c for _, c, _ in self.stack):
                    self.bad.append((a.get("name"), "time field without a name"))
            elif not (self.stack and self.stack[-1][1] & BLOCKS and a.get("id") and a["id"] in self.stack[-1][2]):
                self.bad.append((a.get("name") or a.get("id"), "no label above it in the same block"))
        if tag not in VOID:
            self.stack.append((tag, classes, []))

    def handle_endtag(self, tag):
        while self.stack and self.stack.pop()[0] != tag:
            pass


@pytest.fixture
def pages(tmp_path):
    (tmp_path / "site").mkdir()
    store, auth = SettingsStore(path=tmp_path / "doctor.json"), Auth()
    raw = store.load_raw()
    raw["campaigns"] = [{"code": "insta", "name": "Instagram"}]
    raw["days_off"] = [{"from": "2029-01-01"}]
    store.save(raw)

    async def go():
        app = AdminApp(store, auth, site_dir=tmp_path / "site", uploads_dir=tmp_path / "u").app()
        async with TestClient(TestServer(app), cookie_jar=CookieJar(unsafe=True)) as c:
            await c.get(f"/admin/login?t={auth.new_link_token()}", allow_redirects=False)
            return {s: await (await c.get(views.href(s))).text() for s in views.SECTIONS}
    return asyncio.run(go())


def test_every_field_has_its_label_above_it(pages):
    seen = 0
    for name, html in pages.items():
        p = Fields()
        p.feed(html)
        assert p.bad == [], name
        assert len(p.ids) == len(set(p.ids)), name          # a label must point at one field only
        seen += p.seen
    assert seen > 60


def test_the_check_itself_finds_a_label_beside_a_field():
    p = Fields()
    p.feed('<div class="row"><span>EN</span><input type="text" id="a" name="a"></div>')
    assert p.bad == [("a", "no label above it in the same block")]


def test_styles_load_nothing_the_page_policy_blocks():
    assert "url(" not in views.CSS                          # img-src 'self': a data: picture would silently not show
