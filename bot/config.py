"""Load and validate the clinic configuration (config/clinic.json).

The same JSON file drives the website and the bot, so a new clinic only edits one file."""
from __future__ import annotations

import json
import os
import re
from datetime import date
from pathlib import Path
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

ROOT = Path(__file__).resolve().parent.parent
DAYS = ["mon", "tue", "wed", "thu", "fri", "sat", "sun"]
_HM = re.compile(r"^([01]\d|2[0-3]):[0-5]\d$")


class ConfigError(ValueError):
    """Raised when clinic.json is missing something or is inconsistent."""


def load_clinic(path: str | os.PathLike | None = None) -> dict:
    p = Path(path or os.getenv("CLINIC_CONFIG") or ROOT / "config" / "clinic.json")
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
    except FileNotFoundError as e:
        raise ConfigError(f"Config file not found: {p}") from e
    except json.JSONDecodeError as e:
        raise ConfigError(f"{p} is not valid JSON: {e}") from e
    validate(data)
    return data


def text(obj: dict | str, lang: str, fallback: str = "en") -> str:
    """Pick the translation for lang from a {"en": ..., "ru": ...} object."""
    if isinstance(obj, str):
        return obj
    return obj.get(lang) or obj.get(fallback) or next(iter(obj.values()), "")


def _need_langs(obj, langs, where):
    if not isinstance(obj, dict):
        raise ConfigError(f"{where} must be an object with keys {langs}")
    missing = [lang for lang in langs if not str(obj.get(lang, "")).strip()]
    if missing:
        raise ConfigError(f"{where} is missing translations: {', '.join(missing)}")


def _hm_to_min(s: str, where: str) -> int:
    if not isinstance(s, str) or not _HM.match(s):
        raise ConfigError(f"{where}: '{s}' must be HH:MM")
    h, m = s.split(":")
    return int(h) * 60 + int(m)


