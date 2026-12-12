"""Holidays: fixed, Hijri-based (Oraza / Gurban), Sunday transfer, update script merge."""
import copy
from datetime import date

import pytest

from bot.config import ConfigError, load_clinic, validate
from bot.holidays import closed_days, holiday_on, merge_dated, movable_dates, upcoming
from bot.slots import bookable_days, is_holiday

CLINIC = load_clinic()

# Official Turkmen dates (presidential decrees) and what the Umm al-Qura calendar gives for them.
OFFICIAL = {(1, 10, 1444): date(2023, 4, 21), (10, 12, 1444): date(2023, 6, 28),
            (1, 10, 1445): date(2024, 4, 10), (10, 12, 1445): date(2024, 6, 16),
            (1, 10, 1446): date(2025, 3, 30), (10, 12, 1446): date(2025, 6, 6),
            (1, 10, 1447): date(2026, 3, 20), (10, 12, 1447): date(2026, 5, 27)}


def fake_hijri(d, m, y):
    if (d, m, y) in OFFICIAL:
        return OFFICIAL[(d, m, y)]
    # far-away years are irrelevant for the tests; return a date outside the range
    return date(1900, 1, 1)


def clinic_with(**kw):
    c = copy.deepcopy(CLINIC)
    c.update(kw)
    return c


def test_movable_dates_expand_days_and_match_decrees():
    got = movable_dates(CLINIC["movable_holidays"], range(2024, 2026), fake_hijri)
    dates = [(h["date"], h["id"]) for h in got]
    assert ("2024-04-10", "oraza") in dates and ("2025-03-30", "oraza") in dates
    # Gurban is three days in Turkmenistan
    assert [d for d, i in dates if i == "gurban" and d.startswith("2025")] == ["2025-06-06", "2025-06-07", "2025-06-08"]
    assert all(h["source"] == "hijri" for h in got)


def test_sunday_transfer_matches_official_decrees():
    c = clinic_with(holidays_dated=movable_dates(CLINIC["movable_holidays"], range(2024, 2026), fake_hijri))
    # Gurban 2024: 16-18 June, 16 June is Sunday -> 19 June is a day off (decree of 14 June 2024)
    assert holiday_on(c, date(2024, 6, 19))["moved"] is True
    # Oraza 2025: 30 March is Sunday -> 31 March is a day off
    assert holiday_on(c, date(2025, 3, 31))["id"] == "oraza"
    # a holiday on a weekday is not moved: Oraza 2024 was Wednesday 10 April
    assert holiday_on(c, date(2024, 4, 11)) is None
    off = clinic_with(holidays_dated=c["holidays_dated"], holiday_sunday_transfer=False)
    assert holiday_on(off, date(2025, 3, 31)) is None


def test_transfer_skips_following_holidays():
    # Nowruz 21-22 March 2026 = Saturday-Sunday -> Monday 23 March off
    assert holiday_on(CLINIC, date(2026, 3, 23))["moved"] is True
    # Oraza 2026 (Friday 20 March) joins the Nowruz block, still only one moved day
    assert sum(1 for v in closed_days(CLINIC, 2026).values() if v.get("moved") and v["id"] in ("03-21", "oraza")) == 1


def test_bundled_config_has_oraza_and_gurban():
    assert is_holiday(CLINIC, date(2026, 3, 20))     # Oraza 2026
    assert is_holiday(CLINIC, date(2026, 5, 29))     # Gurban day 3
    assert not is_holiday(CLINIC, date(2026, 5, 26))
    names = holiday_on(CLINIC, date(2026, 5, 27))["name"]
    assert names["tk"] == "Gurban baýramy" and names["ru"] == "Курбан байрам"


def test_old_string_holidays_still_work():
    c = clinic_with(holidays=["01-01"], holidays_dated=[], holiday_sunday_transfer=False)
    validate(c)
    assert is_holiday(c, date(2031, 1, 1)) and not is_holiday(c, date(2031, 3, 8))


def test_bot_does_not_offer_holidays():
    days = bookable_days(CLINIC, date(2026, 5, 25))
    assert date(2026, 5, 26) in days
    assert not ({date(2026, 5, 27), date(2026, 5, 28), date(2026, 5, 29)} & set(days))


def test_upcoming_closures_sorted():
    up = upcoming(CLINIC, date(2026, 3, 1), within_days=30)
    assert [d for d, _ in up] == [date(2026, 3, 8), date(2026, 3, 9), date(2026, 3, 20), date(2026, 3, 21),
                                  date(2026, 3, 22), date(2026, 3, 23)]


def test_manual_entries_win_over_generated():
    gen = movable_dates(CLINIC["movable_holidays"], range(2025, 2026), fake_hijri)
    manual = [{"date": "2025-03-31", "id": "oraza", "name": {"en": "Oraza"}}]   # decree moved it
    merged = merge_dated(manual, gen, {"oraza", "gurban"}, range(2025, 2026))
    assert [h["date"] for h in merged if h["id"] == "oraza"] == ["2025-03-31"]
    assert len([h for h in merged if h["id"] == "gurban"]) == 3
    # running again replaces old generated entries instead of duplicating them
    again = merge_dated(merged, gen, {"oraza", "gurban"}, range(2025, 2026))
    assert again == merged


@pytest.mark.parametrize("patch, msg", [
    (lambda c: c.update(holidays_dated=[{"date": "2026-13-01"}]), "YYYY-MM-DD"),
    (lambda c: c.update(movable_holidays=[{"id": "x", "hijri": "13-01", "name": {"en": "x"}}]), "Hijri"),
    (lambda c: c.update(holidays=[{"date": "1-1"}]), "MM-DD"),
])
def test_invalid_holiday_config(patch, msg):
    c = copy.deepcopy(CLINIC)
    patch(c)
    with pytest.raises(ConfigError, match=msg):
        validate(c)
