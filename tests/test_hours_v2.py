"""Admin v2.5 (issue #55): 24-hour times, closed days, a break per day and the doctor's days off."""
import asyncio
import json
import re
from datetime import date, datetime

import pytest
from aiohttp import CookieJar
from aiohttp.test_utils import TestClient, TestServer

from bot.admin.auth import Auth
from bot.admin.forms import SimpleForm, apply_hours, hm
from bot.admin.store import SettingsStore
from bot.config import ROOT, ConfigError, public_clinic, resolve, validate
from bot.core import Engine
from bot.holidays import closed_days, holiday_on
from bot.slots import bookable_days, breaks_for, candidate_starts, free_times
from bot.storage import Storage
from bot.web import views
from bot.web.server import AdminApp

TEMPLATE = json.loads((ROOT / "config" / "clinic.json").read_text(encoding="utf-8"))
MON, TUE, SAT = date(2030, 1, 7), date(2030, 1, 8), date(2030, 1, 12)
WEEK = ["mon", "tue", "wed", "thu", "fri", "sat"]


def clinic(**over):
    c = resolve(json.loads(json.dumps(TEMPLATE)))
    c.update(over)
    validate(c)
    return c


def hours_form(**extra):
    data = {f"{d}_open": "09:00" for d in WEEK} | {f"{d}_close": "18:00" for d in WEEK} | {"sun_closed": "on"}
    data.update(extra)
    return SimpleForm(data)


# ---------- 24-hour times ----------
@pytest.mark.parametrize("typed,stored", [("09:00", "09:00"), ("9:00", "09:00"), ("0900", "09:00"), ("9.30", "09:30"), ("930", "09:30"),
                                          (" 18:45 ", "18:45"), ("23:59", "23:59"), ("", "")])
def test_times_are_read_as_24_hours(typed, stored):
    assert hm(typed) == stored


@pytest.mark.parametrize("typed", ["24:00", "12:60", "9 AM", "09:00 PM", "9", "12345", "ab:cd", "09:000"])
def test_bad_times_are_refused(typed):
    assert hm(typed) is None


def test_form_saves_normalised_times_and_refuses_am_pm():
    raw, errors = apply_hours(TEMPLATE, hours_form(mon_open="9:00", mon_close="1800", break_same="on", break_start="13.00", break_end="14:00"))
    assert not errors and raw["hours"]["mon"] == ["09:00", "18:00"] and raw["breaks"] == [["13:00", "14:00"]]
    _, errors = apply_hours(TEMPLATE, hours_form(tue_open="9:00 AM", break_same="on"))
    assert errors == {"tue_open": "time"}


def test_time_fields_are_text_fields_with_a_24_hour_pattern():
    get = lambda n, d="": {"mon_open": "09:00", "break_same": "on"}.get(n, d)  # noqa: E731
    html = views.hours(lambda k: k, ["Mo", "Tu", "We", "Th", "Fr", "Sa", "Su"], get, {}, "x")
    assert 'type="time"' not in html
    inputs = re.findall(r'<input type="text" class="hm" name="(\w+)"[^>]*pattern="([^"]+)"', html)
    assert len(inputs) == 7 * 4 + 2                     # open, close, break from, break to per day + the shared break
    pattern = re.compile(f"^(?:{inputs[0][1]})$")       # the browser's own check accepts what the server accepts
    assert all(pattern.match(x) for x in ["09:00", "9:00", "0900", "9.30"]) and not pattern.match("9 AM")


def test_closed_day_hides_its_times_with_css_only():
    get = lambda n, d="": {"sun_closed": "on"}.get(n, d)  # noqa: E731
    html = views.hours(lambda k: k, ["Mo", "Tu", "We", "Th", "Fr", "Sa", "Su"], get, {}, "x")
    assert '<input type="checkbox" name="sun_closed" checked>' in html
    css = views.CSS
    assert ".hday:has(.hclosed input:checked) .hday__times{display:none}" in css
    assert "form:has(#break_same:checked) .hbreak{display:none}" in css


# ---------- breaks ----------
def test_same_break_for_all_days_is_the_simple_case():
    raw, errors = apply_hours({**TEMPLATE, "breaks_by_day": {"mon": []}}, hours_form(break_same="on", break_start="13:00", break_end="14:00"))
    assert not errors and raw["breaks"] == [["13:00", "14:00"]] and "breaks_by_day" not in raw
    raw, _ = apply_hours(TEMPLATE, hours_form(break_same="on"))
    assert raw["breaks"] == []                            # both empty: no break


