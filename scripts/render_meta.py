#!/usr/bin/env python3
"""Write SEO and link-preview tags into the built page (_site/index.html).

Link previews (Telegram, WhatsApp, Facebook) and many crawlers do not run JavaScript, so the title, description,
Open Graph tags and schema.org `Dentist` JSON-LD are rendered into the HTML at build time, in the clinic's default
language. Called by scripts/build_site.sh.
"""
from __future__ import annotations

import html
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

MARK = "<!-- META -->"
SCHEMA_DAYS = {"mon": "Monday", "tue": "Tuesday", "wed": "Wednesday", "thu": "Thursday", "fri": "Friday",
               "sat": "Saturday", "sun": "Sunday"}
OG_LOCALE = {"en": "en_US", "ru": "ru_RU", "tk": "tk_TM"}


def _pick(obj, lang: str, fallback: str) -> str:
    if obj is None:
        return ""
    if isinstance(obj, str):
        return obj
    return obj.get(lang) or obj.get(fallback) or next(iter(obj.values()), "")


def _min(hm: str) -> int:
    h, m = map(int, hm.split(":"))
    return h * 60 + m


def _hm(minutes: int) -> str:
    return f"{minutes // 60:02d}:{minutes % 60:02d}"


def open_intervals(hours: list[str] | None, breaks: list[list[str]]) -> list[tuple[str, str]]:
    """Opening hours minus breaks, e.g. 09-18 with lunch 13-14 -> [09-13, 14-18]."""
    if not hours:
        return []
    parts = [(_min(hours[0]), _min(hours[1]))]
    for b0, b1 in ((_min(a), _min(b)) for a, b in breaks):
        nxt = []
        for s, e in parts:
            if b1 <= s or b0 >= e:
                nxt.append((s, e))
                continue
            if s < b0:
                nxt.append((s, b0))
            if b1 < e:
                nxt.append((b1, e))
        parts = nxt
    return [(_hm(s), _hm(e)) for s, e in parts]


def structured_data(clinic: dict, lang: str) -> dict:
    fb = clinic.get("default_language", "en")
    data = {
        "@context": "https://schema.org",
        "@type": "Dentist",
        "name": clinic["name"],
        "description": _pick(clinic.get("subtitle") or clinic.get("tagline"), lang, fb),
        "telephone": clinic.get("phone", ""),
        "address": {"@type": "PostalAddress", "streetAddress": _pick(clinic.get("address"), lang, fb)},
        "availableLanguage": clinic.get("languages", []),
        "currenciesAccepted": clinic.get("currency", {}).get("base", ""),
        "openingHoursSpecification": [],
        "makesOffer": [],
    }
    if clinic.get("site_url"):
        data["url"] = clinic["site_url"]
    if clinic.get("og_image") and clinic.get("site_url"):
        data["image"] = clinic["site_url"].rstrip("/") + "/" + clinic["og_image"].lstrip("/")
    if clinic.get("email"):
        data["email"] = clinic["email"]
    if clinic.get("map_url"):
        data["hasMap"] = clinic["map_url"]
    for day, name in SCHEMA_DAYS.items():
        for opens, closes in open_intervals(clinic["hours"].get(day), clinic.get("breaks", [])):
            data["openingHoursSpecification"].append(
                {"@type": "OpeningHoursSpecification", "dayOfWeek": name, "opens": opens, "closes": closes})
    for s in clinic.get("services", []):
        data["makesOffer"].append({
            "@type": "Offer",
            "itemOffered": {"@type": "Service", "name": _pick(s["name"], lang, fb)},
            "price": s["price"], "priceCurrency": clinic.get("currency", {}).get("base", ""),
        })
    return {k: v for k, v in data.items() if v not in ("", [], None)}


def meta_html(clinic: dict, site_locale: dict, lang: str) -> str:
    fb = clinic.get("default_language", "en")
    title = clinic["name"] + " · " + _pick(clinic.get("tagline"), lang, fb)
    desc = _pick(clinic.get("subtitle") or clinic.get("tagline"), lang, fb)
    e = lambda s: html.escape(s, quote=True)  # noqa: E731
    tags = [
        f"<title>{e(title)}</title>",
        f'<meta name="description" content="{e(desc)}">',
        '<meta name="theme-color" content="#0f766e">',
        '<meta property="og:type" content="website">',
        f'<meta property="og:title" content="{e(title)}">',
        f'<meta property="og:description" content="{e(desc)}">',
        f'<meta property="og:site_name" content="{e(clinic["name"])}">',
        f'<meta property="og:locale" content="{OG_LOCALE.get(lang, lang)}">',
        '<meta name="twitter:card" content="summary_large_image">',
    ]
    if clinic.get("site_url"):
        tags += [f'<link rel="canonical" href="{e(clinic["site_url"])}">',
                 f'<meta property="og:url" content="{e(clinic["site_url"])}">']
        if clinic.get("og_image"):
            img = clinic["site_url"].rstrip("/") + "/" + clinic["og_image"].lstrip("/")
            tags.append(f'<meta property="og:image" content="{e(img)}">')
    # "</" is escaped so a clinic name can never close the script tag
    ld = json.dumps(structured_data(clinic, lang), ensure_ascii=False, indent=1).replace("</", "<\\/")
    tags.append(f'<script type="application/ld+json">\n{ld}\n</script>')
    return "\n  ".join(tags)


def render(site_dir: Path, clinic: dict) -> None:
    lang = clinic.get("default_language", "en")
    page = site_dir / "index.html"
    src = page.read_text(encoding="utf-8")
    if MARK not in src:
        raise SystemExit(f"{page}: marker {MARK} not found")
    locale = json.loads((ROOT / "locales" / f"{lang}.json").read_text(encoding="utf-8"))
    src = src.replace(MARK, meta_html(clinic, locale["site"], lang))
    src = src.replace('<html lang="en">', f'<html lang="{lang}">', 1)
    page.write_text(src, encoding="utf-8")


if __name__ == "__main__":
    from bot.config import load_clinic
    render(Path(sys.argv[1]) if len(sys.argv) > 1 else ROOT / "_site", load_clinic())
    print("SEO tags written.")
