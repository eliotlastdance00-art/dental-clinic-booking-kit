"""Ad links (issue #37): one campaign code from the link, through Telegram or the website chat, to the booking, the
request, the statistics and the CSV export. Unknown or malformed codes are ignored and never break /start."""
import asyncio
import copy
import csv
import io
import re
from datetime import datetime, timedelta

import pytest
from aiohttp import CookieJar
from aiohttp.test_utils import TestClient, TestServer

from bot.admin.auth import Auth
from bot.admin.forms import SimpleForm, apply_campaigns
from bot.admin.store import SettingsStore
from bot.channels import Dispatcher
from bot.channels.webchat import WebChatChannel, hash_token
from bot.config import ConfigError, load_clinic, public_clinic, resolve, validate
from bot.core import Engine, Incoming
from bot.storage import Storage
from bot.web.server import AdminApp

OWNER = ("telegram", "900")
CAMPS = [{"code": "insta1", "name": "Instagram, spring", "service": "consult"}, {"code": "flyer", "name": "Flyers"}]
TG_START = re.compile(r"^[A-Za-z0-9_-]{1,64}$")     # Telegram's rule for the start parameter (core.telegram.org/bots/features)


class Clock(Engine):
    at = datetime(2030, 1, 7, 9, 0)    # Monday

    def now(self):
        return self.at


def clinic(plan="pro", camps=CAMPS):
    raw = copy.deepcopy(load_clinic())
    raw.pop("features", None)
    raw["plan"] = plan
    raw["campaigns"] = copy.deepcopy(camps)
    c = resolve(raw)
    validate(c)
    return c


def engine():
    return Clock(clinic(), Storage(":memory:"), owners=[OWNER])


def tg(e, user, **kw):
    return e.handle(Incoming("telegram", user, user, lang_hint="en", **kw))


def actions(turn, i=0):
    return [b.action for row in turn.replies[i].buttons for b in row]


def finish(e, user, at="2030-01-08T10:00"):
    tg(e, user, action=f"early:{at}")
    tg(e, user, text="Ann")
    tg(e, user, text="+000 000 0000")
    return tg(e, user, action="confirm")


# ---------- one code from the link to the report ----------
def test_one_code_from_the_ad_link_to_the_booking_and_the_report():
    e = engine()
    turn = tg(e, "5", text="/start c-insta1")                    # the ad link opens its service straight away
    assert any(a.startswith("early:") for a in actions(turn))
    assert "booked" in finish(e, "5").replies[0].text
    [row] = e.db.all_appointments()
    assert row["campaign"] == "insta1"
    tg(e, "6", text="/start book_consult-c-flyer")              # with the usual book link
    finish(e, "6", "2030-01-08T11:00")
    tg(e, "7", text="/start c-flyer")                           # came, never booked
    tg(e, "8", text="/start")                                   # no ad
    tg(e, "8", action="svc:consult")
    finish(e, "8", "2030-01-08T12:00")
    stats = tg(e, "900", text="/stats").replies[0].text
    assert "Instagram, spring [insta1]: 1 · 1 · 0" in stats and "Flyers [flyer]: 2 · 1 · 0" in stats
    e.at = datetime(2030, 1, 9, 9, 0)                           # the visits have happened
    stats = tg(e, "900", text="/stats").replies[0].text
    assert "Instagram, spring [insta1]: 1 · 1 · 1" in stats
    _, data = tg(e, "900", text="/export").replies[0].file
    rows = list(csv.DictReader(io.StringIO(data.decode("utf-8-sig"))))
    assert sorted(r["campaign"] for r in rows) == ["", "flyer", "insta1"]


def test_the_first_code_is_kept():
    e = engine()
    tg(e, "5", text="/start c-flyer")
    tg(e, "5", text="/start c-insta1")
    finish(e, "5")
    assert e.db.all_appointments()[0]["campaign"] == "flyer"


