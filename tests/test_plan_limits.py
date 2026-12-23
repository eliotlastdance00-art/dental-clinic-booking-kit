"""Plan limits (#71): every listed feature is really checked, and the end of a plan is gentle."""
import asyncio
import io
import re
from datetime import date, datetime, timedelta

import pytest
from aiohttp import CookieJar
from aiohttp.test_utils import TestClient, TestServer

from bot.admin.auth import Auth
from bot.admin.store import SettingsStore
from bot.config import ROOT, load_clinic, resolve, validate
from bot.core import Engine, Incoming
from bot.core.plans import FEATURES, PLANNED, plan_state
from bot.plan_cli import main as cli
from bot.plan_file import PlanFile, PlanWatch
from bot.storage import Storage
from bot.web.server import AdminApp

OWNER = ("telegram", "900")
NOW = datetime(2029, 12, 1, 10, 0)
END = date(2030, 1, 31)


class Clock(Engine):
    at = NOW

    def now(self):
        return self.at


def make(tmp_path, package="standard", until=END):
    """A bot whose settings follow the plan file and the test's clock, as in the running program."""
    file = PlanFile(tmp_path / "plan.json")
    file.set(package, now=NOW, until=until)
    raw = {**load_clinic(), "owner_language": "en"}

    def config(day):
        c = resolve(file.apply(raw, day))
        validate(c)
        return c
    e = Clock(config(NOW.date()), Storage(":memory:"), owners=[OWNER])
    watch = PlanWatch(file, lambda: e.reload(config(e.at.date())), today=lambda: e.at.date())
    return e, file, watch


def at(e, watch, day, hour=10):
    e.at = datetime(day.year, day.month, day.day, hour, 0)
    watch.check()
    return [o.reply.text for o in e.tick() if (o.channel, o.chat) == OWNER and "plan" in o.reply.text]


# ---------- every feature is checked ----------
def test_every_listed_feature_is_checked_somewhere():
    files = [*ROOT.glob("bot/**/*.py"), *ROOT.glob("site/js/**/*.js")]
    code = "\n".join(p.read_text(encoding="utf-8") for p in files)
    for f in FEATURES:
        checked = re.search(rf"""(\bhas|enabled|_in_plan)\([^)\n]*["']{f}["']|plan_gated = .*["']{f}["']""", code)
        assert bool(checked) != (f in PLANNED), f


# ---------- the end of a plan ----------
@pytest.mark.parametrize("day, state", [(END, "active"), (END + timedelta(1), "grace"), (END + timedelta(7), "grace"), (END + timedelta(8), "ended")])
def test_state_by_day(day, state):
    assert plan_state(END, day) == state and plan_state(None, day) == "active"


def test_the_whole_life_of_a_plan(tmp_path):
    e, file, watch = make(tmp_path)
    seen = {}
    day = END - timedelta(days=20)
    while day <= END + timedelta(days=20):
        for text in at(e, watch, day) + at(e, watch, day, 15):
            seen[(day - END).days] = text
        assert e.has("waitlist") == (day <= END + timedelta(days=7)) and e.has("web_chat")
        day += timedelta(days=1)
    assert sorted(seen) == [-14, -7, -1, 1, 8]                                 # each step exactly once
    assert "Days left: 7" in seen[-7] and "31.01.2030" in seen[-7]
    assert "until 07.02.2030" in seen[1] and "only the Basic features" in seen[8]
    file.extend(1, now=e.at)                                                    # paid again
    assert at(e, watch, e.at.date()) == [] and e.has("waitlist")
    assert "Days left: 14" in at(e, watch, date(2030, 3, 6))[0]                 # the new last day is 20.03: told again


def test_after_a_silence_only_the_newest_message_is_sent(tmp_path):
    e, _, watch = make(tmp_path)
    texts = at(e, watch, END + timedelta(days=3))
    assert len(texts) == 1 and "ended on 31.01.2030" in texts[0]


def test_no_plan_messages_at_night_or_without_an_end(tmp_path):
    e, file, watch = make(tmp_path)
    assert at(e, watch, END, 3) == [] and at(e, watch, END, 22) == [] and len(at(e, watch, END, 9)) == 1
    file.set("standard", now=NOW, endless=True)
    assert at(e, watch, END + timedelta(days=60)) == [] and e.has("waitlist")


def test_booking_and_reminders_work_after_the_end(tmp_path):
    e, _, watch = make(tmp_path)
    late = END + timedelta(days=30)
    at(e, watch, late)
    assert e.c["package"] == "basic"
    e.db.set_lang("telegram:5", "en")
    first = e.handle(Incoming("telegram", "5", "5", action=f"book_svc:{e.c['services'][0]['id']}"))
    assert any(b.action.startswith("early:") for row in first.replies[0].buttons for b in row)
    start = e.at + timedelta(hours=2)
    e.db.book(user_key="telegram:5", channel="telegram", chat_key="5", lang="en", service_id=e.c["services"][0]["id"], start=start,
              end=start + timedelta(minutes=30), name="Ann", phone="+1", now=e.at - timedelta(days=2))
    assert [o for o in e.tick() if o.chat == "5"]