def test_break_per_day():
    raw, errors = apply_hours(TEMPLATE, hours_form(mon_break_start="13:00", mon_break_end="14:00", sat_break_start="11:00",
                                                   sat_break_end="11:30", sun_break_start="12:00", sun_break_end="13:00"))
    assert not errors and raw["breaks"] == []
    assert raw["breaks_by_day"]["mon"] == [["13:00", "14:00"]] and raw["breaks_by_day"]["tue"] == []
    assert raw["breaks_by_day"]["sat"] == [["11:00", "11:30"]] and raw["breaks_by_day"]["sun"] == []   # closed: ignored
    validate(resolve(raw))


def test_break_errors():
    _, errors = apply_hours(TEMPLATE, hours_form(mon_break_start="14:00", mon_break_end="13:00", tue_break_start="07:00",
                                                 tue_break_end="08:00", wed_break_start="13:00"))
    assert errors == {"mon_break_start": "break_order", "tue_break_start": "break_outside", "wed_break_start": "time"}


def test_per_day_break_affects_slots():
    c = clinic(breaks=[], breaks_by_day={"mon": [["13:00", "14:00"]], "tue": [], "sat": [["11:00", "11:30"]]})
    mon = [t.strftime("%H:%M") for t in candidate_starts(c, MON, 30)]
    tue = [t.strftime("%H:%M") for t in candidate_starts(c, TUE, 30)]
    sat = [t.strftime("%H:%M") for t in candidate_starts(c, SAT, 30)]
    assert "13:00" not in mon and "13:30" not in mon and "12:30" in mon
    assert "13:00" in tue and "13:30" in tue
    assert "11:00" not in sat and "13:30" in sat
    assert breaks_for(c, date(2030, 1, 9)) == []          # a day missing from breaks_by_day falls back to "breaks" (empty here)


def test_old_config_with_one_break_still_loads_and_works():
    c = clinic()                                          # the template has "breaks" and no breaks_by_day
    assert "breaks_by_day" not in c and c["breaks"]
    for day in (MON, TUE):
        assert breaks_for(c, day) == c["breaks"]
        starts = [t.strftime("%H:%M") for t in candidate_starts(c, day, 30)]
        assert c["breaks"][0][0] not in starts
    store_values = AdminApp.__new__(AdminApp)._values("hours", TEMPLATE)        # the form opens with "same every day"
    assert store_values.get("break_same") == "on" and store_values.get("break_start") == c["breaks"][0][0]


def test_engine_is_open_follows_the_day_break():
    c = clinic(breaks=[], breaks_by_day={"mon": [["13:00", "14:00"]], "tue": []})
    e = Engine(c, Storage(":memory:"))
    assert not e.is_open(datetime(2030, 1, 7, 13, 30)) and e.is_open(datetime(2030, 1, 8, 13, 30))
    assert e.next_opening(datetime(2030, 1, 7, 13, 30)) == datetime(2030, 1, 7, 14, 0)


@pytest.mark.parametrize("bad", [{"breaks_by_day": {"monday": []}}, {"breaks_by_day": {"mon": [["14:00", "13:00"]]}},
                                 {"breaks_by_day": {"mon": [["10:00", "10:30"]] * 4}}, {"breaks_by_day": []}])
def test_bad_breaks_by_day_are_refused(bad):
    with pytest.raises(ConfigError):
        clinic(**bad)


# ---------- days off ----------
def test_day_off_removes_slots_and_bookable_days():
    c = clinic(days_off=[{"from": "2030-01-08", "to": "2030-01-09", "note": "Conference"}, {"from": "2030-01-11"}])
    assert candidate_starts(c, TUE, 30) == [] and candidate_starts(c, MON, 30)
    assert free_times(c, date(2030, 1, 9), "consult", lambda d: [], lambda d: False, datetime(2030, 1, 7, 8, 0)) == []
    days = bookable_days(c, MON)
    assert date(2030, 1, 8) not in days and date(2030, 1, 9) not in days and date(2030, 1, 10) in days
    assert date(2030, 1, 11) not in days and SAT in days
    assert holiday_on(c, TUE) == {"id": "day_off", "name": None, "off": True, "note": "Conference"}