def test_the_code_is_saved_with_questions_and_unfinished_bookings():
    e = engine()
    tg(e, "5", text="/start c-flyer")
    tg(e, "5", text="Do you treat adults?")
    tg(e, "5", action="askq")
    tg(e, "5", text="+000 000 0000")
    tg(e, "6", text="/start c-insta1")                          # starts booking consult, then leaves at the phone step
    tg(e, "6", action="early:2030-01-08T10:00")
    tg(e, "6", text="Ann")
    e.at += timedelta(hours=2)
    e.tick()
    assert {r["kind"]: r["campaign"] for r in e.db.open_requests()} == {"question": "flyer", "unfinished": "insta1"}


@pytest.mark.parametrize("arg", ["c-nope", "c-", "-c-", "c-INSTA1", "c-insta1!", "book_consult-c-", "book_consult-c-nope",
                                 "book_nope-c-insta1", "x" * 300, "c-" + "a" * 200, "book-c-"])
def test_unknown_or_malformed_codes_are_ignored(arg):
    e = engine()
    turn = tg(e, "5", text=f"/start {arg}")
    assert turn.replies and e.db.campaign_of("telegram:5") is None


def test_book_links_still_work_with_and_without_a_code():
    e = engine()
    assert any(a.startswith("early:") for a in actions(tg(e, "5", text="/start book_consult")))
    assert any(a.startswith("svc:") for a in actions(tg(e, "6", text="/start book-c-flyer")))      # service list
    assert e.db.campaign_of("telegram:6") == "flyer"


def test_a_service_id_with_c_in_it_is_not_taken_for_a_code():
    c = copy.deepcopy(load_clinic())
    c["services"].append({**copy.deepcopy(c["services"][0]), "id": "x-c-ray"})
    c["campaigns"] = [{"code": "ray", "name": "Not this"}]
    validate(c)
    e = Clock(c, Storage(":memory:"), owners=[OWNER])
    turn = tg(e, "5", text="/start book_x-c-ray")
    assert any(a.startswith("early:") for a in actions(turn)) and e.db.campaign_of("telegram:5") is None


def test_the_doctor_is_not_counted():
    e = engine()
    tg(e, "900", text="/start c-flyer")
    assert e.db.campaign_of("telegram:900") is None


def test_every_link_fits_telegram():
    longest = "s" * 24                                          # the longest service id the config allows
    for start in [f"book_{longest}-c-{'a' * 16}", "c-" + "z" * 16, "book-c-ab"]:
        assert TG_START.match(start)


# ---------- website chat ----------
class Doctor:
    name = "telegram"

    async def send(self, out):
        pass


def test_website_chat_keeps_the_code_through_to_the_booking():
    e = engine()
    d = Dispatcher()
    d.add(Doctor())
    chat = WebChatChannel(e, d)
    run = lambda body, token=None: asyncio.run(chat.handle(token, body, "10.0.0.1"))
    token = run({"text": "/start book_consult", "lang": "en", "campaign": "insta1"}).token
    run({"action": "early:2030-01-08T10:00", "campaign": "flyer"}, token)       # a later code does not replace it
    run({"text": "Ann"}, token)
    run({"text": "+000 000 0000"}, token)
    run({"action": "confirm"}, token)
    assert e.db.all_appointments()[0]["campaign"] == "insta1"
    for bad in ["INSTA1", "x", 5, None, "a" * 40, "<b>"]:
        other = run({"text": "/start", "lang": "en", "campaign": bad}).token
        assert e.db.campaign_of(f"webchat:{hash_token(other)}") is None


# ---------- config, site and admin ----------
@pytest.mark.parametrize("bad, msg", [([{"code": "A1", "name": "x"}], "2-16"), ([{"code": "ab", "name": ""}], "name"),
                                      ([{"code": "ab", "name": "x"}, {"code": "ab", "name": "y"}], "duplicate"),
                                      ([{"code": "ab", "name": "x", "service": "nope"}], "service"), ("ab", "list")])
def test_bad_campaigns_are_refused(bad, msg):
    c = copy.deepcopy(load_clinic())
    c["campaigns"] = bad
    with pytest.raises(ConfigError, match=msg):
        validate(c)