def test_ended_plan_keeps_only_the_off_switches(tmp_path):
    file = PlanFile(tmp_path / "plan.json")
    file.set("standard", now=NOW, until=END, features={"instagram": True, "symptom_helper": False})
    c = resolve(file.apply(load_clinic(), END + timedelta(days=8)))
    assert not c["features"]["instagram"] and not c["features"]["symptom_helper"] and c["features"]["export"]


def test_the_command_tells_the_state(tmp_path, capsys):
    file = PlanFile(tmp_path / "plan.json")
    file.set("standard", now=NOW, until=END)
    for days, text in ((3, "everything stays on until 2030-02-07"), (8, "only Basic is on")):
        cli(["show"], file=file, clinic=load_clinic(), now=datetime(2030, 1, 31) + timedelta(days=days))
        assert text in capsys.readouterr().out


# ---------- ad links and video ----------
def panel(tmp_path, package, work):
    store, auth = SettingsStore(path=tmp_path / "doctor.json"), Auth()
    raw = store.load_raw()
    raw["campaigns"] = [{"code": "insta", "name": "Instagram"}]
    raw["owner_language"] = "en"
    store.save(raw)
    store.plan.set(package, now=NOW, endless=True)

    async def go():
        app = AdminApp(store, auth, site_dir=tmp_path, uploads_dir=tmp_path / "u").app()
        async with TestClient(TestServer(app), cookie_jar=CookieJar(unsafe=True)) as c:
            await c.get(f"/admin/login?t={auth.new_link_token()}", allow_redirects=False)
            csrf = re.search(r'name="csrf" value="([^"]+)"', await (await c.get("/admin/profile")).text()).group(1)

            async def post(path, **data):
                r = await c.post(path, data={"csrf": csrf, **data}, allow_redirects=False)
                return r.status
            return await work(c, post)
    return asyncio.run(go()), store


@pytest.mark.parametrize("package, allowed", [("basic", False), ("standard", True)])
def test_new_ad_links_and_video_need_the_plan(tmp_path, package, allowed):
    async def work(c, post):
        page = await (await c.get("/admin/campaigns")).text()
        media = await (await c.get("/admin/media")).text()
        mp4 = b"\x00\x00\x00\x18ftypmp42" + b"\x00" * 64
        return page, media, await post("/admin/campaigns", code="flyer", name="Flyer"), await post("/admin/media/video", file=io.BytesIO(mp4))
    (page, media, added, video), store = panel(tmp_path, package, work)
    assert "?c=insta" in page and ('name="code"' in page) == allowed and ("does not include ad links" in page) != allowed
    assert ('action="/admin/media/video"' in media) == allowed and 'action="/admin/media/photo"' in media
    assert video in ((303,) if allowed else (403,))
    assert added == (303 if allowed else 403) and len(store.load_raw()["campaigns"]) == (2 if allowed else 1)


def test_basic_can_remove_an_ad_link_and_cannot_upload_a_video(tmp_path):
    async def work(c, post):
        return await post("/admin/media/video", file=io.BytesIO(b"x")), await post("/admin/campaigns", remove="insta")
    (video, removed), store = panel(tmp_path, "basic", work)
    assert video == 403 and removed == 303 and store.load_raw()["campaigns"] == []


def test_published_ad_links_keep_working_on_basic():
    c = resolve({**load_clinic(), "package": "basic", "features": {}, "campaigns": [{"code": "insta", "name": "Instagram"}]})
    e = Clock(c, Storage(":memory:"), owners=[OWNER])
    e.handle(Incoming("telegram", "5", "5", text="/start c-insta", lang_hint="en"))
    assert e.db.campaign_of("telegram:5") == "insta"


@pytest.mark.parametrize("in_plan", [True, False])
def test_overview_shows_ad_results_only_with_the_plan(in_plan):
    from bot.web import views
    from bot.web.overview import overview
    c = load_clinic()
    data = overview(Storage(":memory:"), {**c, "campaigns": [{"code": "insta", "name": "Instagram"}]}, NOW, "en")
    html = views.dashboard(lambda k, **kw: k, data, plan="basic", health=None, versions=0, csrf="x", now=NOW,
                           weekdays=["Mo", "Tu", "We", "Th", "Fr", "Sa", "Su"], ads_in_plan=in_plan)
    assert ("ads_not_in_plan" in html) != in_plan and ("Instagram" in html) == in_plan