def test_day_off_is_never_moved_and_a_holiday_keeps_its_name():
    c = clinic(days_off=[{"from": "2030-01-05", "to": "2030-01-06"}])       # Saturday-Sunday off
    assert date(2030, 1, 7) not in closed_days(c, 2030)                      # no Sunday transfer for the doctor's own days
    holidays = closed_days(clinic(), 2030)
    some = next(iter(holidays))
    c = clinic(days_off=[{"from": some.isoformat()}])
    assert closed_days(c, 2030)[some] == holidays[some]


def test_days_off_across_new_year():
    c = clinic(days_off=[{"from": "2029-12-30", "to": "2030-01-02"}])
    assert {d for d, v in closed_days(c, 2029).items() if v.get("off")} == {date(2029, 12, 30), date(2029, 12, 31)}
    assert {date(2030, 1, 1), date(2030, 1, 2)} <= set(closed_days(c, 2030))


def test_days_off_form_add_remove_and_check():
    form = hours_form(break_same="on", off_from=["2030-02-03", "2030-01-10", "2030-03-01", ""], off_to=["2030-02-05", "", "", ""],
                      off_note=["Vacation", "", "Old", ""], off_remove=["2"])
    raw, errors = apply_hours(TEMPLATE, form)
    assert not errors
    assert raw["days_off"] == [{"from": "2030-01-10"}, {"from": "2030-02-03", "to": "2030-02-05", "note": "Vacation"}]
    _, errors = apply_hours(TEMPLATE, hours_form(break_same="on", off_from=["2030-02-05", "x", "2030-01-01"], off_to=["2030-02-01", "", ""],
                                                  off_note=["", "", "n" * 81]))
    assert errors == {"off_0": "date_order", "off_1": "date", "off_2": "too_long"}


@pytest.mark.parametrize("bad", [[{"to": "2030-01-01"}], [{"from": "2030-02-01", "to": "2030-01-01"}], [{"from": "2030-01-01", "note": 5}],
                                 [{"from": "2030-01-01", "to": "2031-06-01"}], [{"from": "x"}]])
def test_bad_days_off_are_refused(bad):
    with pytest.raises(ConfigError):
        clinic(days_off=bad)


def test_the_website_gets_the_dates_but_not_the_note():
    c = clinic(days_off=[{"from": "2030-01-08", "note": "Surgery"}])
    assert public_clinic(c)["days_off"] == [{"from": "2030-01-08"}] and c["days_off"][0]["note"] == "Surgery"


# ---------- page ----------
def test_hours_page_round_trip(tmp_path):
    site = tmp_path / "site"
    site.mkdir()
    (site / "index.html").write_text("x", encoding="utf-8")
    store, auth = SettingsStore(path=tmp_path / "doctor.json"), Auth()
    app = AdminApp(store, auth, site_dir=site, uploads_dir=tmp_path / "u").app()
    data = {f"{d}_open": "9:00" for d in WEEK} | {f"{d}_close": "18:00" for d in WEEK} | {"sun_closed": "on", "sat_close": "14:00"}
    data |= {"mon_break_start": "13:00", "mon_break_end": "14:00", "off_from": "2030-01-08", "off_to": "2030-01-09", "off_note": "Congress"}

    async def go():
        async with TestClient(TestServer(app), cookie_jar=CookieJar(unsafe=True)) as c:
            await c.get(f"/admin/login?t={auth.new_link_token()}", allow_redirects=False)
            page = await (await c.get("/admin/hours")).text()
            csrf = re.search(r'name="csrf" value="([^"]+)"', page).group(1)
            r = await c.post("/admin/hours", data={**data, "csrf": csrf}, allow_redirects=False)
            again = await (await c.get("/admin/hours")).text()
            bad = await c.post("/admin/hours", data={**data, "csrf": csrf, "tue_open": "9 AM"})
            return page, r.status, again, bad.status, await bad.text()
    page, status, again, bad_status, bad = asyncio.run(go())
    assert 'id="break_same" name="break_same" checked' in page          # the template's one break: "same every day"
    assert status == 303
    saved = store.load_raw()
    assert saved["hours"]["mon"] == ["09:00", "18:00"] and saved["breaks_by_day"]["mon"] == [["13:00", "14:00"]]
    assert saved["days_off"] == [{"from": "2030-01-08", "to": "2030-01-09", "note": "Congress"}]
    assert 'id="break_same" name="break_same">' in again and 'value="Congress"' in again and 'name="mon_break_start" id="mon_break_start" value="13:00"' in again
    assert bad_status == 400 and "Use HH:MM" in bad and 'value="9 AM"' in bad                # what was typed stays in the form