def test_the_public_site_gets_codes_but_not_the_doctors_names():
    pub = public_clinic(clinic())
    assert pub["campaigns"] == [{"code": "insta1", "service": "consult"}, {"code": "flyer"}]
    assert "Instagram" not in str(pub)


def test_admin_form_adds_and_removes():
    raw = copy.deepcopy(load_clinic())
    raw["campaigns"] = []
    new, errors = apply_campaigns(raw, SimpleForm({"code": "Insta1", "name": "  Instagram  spring ", "service": "consult"}), ["consult"])
    assert not errors and new["campaigns"] == [{"code": "insta1", "name": "Instagram spring", "service": "consult"}]
    _, errors = apply_campaigns(new, SimpleForm({"code": "insta1", "name": "Again"}), ["consult"])
    assert errors == {"code": "duplicate"}
    _, errors = apply_campaigns(new, SimpleForm({"code": "a b", "name": "", "service": "x"}), ["consult"])
    assert errors == {"code": "code", "name": "required", "service": "choice"}
    gone, errors = apply_campaigns(new, SimpleForm({"remove": "insta1"}), ["consult"])
    assert not errors and gone["campaigns"] == []


def test_admin_page_creates_a_link_to_copy(tmp_path):
    site = tmp_path / "site"
    site.mkdir()
    (site / "index.html").write_text("<h1>public</h1>", encoding="utf-8")
    store = SettingsStore(path=tmp_path / "doctor.json")
    raw = store.load_raw()
    raw["telegram_bot_username"] = "DemoClinicBot"
    store.save(raw)
    auth = Auth()
    app = AdminApp(store, auth, site_dir=site, uploads_dir=tmp_path / "u").app()

    async def go():
        async with TestClient(TestServer(app), cookie_jar=CookieJar(unsafe=True)) as client:
            await client.get(f"/admin/login?t={auth.new_link_token()}", allow_redirects=False)
            html = await (await client.get("/admin/campaigns")).text()
            csrf = re.search(r'name="csrf" value="([^"]+)"', html).group(1)
            r = await client.post("/admin/campaigns", data={"csrf": csrf, "code": "insta1", "name": "Instagram <spring>",
                                                             "service": "consult"}, allow_redirects=False)
            assert r.status == 303
            html = await (await client.get("/admin/campaigns", headers={"X-Forwarded-Proto": "https",
                                                                         "X-Forwarded-Host": "clinic.example"})).text()
            assert 'readonly>https://clinic.example/?c=insta1</textarea>' in html             # wraps: the whole link shows
            assert 'readonly>https://t.me/DemoClinicBot?start=book_consult-c-insta1</textarea>' in html
            assert "Instagram &lt;spring&gt;" in html and "<spring>" not in html
            r = await client.post("/admin/campaigns", data={"csrf": csrf, "remove": "insta1"}, allow_redirects=False)
            assert r.status == 303 and store.load_raw()["campaigns"] == []
            r = await client.post("/admin/campaigns", data={"csrf": csrf, "code": "BAD CODE", "name": "x"})
            assert r.status == 400
    asyncio.run(go())


def test_removing_a_service_keeps_its_ad_link_working():
    from bot.admin.forms import apply_services
    raw = copy.deepcopy(load_clinic())
    raw["campaigns"] = [{"code": "ret", "name": "Retainer ad", "service": "retainer"}, {"code": "flyer", "name": "Flyers"}]
    services = raw["services"]
    keep = [s for s in services if s["id"] != "retainer"]
    form = SimpleForm({"service_id": [s["id"] for s in services], "price": [str(s["price"]) for s in services],
                       "duration": [str(s["duration"]) for s in services],
                       **{f"name_{l}": [s["name"][l] for s in services] for l in raw["languages"]},
                       **{f"desc_{l}": ["" for _ in services] for l in raw["languages"]}, "remove": ["retainer"]})
    new, errors = apply_services(raw, services, form)
    assert not errors and len(new["services"]) == len(keep)
    assert new["campaigns"] == [{"code": "ret", "name": "Retainer ad"}, {"code": "flyer", "name": "Flyers"}]
    validate(resolve(new))                                               # the doctor's save is not refused
