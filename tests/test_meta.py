"""Build-time SEO: title/description/Open Graph and schema.org Dentist JSON-LD."""
import copy
import json
import re

import pytest

from bot.config import ConfigError, load_clinic, validate
from scripts.render_meta import meta_html, open_intervals, structured_data

CLINIC = load_clinic()


def test_lunch_break_splits_opening_hours():
    assert open_intervals(["09:00", "18:00"], [["13:00", "14:00"]]) == [("09:00", "13:00"), ("14:00", "18:00")]
    assert open_intervals(["10:00", "14:00"], [["13:00", "14:00"]]) == [("10:00", "13:00")]   # Saturday
    assert open_intervals(None, [["13:00", "14:00"]]) == []


def test_structured_data_is_a_dentist_with_hours_and_prices():
    d = structured_data(CLINIC, "en")
    assert d["@type"] == "Dentist" and d["name"] == CLINIC["name"]
    sunday = [h for h in d["openingHoursSpecification"] if h["dayOfWeek"] == "Sunday"]
    monday = [(h["opens"], h["closes"]) for h in d["openingHoursSpecification"] if h["dayOfWeek"] == "Monday"]
    assert sunday == [] and monday == [("09:00", "13:00"), ("14:00", "18:00")]
    offers = {o["itemOffered"]["name"]: o["price"] for o in d["makesOffer"]}
    assert offers["Filling"] == 175 and d["currenciesAccepted"] == "TMT"
    assert d["image"].endswith("/og.jpg") and d["url"].startswith("https://")


def test_meta_html_is_escaped_and_json_ld_parses():
    c = copy.deepcopy(CLINIC)
    c["name"] = 'Dr "Smile" </script><b>'
    out = meta_html(c, {}, "ru")
    assert "</script><b>" not in out.split('<script type="application/ld+json">')[1].rsplit("</script>", 1)[0]
    assert '&quot;Smile&quot;' in out and 'og:locale" content="ru_RU"' in out
    ld = re.search(r'<script type="application/ld\+json">\n(.*)\n</script>', out, re.S).group(1)
    assert json.loads(ld)["name"] == c["name"]
    assert "Бережная" in out                       # default-language texts


@pytest.mark.parametrize("patch, msg", [
    (lambda c: c.update(site_url="example.com"), "site_url"),
    (lambda c: c.update(site_url="", og_image="og.jpg"), "og_image"),
])
def test_invalid_site_settings(patch, msg):
    c = copy.deepcopy(CLINIC)
    patch(c)
    with pytest.raises(ConfigError, match=msg):
        validate(c)
