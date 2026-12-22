"""Admin panel core: settings store, login links/sessions, forms, /admin command."""
import json
from datetime import datetime, timedelta

import pytest

from bot.admin.auth import Auth
from bot.admin.forms import (SimpleForm, apply_appearance, apply_contacts, apply_hours, apply_prices, apply_profile,
                             apply_services)
from bot.admin.store import SettingsStore
from bot.config import ROOT, ConfigError, load_clinic
from bot.core import Engine, Incoming
from bot.storage import Storage

TEMPLATE = json.loads((ROOT / "config" / "clinic.json").read_text(encoding="utf-8"))


@pytest.fixture
def store(tmp_path):
    saved = []
    return SettingsStore(path=tmp_path / "doctor.json", on_saved=saved.append), saved


# ---------- store ----------
def test_first_save_copies_template_then_history_and_undo(store):
    st, saved = store
    assert st.load_raw()["doctor"]["practising_since"] == 2013          # template until the first save
    raw = st.load_raw(); raw["phone"] = "+993 61 111111"
    st.save(raw, now=datetime(2030, 1, 1, 10))
    raw["phone"] = "+993 61 222222"
    st.save(raw, now=datetime(2030, 1, 1, 11))
    assert st.load_raw()["phone"] == "+993 61 222222" and len(st.versions()) == 2 and len(saved) == 2   # template + 1st
    st.undo()
    assert st.load_raw()["phone"] == "+993 61 111111" and saved[-1]["phone"] == "+993 61 111111"


def test_invalid_settings_are_never_written(store):
    st, saved = store
    st.save(st.load_raw())
    before = st.path.read_text(encoding="utf-8")
    raw = st.load_raw(); raw["hours"]["mon"] = ["18:00", "09:00"]
    with pytest.raises(ConfigError):
        st.save(raw)
    assert st.path.read_text(encoding="utf-8") == before and len(saved) == 1
    assert not list(st.path.parent.glob(".doctor-*"))                     # no temp files left behind


def test_history_is_capped(store):
    st, _ = store
    raw = st.load_raw()
    for i in range(25):
        st.save(raw, now=datetime(2030, 1, 1) + timedelta(seconds=i))
    assert len(st.versions()) == 20


def test_bot_reads_the_doctors_saved_settings(tmp_path, monkeypatch):
    st = SettingsStore(path=tmp_path / "doctor.json")
    raw = st.load_raw(); raw["phone"] = "+993 65 000001"
    st.save(raw)
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    monkeypatch.delenv("CLINIC_CONFIG", raising=False)
    assert load_clinic()["phone"] == "+993 65 000001"


# ---------- login ----------
def test_login_link_works_once_and_expires():
    now = [datetime(2030, 1, 1, 9, 0)]
    auth = Auth(clock=lambda: now[0])
    token = auth.new_link_token()
    sid = auth.redeem(token)
    assert sid and auth.session(sid) and auth.redeem(token) is None          # single use
    late = auth.new_link_token()
    now[0] += timedelta(minutes=16)
    assert auth.redeem(late) is None                                         # expired
    assert auth.session(sid)                                                 # session still valid (12 h)
    now[0] += timedelta(hours=12)
    assert auth.session(sid) is None


def test_csrf_and_logout():
    auth = Auth()
    sid = auth.redeem(auth.new_link_token())
    csrf = auth.session(sid).csrf
    assert auth.check_csrf(sid, csrf) and not auth.check_csrf(sid, "x" * len(csrf)) and not auth.check_csrf(None, csrf)
    auth.logout(sid)
    assert auth.session(sid) is None and auth.redeem("") is None and auth.redeem("a" * 500) is None


# ---------- forms ----------
LANGS = ["en", "ru", "tk"]


def tri(prefix, en, ru=None, tk=None):
    return {f"{prefix}_en": en, f"{prefix}_ru": ru or en, f"{prefix}_tk": tk or en}


def test_profile_form():
    form = SimpleForm({**tri("name", "Dr. A"), **tri("title", ""), **tri("bio", "Hello"), "since": "2010",
                       "edu_year": ["2015", "", "1800"], **{f"edu_text_{l}": ["Degree", "", "Old"] for l in LANGS}})
    raw, errors = apply_profile(TEMPLATE, form)
    assert errors == {"edu_year_2": "year"}
    assert raw["doctor"]["name"]["ru"] == "Dr. A" and "title" not in raw["doctor"] and raw["doctor"]["practising_since"] == 2010
    assert raw["doctor"]["education"] == [{"year": 2015, "text": {"en": "Degree", "ru": "Degree", "tk": "Degree"}}]
    raw, errors = apply_profile(TEMPLATE, SimpleForm({"name_en": "Only English", "since": "abc"}))   # #52: main language only
    assert errors == {"since": "year"} and raw["doctor"]["name"] == {"en": "Only English", "ru": "", "tk": ""}
    _, errors = apply_profile(TEMPLATE, SimpleForm({"name_ru": "Только русский"}))
    assert errors == {"name_en": "main_required"}


