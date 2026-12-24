"""Load and validate the doctor's configuration (config/clinic.json).

One dentist = one site + one bot. The config names a specialty preset (presets/<profession>/<specialty>.json) that
brings default services, symptoms, FAQ and texts; anything the doctor sets in the config overrides the preset.
The same resolved config drives the website and the bot."""
from __future__ import annotations

import json
import os
import re
from datetime import date
from pathlib import Path
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

ROOT = Path(__file__).resolve().parent.parent
CAMPAIGN_CODE = re.compile(r"^[a-z0-9]{2,16}$")   # fits Telegram's start parameter (A-Z a-z 0-9 _ -, up to 64) with "book_<service>-c-"
CAMPAIGNS_MAX = 50
BREAKS_PER_DAY_MAX = 3
DAYS_OFF_MAX = 100
DAY_OFF_NOTE_MAX = 80
PRESETS = ROOT / "presets"
DAYS = ["mon", "tue", "wed", "thu", "fri", "sat", "sun"]
_HM = re.compile(r"^([01]\d|2[0-3]):[0-5]\d$")


class ConfigError(ValueError):
    """Raised when clinic.json is missing something or is inconsistent."""


def db_path() -> Path:
    return Path(os.getenv("DB_PATH") or ROOT / "data" / "clinic.db")


def default_config_path() -> Path:
    """CLINIC_CONFIG if set, otherwise the doctor's saved settings (data/doctor.json), otherwise the template."""
    if os.getenv("CLINIC_CONFIG"):
        return Path(os.environ["CLINIC_CONFIG"])
    saved = Path(os.getenv("DATA_DIR") or ROOT / "data") / "doctor.json"
    return saved if saved.is_file() else ROOT / "config" / "clinic.json"


def load_clinic(path: str | os.PathLike | None = None) -> dict:
    p = Path(path or default_config_path())
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
    except FileNotFoundError as e:
        raise ConfigError(f"Config file not found: {p}") from e
    except json.JSONDecodeError as e:
        raise ConfigError(f"{p} is not valid JSON: {e}") from e
    if path is None:                 # this installation's own settings: its plan file decides the plan
        from .plan_file import PlanFile
        data = PlanFile().apply(data)
    data = resolve(data)
    validate(data)
    return data


def list_specialties(profession: str = "dental") -> list[str]:
    folder = PRESETS / profession
    return sorted(f.stem for f in folder.glob("*.json") if not f.stem.startswith("_")) if folder.is_dir() else []


def load_preset(profession: str, specialty: str) -> dict:
    if not re.match(r"^[a-z0-9_-]+$", profession or "") or not re.match(r"^[a-z0-9_-]+$", specialty or ""):
        raise ConfigError("profession and specialty must be simple ids like 'dental' and 'orthodontist'")
    f = PRESETS / profession / f"{specialty}.json"
    if not f.is_file():
        raise ConfigError(f"Unknown specialty '{specialty}' for '{profession}'. Available: {', '.join(list_specialties(profession))}")
    preset = json.loads(f.read_text(encoding="utf-8"))
    common = PRESETS / profession / "_common.json"
    preset["_common"] = json.loads(common.read_text(encoding="utf-8")) if common.is_file() else {}
    return preset


def resolve(raw: dict, fill: bool = True) -> dict:
    """Fill everything the doctor did not set from the specialty preset and the plan. Returns a new dict.

    With `fill` (the default, for the website and the bot), a text left empty in a language shows the main language
    (`default_language`). The admin panel reads with fill=False, so an empty field stays empty in its forms."""
    c = _resolve(raw)
    return _filled(c, list(c.get("languages") or []), c.get("default_language")) if fill else c


def _resolve(raw: dict) -> dict:
    from .core.plans import PLANS, package_of, resolve_features
    c = dict(raw)
    plan = c["package"] = package_of(c)
    c.pop("plan", None)      # the old key: everything after this reads "package"
    if plan in PLANS and isinstance(c.get("features", {}), dict):
        c["features"] = resolve_features(plan, c.get("features"))
    if "specialty" not in c:
        return c  # fully manual config
    profession = c.setdefault("profession", "dental")
    preset = load_preset(profession, c["specialty"])
    for key in ["services", "symptoms", "tagline", "subtitle", "journey"]:
        if key not in c and key in preset:
            c[key] = preset[key]
    if "faq" not in c:
        c["faq"] = preset.get("faq", []) + preset["_common"].get("faq", [])
    doctor = dict(c.get("doctor") or {})
    doctor.setdefault("title", preset.get("title"))
    c["doctor"] = doctor
    c.setdefault("theme", preset.get("theme", "clinical"))
    if "name" not in c and isinstance(doctor.get("name"), dict):
        c["name"] = text(doctor["name"], c.get("default_language", "en"))
    return c