def validate(c: dict) -> None:
    for key in ["name", "languages", "default_language", "timezone", "booking", "hours", "services", "doctors"]:
        if key not in c:
            raise ConfigError(f"Missing required key: {key}")
    langs = c["languages"]
    if not langs or not all(isinstance(x, str) for x in langs):
        raise ConfigError("languages must be a non-empty list of language codes")
    for key in ["default_language", "owner_language"]:
        if c.get(key, langs[0]) not in langs:
            raise ConfigError(f"{key} must be one of {langs}")
    try:
        ZoneInfo(c["timezone"])
    except (ZoneInfoNotFoundError, ValueError) as e:
        raise ConfigError(f"Unknown timezone: {c['timezone']}") from e

    b = c["booking"]
    for key in ["slot_minutes", "days_ahead"]:
        if not isinstance(b.get(key), int) or b[key] <= 0:
            raise ConfigError(f"booking.{key} must be a positive integer")
    if not isinstance(b.get("min_notice_minutes", 0), int) or b.get("min_notice_minutes", 0) < 0:
        raise ConfigError("booking.min_notice_minutes must be 0 or more")
    if not all(isinstance(h, (int, float)) and h > 0 for h in b.get("reminder_hours", [])):
        raise ConfigError("booking.reminder_hours must be positive numbers")

    hours = c["hours"]
    for d in DAYS:
        if d not in hours:
            raise ConfigError(f"hours.{d} is missing (use null for a closed day)")
        v = hours[d]
        if v is None:
            continue
        if not (isinstance(v, list) and len(v) == 2):
            raise ConfigError(f"hours.{d} must be [\"HH:MM\", \"HH:MM\"] or null")
        if _hm_to_min(v[0], f"hours.{d}") >= _hm_to_min(v[1], f"hours.{d}"):
            raise ConfigError(f"hours.{d}: opening time must be before closing time")
    for i, br in enumerate(c.get("breaks", [])):
        if not (isinstance(br, list) and len(br) == 2) or _hm_to_min(br[0], "breaks") >= _hm_to_min(br[1], "breaks"):
            raise ConfigError(f"breaks[{i}] must be [\"HH:MM\", \"HH:MM\"] with start before end")

    ids = set()
    if not c["services"]:
        raise ConfigError("services must not be empty")
    for s in c["services"]:
        sid = s.get("id")
        if not sid or not re.match(r"^[a-z0-9_-]{1,24}$", sid):
            raise ConfigError(f"service id '{sid}' must be 1-24 chars: a-z, 0-9, _ or -")
        if sid in ids:
            raise ConfigError(f"duplicate service id: {sid}")
        ids.add(sid)
        if not isinstance(s.get("duration"), int) or s["duration"] <= 0:
            raise ConfigError(f"service {sid}: duration must be a positive integer (minutes)")
        if not isinstance(s.get("price"), (int, float)) or s["price"] < 0:
            raise ConfigError(f"service {sid}: price must be 0 or more")
        _need_langs(s.get("name"), langs, f"service {sid}.name")
        _need_langs(s.get("description"), langs, f"service {sid}.description")

    dids = set()
    if not c["doctors"]:
        raise ConfigError("doctors must not be empty")
    for d in c["doctors"]:
        did = d.get("id")
        if not did or not re.match(r"^[a-z0-9_-]{1,24}$", did):
            raise ConfigError(f"doctor id '{did}' must be 1-24 chars: a-z, 0-9, _ or -")
        if did in dids:
            raise ConfigError(f"duplicate doctor id: {did}")
        dids.add(did)
        _need_langs(d.get("name"), langs, f"doctor {did}.name")
        _need_langs(d.get("role"), langs, f"doctor {did}.role")
        unknown = [x for x in d.get("services", []) if x not in ids]
        if unknown or not d.get("services"):
            raise ConfigError(f"doctor {did}: services must list existing service ids (unknown: {unknown})")
    for sid in ids:
        if not any(sid in d["services"] for d in c["doctors"]):
            raise ConfigError(f"service {sid} has no doctor who provides it")

    cur = c.get("currency")
    if not isinstance(cur, dict) or not cur.get("base"):
        raise ConfigError("currency.base is required, e.g. {\"base\": \"TMT\", \"display\": [\"TMT\", \"USD\"], \"rates\": {\"USD\": 3.5}}")
    for code in cur.get("display", [cur["base"]]):
        if code != cur["base"] and not (isinstance(cur.get("rates", {}).get(code), (int, float)) and cur["rates"][code] > 0):
            raise ConfigError(f"currency.rates.{code} must be a positive number (base units per 1 {code})")

    for i, h in enumerate(c.get("holidays", [])):
        mmdd = h.get("date") if isinstance(h, dict) else h
        if not (isinstance(mmdd, str) and re.match(r"^(0[1-9]|1[0-2])-(0[1-9]|[12]\d|3[01])$", mmdd)):
            raise ConfigError(f"holidays[{i}] '{mmdd}' must be MM-DD (or {{\"date\": \"MM-DD\", \"name\": {{...}}}})")
    for i, h in enumerate(c.get("holidays_dated", [])):
        try:
            date.fromisoformat(h["date"])
        except (KeyError, TypeError, ValueError):
            raise ConfigError(f"holidays_dated[{i}] needs \"date\": \"YYYY-MM-DD\"") from None
    for i, r in enumerate(c.get("movable_holidays", [])):
        if not (isinstance(r, dict) and r.get("id") and isinstance(r.get("name"), dict)
                and re.match(r"^(0[1-9]|1[0-2])-(0[1-9]|[12]\d|30)$", str(r.get("hijri", "")))
                and isinstance(r.get("days", 1), int) and 1 <= r.get("days", 1) <= 10):
            raise ConfigError(f"movable_holidays[{i}] needs id, name, hijri \"MM-DD\" (Hijri month-day) and days 1-10")
    for s in c["services"]:
        rm = s.get("recall_months")
        if rm is not None and (not isinstance(rm, int) or rm <= 0):
            raise ConfigError(f"service {s['id']}: recall_months must be a positive integer")
    for key in ["confirm_reminder_hours"]:
        v = b.get(key)
        if v is not None and (not isinstance(v, (int, float)) or v <= 0):
            raise ConfigError(f"booking.{key} must be a positive number")
    if "daily_summary_time" in b:
        _hm_to_min(b["daily_summary_time"], "booking.daily_summary_time")
    fb = c.get("feedback", {})
    if fb and (not isinstance(fb.get("delay_hours", 2), (int, float)) or fb.get("delay_hours", 2) <= 0):
        raise ConfigError("feedback.delay_hours must be a positive number")
    sym_ids = set()
    for sym in c.get("symptoms", []):
        sid = sym.get("id")
        if not sid or not re.match(r"^[a-z0-9_-]{1,24}$", sid) or sid in sym_ids:
            raise ConfigError(f"symptom id '{sid}' is missing, invalid or duplicated")
        sym_ids.add(sid)
        _need_langs(sym.get("label"), langs, f"symptom {sid}.label")
        unknown = [x for x in sym.get("services", []) if x not in ids]
        if unknown or not sym.get("services"):
            raise ConfigError(f"symptom {sid}: services must list existing service ids (unknown: {unknown})")

    for key in ["site_url", "map_url"]:
        v = c.get(key)
        if v and not (isinstance(v, str) and re.match(r"^https?://", v)):
            raise ConfigError(f"{key} must start with http:// or https://")
    if c.get("og_image") and not c.get("site_url"):
        raise ConfigError("og_image needs site_url (link previews need an absolute image URL)")
    for key in ["tagline", "subtitle", "address"]:
        if key in c:
            _need_langs(c[key], langs, key)
    for i, f in enumerate(c.get("faq", [])):
        _need_langs(f.get("q"), langs, f"faq[{i}].q")
        _need_langs(f.get("a"), langs, f"faq[{i}].a")
