"""README pictures (#31): the setup page used for setup.png, the demo data they show, and the files the README uses."""
import asyncio
import importlib.util
import json
import re
from pathlib import Path

from aiohttp.test_utils import TestClient, TestServer

ROOT = Path(__file__).resolve().parent.parent
TOKEN = "123456789:" + "A" * 35


def _setup_demo():
    spec = importlib.util.spec_from_file_location("setup_demo", ROOT / "scripts" / "setup_demo.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_setup_demo_shows_an_empty_form_and_never_saves_a_token(tmp_path):
    app, setup = _setup_demo().demo_app(tmp_path)

    async def scenario():
        async with TestClient(TestServer(app)) as c:
            r = await c.get(f"/setup?code={setup.code}")
            html = await r.text()
            assert r.status == 200
            assert re.search(r'<input type="text" id="token" name="token"[^>]*value=""', html)   # nothing in the token field
            assert "t.me/" not in html
            r = await c.post("/setup", data={"code": setup.code, "token": TOKEN})
            assert r.status == 400                                   # no Telegram call: every token is turned down
    asyncio.run(scenario())
    assert not (tmp_path / "secrets.json").exists() or "telegram_token" not in json.loads((tmp_path / "secrets.json").read_text())
    assert setup.link("http://127.0.0.1:8098").startswith("http://127.0.0.1:8098/setup?code=")


def test_the_demo_config_in_the_pictures_has_no_real_contact():
    clinic = json.loads((ROOT / "config" / "clinic.json").read_text(encoding="utf-8"))
    assert clinic["demo"] is True
    assert set(re.sub(r"\D", "", clinic["phone"])) <= {"0"}          # the placeholder number
    assert not clinic.get("telegram_bot_username")


def test_every_readme_picture_exists_and_comes_from_the_script():
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    script = (ROOT / "scripts" / "docs_screenshots.mjs").read_text(encoding="utf-8")
    used = re.findall(r"docs/screenshots/([\w.-]+)", readme)
    assert used
    for name in used:
        assert (ROOT / "docs" / "screenshots" / name).is_file(), name
        assert f'"{name}"' in script, f"{name} is not made by scripts/docs_screenshots.mjs"


def test_a_helper_price_stays_on_one_line():
    # seen in mobile-helper.png: at 390 px a long service name squeezed "100 TMT" onto two lines
    css = (ROOT / "site" / "css" / "organisms.css").read_text(encoding="utf-8")
    rule = re.search(r"\.helper__list li > span\s*\{([^}]*)\}", css)
    assert rule and "white-space: nowrap" in rule.group(1) and "flex: none" in rule.group(1)