def text(obj: dict | str, lang: str, fallback: str = "en") -> str:
    """Pick the translation for lang from a {"en": ..., "ru": ...} object; an empty text counts as missing."""
    if isinstance(obj, str):
        return obj
    return obj.get(lang) or obj.get(fallback) or next((v for v in obj.values() if v), "")


def _is_translation(obj, langs) -> bool:
    return isinstance(obj, dict) and bool(obj) and set(obj) <= set(langs) and all(isinstance(v, str) for v in obj.values())


def _filled(obj, langs: list[str], main: str | None):
    """A copy where every {lang: text} object has all languages: an empty or missing one gets the main language's
    text (or, if that is empty too, the first text there is). Everything else is copied unchanged."""
    if _is_translation(obj, langs):
        first = obj.get(main, "").strip() and obj[main] or next((v for v in obj.values() if v.strip()), "")
        return {lang: obj[lang] if str(obj.get(lang, "")).strip() else (obj.get(main, "") if lang == main else first)
                for lang in langs}           # the main language itself is never filled in: validate() asks for it
    if isinstance(obj, dict):
        return {k: _filled(v, langs, main) for k, v in obj.items()}
    if isinstance(obj, list):
        return [_filled(v, langs, main) for v in obj]
    return obj


def _need_langs(obj, langs, where):
    """`langs` are the languages that must have a text: the main language (other languages fall back to it)."""
    if not isinstance(obj, dict):
        raise ConfigError(f"{where} must be an object with keys {langs}")
    missing = [lang for lang in langs if not str(obj.get(lang, "")).strip()]
    if missing:
        raise ConfigError(f"{where} needs a text in the main language: {', '.join(missing)}")


def _hm_to_min(s: str, where: str) -> int:
    if not isinstance(s, str) or not _HM.match(s):
        raise ConfigError(f"{where}: '{s}' must be HH:MM")
    h, m = s.split(":")
    return int(h) * 60 + int(m)