def test_contacts_form_checks_phone_url_and_bot():
    form = SimpleForm({"phone": "call me", **tri("address", "Street 1"), "map_url": "http://maps", "telegram_bot_username": "@a"})
    _, errors = apply_contacts(TEMPLATE, form)
    assert errors == {"phone": "phone", "map_url": "https", "telegram_bot_username": "bot"}
    raw, errors = apply_contacts(TEMPLATE, SimpleForm({"phone": "+993 61 123456", **tri("address", "Street 1"),
                                                       "map_url": "https://maps.example/x", "telegram_bot_username": "@KarayevaBot"}))
    assert not errors and raw["telegram_bot_username"] == "KarayevaBot"


def test_hours_form():
    data = {f"{d}_open": "09:00" for d in ["mon", "tue", "wed", "thu", "fri", "sat"]}
    data.update({f"{d}_close": "17:00" for d in ["mon", "tue", "wed", "thu", "fri", "sat"]})
    data.update(sun_closed="on", break_start="", break_end="")
    raw, errors = apply_hours(TEMPLATE, SimpleForm(data))
    assert not errors and raw["hours"]["sun"] is None and raw["breaks"] == []
    data["mon_open"] = "18:00"
    _, errors = apply_hours(TEMPLATE, SimpleForm(data))
    assert errors == {"mon_open": "order"}


def test_services_form_edit_remove_reset_and_save(store):
    st, _ = store
    services = load_clinic()["services"]
    ids = [s["id"] for s in services]
    form = SimpleForm({"service_id": ids, "price": [str(s["price"]) for s in services], "duration": [str(s["duration"]) for s in services],
                       **{f"name_{l}": [s["name"][l] for s in services] for l in LANGS},
                       **{f"desc_{l}": ["" for _ in services] for l in LANGS}, "remove": ["retainer"]})
    form.data["price"][0] = "120,5"
    raw, errors = apply_services(TEMPLATE, services, form)
    assert not errors and raw["services"][0]["price"] == 120.5 and "retainer" not in [s["id"] for s in raw["services"]]
    assert raw["services"][0]["description"]["en"] == services[0]["description"]["en"]     # kept when left empty
    st.save(raw)                                                                            # passes full validation
    form.data["duration"][1] = "7"
    _, errors = apply_services(TEMPLATE, services, form)
    assert errors == {"duration_1": "duration"}
    raw, _ = apply_services({**TEMPLATE, "services": services}, services, SimpleForm({"reset": "1"}))
    assert "services" not in raw


def test_changing_specialty_brings_its_defaults(store):
    st, _ = store
    raw, errors = apply_appearance(TEMPLATE, SimpleForm({"specialty": "pediatric", "languages": ["tk", "ru"], "default_language": "tk"}), LANGS)
    assert not errors and raw["specialty"] == "pediatric" and raw["languages"] == ["tk", "ru"] and raw["owner_language"] == "tk"
    c = st.save(raw)
    assert c["theme"] == "playful" and c["doctor"]["title"]["en"] == "Pediatric dentist" and c["services"][0]["id"] == "first_visit"
    raw2, errors = apply_appearance(TEMPLATE, SimpleForm({"specialty": "orthodontist", "languages": ["en", "tk"], "owner_language": "tk"}), LANGS)
    assert not errors and raw2["owner_language"] == "tk"                  # the doctor reads the panel in Turkmen
    _, errors = apply_appearance(TEMPLATE, SimpleForm({"specialty": "orthodontist", "languages": ["en"], "owner_language": "tk"}), LANGS)
    assert errors == {"owner_language": "choice"}
    _, errors = apply_appearance(TEMPLATE, SimpleForm({"specialty": "astronaut", "theme": "neon", "languages": []}), LANGS)
    assert errors == {"specialty": "choice", "theme": "choice", "languages": "required"}


def test_prices_form():
    raw, errors = apply_prices(TEMPLATE, SimpleForm({"rate_USD": "19,5", "rate_EUR": "0"}))
    assert errors == {"rate_EUR": "rate"} and raw["currency"]["rates"]["USD"] == 19.5


# ---------- /admin in the bot ----------
def test_admin_command_sends_a_one_time_link_to_the_doctor_only():
    clinic = load_clinic()
    links = []
    e = Engine(clinic, Storage(":memory:"), owners=[("telegram", "900")], admin_link=lambda: links.append(1) or "https://x.example/admin/login?t=abc")
    turn = e.handle(Incoming("telegram", "900", "900", text="/admin"))
    assert turn.replies[0].buttons[0][0].url.startswith("https://x.example/admin/login") and links == [1]
    assert "only for the doctor" in e.handle(Incoming("telegram", "5", "5", text="/admin")).replies[0].text and links == [1]
    off = Engine(clinic, Storage(":memory:"), owners=[("telegram", "900")])
    assert "not set up" in off.handle(Incoming("telegram", "900", "900", text="/admin")).replies[0].text


def test_engine_reload_uses_new_settings():
    clinic = load_clinic()
    e = Engine(clinic, Storage(":memory:"))
    other = {**clinic, "services": clinic["services"][:1]}
    e.reload(other)
    assert list(e.services) == [clinic["services"][0]["id"]]