def validate(c: dict) -> None:
    for key in ["name", "languages", "default_language", "timezone", "booking", "hours", "services", "doctor"]:
        if key not in c:
            raise ConfigError(f"Missing required key: {key}")
    langs = c["languages"]
    if not langs or not all(isinstance(x, str) for x in langs):
        raise ConfigError("languages must be a non-empty list of language codes")
    main = [c.get("default_language", langs[0])]       # only the main language is required; others fall back to it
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
    for key in ["max_open_per_patient", "max_open_per_phone", "max_per_address_day"]:
        if key in b and (not isinstance(b[key], int) or isinstance(b[key], bool) or b[key] < 1):
            raise ConfigError(f"booking.{key} must be a whole number, 1 or more")
    rq = c.get("requests", {})
    if not isinstance(rq, dict):
        raise ConfigError("requests must be an object: {\"abandoned_after_minutes\": 60, \"keep_days\": 30}")
    for key, low in (("abandoned_after_minutes", 5), ("keep_days", 1), ("answer_minutes", 1), ("chat_minutes", 5)):
        if key in rq and (not isinstance(rq[key], int) or isinstance(rq[key], bool) or rq[key] < low):
            raise ConfigError(f"requests.{key} must be a whole number, {low} or more")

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
    by_day = c.get("breaks_by_day")
    if by_day is not None:
        if not isinstance(by_day, dict) or set(by_day) - set(DAYS):
            raise ConfigError("breaks_by_day must map mon..sun to a list of breaks: {\"mon\": [[\"13:00\", \"14:00\"]], \"sat\": []}")
        for d, items in by_day.items():
            if not isinstance(items, list) or len(items) > BREAKS_PER_DAY_MAX:
                raise ConfigError(f"breaks_by_day.{d} must be a list of at most {BREAKS_PER_DAY_MAX} breaks")
            for br in items:
                if not (isinstance(br, list) and len(br) == 2) or _hm_to_min(br[0], f"breaks_by_day.{d}") >= _hm_to_min(br[1], f"breaks_by_day.{d}"):
                    raise ConfigError(f"breaks_by_day.{d}: each break must be [\"HH:MM\", \"HH:MM\"] with start before end")
    offs = c.get("days_off", [])
    if not isinstance(offs, list) or len(offs) > DAYS_OFF_MAX:
        raise ConfigError(f"days_off must be a list of at most {DAYS_OFF_MAX} entries")
    for i, r in enumerate(offs):
        try:
            first = date.fromisoformat(r["from"])
            last = date.fromisoformat(r.get("to") or r["from"])
        except (TypeError, KeyError, ValueError):
            raise ConfigError(f"days_off[{i}] needs \"from\" (and an optional \"to\") as YYYY-MM-DD") from None
        if last < first or (last - first).days > 365:
            raise ConfigError(f"days_off[{i}]: \"to\" must be on or after \"from\", at most a year later")
        if not isinstance(r.get("note", ""), str) or len(r.get("note", "")) > DAY_OFF_NOTE_MAX:
            raise ConfigError(f"days_off[{i}]: note must be text of at most {DAY_OFF_NOTE_MAX} characters")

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
        _need_langs(s.get("name"), main, f"service {sid}.name")
        _need_langs(s.get("description"), main, f"service {sid}.description")

    from .core.plans import FEATURES, PLANS, package_of
    if package_of(c) not in PLANS:
        raise ConfigError(f"package (the plan) must be one of {', '.join(PLANS)}")
    feats = c.get("features", {})
    if not isinstance(feats, dict) or any(k not in FEATURES or not isinstance(v, bool) for k, v in feats.items()):
        unknown = [k for k in (feats if isinstance(feats, dict) else {}) if k not in FEATURES]
        raise ConfigError(f"features must map known feature names to true/false (unknown: {unknown})")
    wc = c.get("web_chat", {})
    if not isinstance(wc, dict) or not isinstance(wc.get("enabled", True), bool):
        raise ConfigError("web_chat must be an object: {\"enabled\": true/false, \"greeting\": {...}}")
    greeting = wc.get("greeting", {})
    if not isinstance(greeting, dict) or any(k not in langs or not isinstance(v, str) or len(v) > 600 for k, v in greeting.items()):
        raise ConfigError("web_chat.greeting must map the site's languages to texts of at most 600 characters")
    d = c["doctor"]
    if not isinstance(d, dict):
        raise ConfigError("doctor must be an object with name, title, bio ...")
    _need_langs(d.get("name"), main, "doctor.name")
    _need_langs(d.get("title"), main, "doctor.title")
    if "bio" in d:
        _need_langs(d["bio"], main, "doctor.bio")
    since = d.get("practising_since")
    if since is not None and not (isinstance(since, int) and 1950 <= since <= date.today().year):
        raise ConfigError("doctor.practising_since must be a year, e.g. 2013")
    for i, e in enumerate(d.get("education", [])):
        if not isinstance(e.get("year"), int):
            raise ConfigError(f"doctor.education[{i}].year must be a year")
        _need_langs(e.get("text"), main, f"doctor.education[{i}].text")
    for key in ["photo", "video"]:
        if d.get(key) is not None and not isinstance(d[key], str):
            raise ConfigError(f"doctor.{key} must be a file path or URL")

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
        _need_langs(sym.get("label"), main, f"symptom {sid}.label")
        unknown = [x for x in sym.get("services", []) if x not in ids]
        if unknown or not sym.get("services"):
            raise ConfigError(f"symptom {sid}: services must list existing service ids (unknown: {unknown})")

    camps = c.get("campaigns", [])
    if not isinstance(camps, list) or len(camps) > CAMPAIGNS_MAX:
        raise ConfigError(f"campaigns must be a list of at most {CAMPAIGNS_MAX}: [{{\"code\": \"spring\", \"name\": \"...\"}}]")
    seen = set()
    for camp in camps:
        code = camp.get("code") if isinstance(camp, dict) else None
        if not isinstance(code, str) or not CAMPAIGN_CODE.match(code):
            raise ConfigError(f"campaign code '{code}' must be 2-16 characters: a-z or 0-9")
        if code in seen:
            raise ConfigError(f"duplicate campaign code: {code}")
        seen.add(code)
        if not isinstance(camp.get("name"), str) or not 0 < len(camp["name"]) <= 60:
            raise ConfigError(f"campaign {code}: name must be 1-60 characters")
        if camp.get("service") not in (None, *ids):
            raise ConfigError(f"campaign {code}: service must be an existing service id")

    for key in ["tagline", "address"]:
        if key in c:
            _need_langs(c[key], main, key)
    j = c.get("journey")
    if j is not None:
        if not isinstance(j, dict) or not isinstance(j.get("steps"), list) or not 1 <= len(j["steps"]) <= 5:
            raise ConfigError("journey needs a title and 1-5 steps")
        _need_langs(j.get("title"), main, "journey.title")
        for i, st in enumerate(j["steps"]):
            _need_langs(st.get("title"), main, f"journey.steps[{i}].title")
            _need_langs(st.get("text"), main, f"journey.steps[{i}].text")
    for i, f in enumerate(c.get("faq", [])):
        _need_langs(f.get("q"), main, f"faq[{i}].q")
        _need_langs(f.get("a"), main, f"faq[{i}].a")


def public_clinic(c: dict) -> dict:
    """The config as the public website gets it. Campaign names are the doctor's own notes (which ad, which budget),
    so the site gets only the codes and services it needs to keep a code in its links."""
    out = {k: v for k, v in c.items() if not k.startswith("package_")}     # when the doctor's plan ends is not public
    if "days_off" in out:          # the reason (vacation, surgery...) is the doctor's own note: the site only needs the dates
        out["days_off"] = [{k: v for k, v in x.items() if k != "note"} for x in out["days_off"]]
    if "campaigns" in out:
        out["campaigns"] = [{"code": x["code"], **({"service": x["service"]} if x.get("service") else {})} for x in out["campaigns"]]
    return out
