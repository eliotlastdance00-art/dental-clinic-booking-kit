"""Admin forms: turn submitted fields into a new settings dict, or field errors.

Each `apply_*` takes the current raw settings and a form (anything with get(name) and getall(name), e.g. a
MultiDict) and returns (new_settings, errors). errors maps field name -> error code; the UI translates codes.
The full config validation still runs when the store saves, so nothing invalid is ever written."""
from __future__ import annotations

import copy
import re
from datetime import date
from typing import Protocol

from ..config import CAMPAIGN_CODE, CAMPAIGNS_MAX, DAY_OFF_NOTE_MAX, DAYS, DAYS_OFF_MAX, list_specialties

THEMES = ["clinical", "calm", "playful"]
_PHONE = re.compile(r"^\+?[\d\s\-().]{7,20}$")
_BOT = re.compile(r"^@?[A-Za-z][A-Za-z0-9_]{4,31}$")
MAX_TEXT = 600


class Form(Protocol):
    def get(self, name: str, default=None): ...
    def getall(self, name: str, default=None) -> list: ...


class SimpleForm:
    """A plain dict as a Form (values may be lists for repeated fields). Used by tests and the CLI."""
    def __init__(self, data: dict):
        self.data = data

    def get(self, name, default=None):
        v = self.data.get(name, default)
        return v[0] if isinstance(v, list) else v

    def getall(self, name, default=None):
        v = self.data.get(name)
        return v if isinstance(v, list) else ([] if v is None else [v])

    def keys(self):
        return list(self.data.keys())


def _text(form: Form, name: str) -> str:
    return " ".join(str(form.get(name, "") or "").split())[:MAX_TEXT]


def _main(raw: dict) -> str:
    """The main language: the one the doctor must fill in; empty languages show it on the site and in the bot."""
    return raw.get("default_language") or raw["languages"][0]


def _translations(form: Form, prefix: str, langs: list[str], errors: dict, required: bool = True,
                  main: str | None = None) -> dict | None:
    """{lang: text} from <prefix>_<lang> fields. Only the main language is needed: other languages may stay empty
    (they fall back to it). A text in another language without one in the main language is an error."""
    main = main or langs[0]
    out = {lang: _text(form, f"{prefix}_{lang}") for lang in langs}
    if not any(out.values()):
        if required:
            errors[f"{prefix}_{main}"] = "required"
        return None
    if not out[main]:
        errors[f"{prefix}_{main}"] = "main_required"
    return out


def copy_from_main(form: Form, target: str, main: str) -> dict:
    """The posted form with every empty <field>_<target> filled from <field>_<main>, for the doctor to translate.
    A filled field is never overwritten. Returns plain data for SimpleForm (lists for repeated fields)."""
    keys = list(dict.fromkeys(form.data if isinstance(form, SimpleForm) else form.keys()))
    data = {k: list(form.getall(k, [])) for k in keys if k != "csrf"}
    for key in keys:
        if not key.endswith(f"_{main}"):
            continue
        twin = key[: -len(main)] + target
        src, dst = list(form.getall(key, [])), list(form.getall(twin, []))
        dst += [""] * (len(src) - len(dst))
        data[twin] = [d if str(d).strip() else s for s, d in zip(src, dst)] + dst[len(src):]
    data.pop("copy_lang", None)
    return data


def apply_profile(raw: dict, form: Form) -> tuple[dict, dict]:
    c, errors, langs = copy.deepcopy(raw), {}, raw["languages"]
    doctor = dict(c.get("doctor") or {})
    main = _main(raw)
    name = _translations(form, "name", langs, errors, main=main)
    if name:
        doctor["name"] = name
    title = _translations(form, "title", langs, errors, required=False, main=main)
    if title:
        doctor["title"] = title
    else:
        doctor.pop("title", None)          # back to the specialty's title
    bio = _translations(form, "bio", langs, errors, required=False, main=main)
    if bio:
        doctor["bio"] = bio
    else:
        doctor.pop("bio", None)
    since = _text(form, "since")
    if since:
        if not (since.isdigit() and 1950 <= int(since) <= date.today().year):
            errors["since"] = "year"
        else:
            doctor["practising_since"] = int(since)
    else:
        doctor.pop("practising_since", None)
    education = []
    years = form.getall("edu_year", [])
    texts = {lang: form.getall(f"edu_text_{lang}", []) for lang in langs}
    for i, y in enumerate(years):
        y = str(y).strip()
        row = {lang: " ".join(str(texts[lang][i] if i < len(texts[lang]) else "").split())[:MAX_TEXT] for lang in langs}
        if not y and not any(row.values()):
            continue                         # empty row = deleted
        if not (y.isdigit() and 1950 <= int(y) <= date.today().year):
            errors[f"edu_year_{i}"] = "year"
            continue
        if not row[main]:
            errors[f"edu_text_{i}"] = "main_required"
            continue
        education.append({"year": int(y), "text": row})
    doctor["education"] = education         # in the order the doctor put them (Move up / Move down)
    c["doctor"] = doctor
    return c, errors


def apply_contacts(raw: dict, form: Form) -> tuple[dict, dict]:
    c, errors, langs = copy.deepcopy(raw), {}, raw["languages"]
    phone = _text(form, "phone")
    if not _PHONE.match(phone):
        errors["phone"] = "phone"
    else:
        c["phone"] = phone
    address = _translations(form, "address", langs, errors, main=_main(raw))
    if address:
        c["address"] = address
    map_url = _text(form, "map_url")
    if map_url and not re.match(r"^https://", map_url):
        errors["map_url"] = "https"
    else:
        c["map_url"] = map_url
    bot = _text(form, "telegram_bot_username").lstrip("@")
    if bot and not _BOT.match(bot):
        errors["telegram_bot_username"] = "bot"
    else:
        c["telegram_bot_username"] = bot
    return c, errors


_HM_LOOSE = re.compile(r"^(\d{1,2})[:.]?(\d{2})$")


def hm(value) -> str | None:
    """A 24-hour time typed in any common way ("9:00", "09.00", "0900") as "HH:MM"; "" for empty; None if invalid.
    The panel uses text fields, so no browser shows AM/PM; this is the check on the server."""
    v = str(value or "").strip()
    if not v:
        return ""
    m = _HM_LOOSE.match(v)
    if not m or int(m.group(1)) > 23 or int(m.group(2)) > 59:
        return None
    return f"{int(m.group(1)):02d}:{m.group(2)}"


def _break(form: Form, prefix: str, errors: dict, window: list[str] | None = None) -> list[list[str]] | None:
    """One break from <prefix>_start / <prefix>_end: [] if both are empty, None on an error (written to errors)."""
    a, b = hm(form.get(f"{prefix}_start")), hm(form.get(f"{prefix}_end"))
    if a == "" and b == "":
        return []
    if not a or not b:
        errors[f"{prefix}_start"] = "time"
    elif a >= b:
        errors[f"{prefix}_start"] = "break_order"
    elif window and not (window[0] <= a and b <= window[1]):
        errors[f"{prefix}_start"] = "break_outside"
    else:
        return [[a, b]]
    return None


def day_off_rows(form: Form) -> list[dict]:
    """The days-off rows as posted (empty rows and rows ticked for removal are dropped later)."""
    froms, tos, notes = form.getall("off_from", []), form.getall("off_to", []), form.getall("off_note", [])
    drop = set(form.getall("off_remove", []))
    return [{"from": str(f or "").strip(), "to": str(tos[i] if i < len(tos) else "").strip(),
             "note": " ".join(str(notes[i] if i < len(notes) else "").split()), "remove": str(i) in drop}
            for i, f in enumerate(froms)]


def apply_hours(raw: dict, form: Form) -> tuple[dict, dict]:
    """Opening hours (24-hour times), breaks (the same every day, or per day) and the doctor's days off."""
    c, errors = copy.deepcopy(raw), {}
    hours = {}
    for d in DAYS:
        if form.get(f"{d}_closed"):
            hours[d] = None
            continue
        a, b = hm(form.get(f"{d}_open")), hm(form.get(f"{d}_close"))
        if not a or not b:
            errors[f"{d}_open"] = "time"
        elif a >= b:
            errors[f"{d}_open"] = "order"
        else:
            hours[d] = [a, b]
    if not errors:
        c["hours"] = hours
    if form.get("break_same"):
        br = _break(form, "break", errors)
        if br is not None:
            c["breaks"] = br
            c.pop("breaks_by_day", None)
    else:
        by_day = {}
        for d in DAYS:
            if d in hours and hours[d]:
                br = _break(form, f"{d}_break", errors, hours[d])
                by_day[d] = br if br is not None else []
            else:
                by_day[d] = []           # closed (or not valid yet): no break
        c["breaks_by_day"], c["breaks"] = by_day, []
    offs = []
    for i, r in enumerate(day_off_rows(form)):
        if r["remove"] or not (r["from"] or r["to"] or r["note"]):
            continue
        try:
            first = date.fromisoformat(r["from"])
            last = date.fromisoformat(r["to"]) if r["to"] else first
        except ValueError:
            errors[f"off_{i}"] = "date"
            continue
        if last < first or (last - first).days > 365:
            errors[f"off_{i}"] = "date_order"
        elif len(r["note"]) > DAY_OFF_NOTE_MAX:
            errors[f"off_{i}"] = "too_long"
        else:
            offs.append({"from": first.isoformat(), **({"to": last.isoformat()} if last != first else {}),
                         **({"note": r["note"]} if r["note"] else {})})
    if len(offs) > DAYS_OFF_MAX:
        errors["off_0"] = "too_many_off"
    c["days_off"] = sorted(offs, key=lambda x: x["from"])
    return c, errors


def apply_services(raw: dict, current_services: list[dict], form: Form,
                   current_symptoms: list[dict] | None = None) -> tuple[dict, dict]:
    """Rows: service_id[], price[], duration[], name_<lang>[], desc_<lang>[], remove[] (ids to drop).
    `current_services` are the services shown in the form (preset or own) so names stay when not edited;
    `current_symptoms` the symptom helper as the site uses it (preset or own), so a removed service leaves it too."""
    c, errors, langs = copy.deepcopy(raw), {}, raw["languages"]
    if form.get("reset"):
        c.pop("services", None)              # back to the specialty preset
        c.pop("symptoms", None)              # and its symptom helper, which may have lost services with the old list
        return c, errors
    by_id = {s["id"]: s for s in current_services}
    remove = set(form.getall("remove", []))
    out = []
    ids, prices, durations = form.getall("service_id", []), form.getall("price", []), form.getall("duration", [])
    names = {lang: form.getall(f"name_{lang}", []) for lang in langs}
    descs = {lang: form.getall(f"desc_{lang}", []) for lang in langs}
    for i, sid in enumerate(ids):
        sid = str(sid).strip().lower()
        if sid in remove:
            continue
        price_raw = str(prices[i]).strip() if i < len(prices) else ""
        if not sid and not price_raw and not any(str(names[lang][i] if i < len(names[lang]) else "").strip() for lang in langs):
            continue                         # the empty "new service" row
        base = copy.deepcopy(by_id.get(sid, {}))
        pick = lambda col, lang: " ".join(str(col[lang][i] if i < len(col[lang]) else "").split())[:MAX_TEXT]  # noqa: E731
        name = {lang: pick(names, lang) for lang in langs}
        desc = {lang: pick(descs, lang) for lang in langs}
        if not re.match(r"^[a-z0-9_-]{1,24}$", sid):
            errors[f"service_id_{i}"] = "id"
            continue
        try:
            price = float(str(prices[i]).replace(" ", "").replace(",", "."))
            if price < 0 or price > 10_000_000:
                raise ValueError
        except (ValueError, IndexError):
            errors[f"price_{i}"] = "price"
            continue
        try:
            duration = int(durations[i])
            if not 5 <= duration <= 600 or duration % 5:
                raise ValueError
        except (ValueError, IndexError):
            errors[f"duration_{i}"] = "duration"
            continue
        if not name[_main(raw)]:
            errors[f"name_{i}"] = "main_required"
            continue
        if not (desc[_main(raw)] or base.get("description", {}).get(_main(raw))):
            errors[f"desc_{i}"] = "main_required"           # the site and the bot show it, so the main language needs one
            continue
        base.update(id=sid, price=int(price) if price.is_integer() else price, duration=duration, name=name,
                    description={lang: desc[lang] or base.get("description", {}).get(lang, "") for lang in langs})
        out.append(base)
    if not out and not errors:
        errors["service_id_0"] = "one_service"
    if len({s["id"] for s in out}) != len(out):
        errors["service_id_0"] = "duplicate"
    if not errors:
        c["services"] = out
        known = {s["id"] for s in out}
        # keep the symptom helper (the doctor's own or the specialty's) consistent with the services: a removed
        # service leaves every symptom, and a symptom left with no service goes; the panel can't edit symptoms
        symptoms = c["symptoms"] if "symptoms" in c else copy.deepcopy(current_symptoms or [])
        if any(x not in known for sym in symptoms for x in sym.get("services", [])):
            symptoms = [dict(sym, services=[x for x in sym["services"] if x in known]) for sym in symptoms]
            c["symptoms"] = [sym for sym in symptoms if sym["services"]]
        # an ad link for a removed service keeps working and opens the main menu instead
        if "campaigns" in c:
            c["campaigns"] = [{k: v for k, v in x.items() if k != "service" or v in known} for x in c["campaigns"]]
    return c, errors


def removal_effects(before: dict, after: dict) -> dict:
    """What removing services changed besides the list, for the message after the save: the removed ids, how many
    symptoms of the helper lost one (or went), and how many ad links no longer open one. `before` is resolved."""
    gone = {s["id"] for s in before.get("services", [])} - {s["id"] for s in after.get("services", before.get("services", []))}
    if not gone:
        return {"ids": [], "symptoms": 0, "ads": 0}
    return {"ids": sorted(gone),
            "symptoms": sum(1 for sym in before.get("symptoms", []) if gone & set(sym.get("services", []))),
            "ads": sum(1 for x in before.get("campaigns", []) if x.get("service") in gone)}


def apply_appearance(raw: dict, form: Form, available_languages: list[str]) -> tuple[dict, dict]:
    c, errors = copy.deepcopy(raw), {}
    specialty = _text(form, "specialty")
    if specialty not in list_specialties(c.get("profession", "dental")):
        errors["specialty"] = "choice"
    elif specialty != c.get("specialty"):
        c["specialty"] = specialty
        for key in ["services", "symptoms", "journey", "tagline", "subtitle", "faq", "theme"]:
            c.pop(key, None)                  # a new specialty brings its own defaults
        c.get("doctor", {}).pop("title", None)
    theme = _text(form, "theme")
    if theme:
        if theme not in THEMES:
            errors["theme"] = "choice"
        else:
            c["theme"] = theme
    langs = [x for x in form.getall("languages", []) if x in available_languages]
    if not langs:
        errors["languages"] = "required"
    else:
        default = _text(form, "default_language") or langs[0]
        if default not in langs:
            errors["default_language"] = "choice"
        else:
            c["languages"] = langs
            c["default_language"] = default
            chosen = _text(form, "owner_language")
            if chosen and chosen not in langs:
                errors["owner_language"] = "choice"          # the doctor picked a language the site no longer has
            else:
                current = chosen or c.get("owner_language")
                c["owner_language"] = current if current in langs else default
    return c, errors


def apply_prices(raw: dict, form: Form) -> tuple[dict, dict]:
    c, errors = copy.deepcopy(raw), {}
    cur = dict(c["currency"])
    rates = dict(cur.get("rates", {}))
    for code in cur.get("display", []):
        if code == cur["base"]:
            continue
        v = _text(form, f"rate_{code}").replace(",", ".")
        try:
            r = float(v)
            if not 0 < r < 1_000_000:
                raise ValueError
            rates[code] = r
        except ValueError:
            errors[f"rate_{code}"] = "rate"
    cur["rates"] = rates
    c["currency"] = cur
    return c, errors


GREETING_MAX = 600


def apply_chat(raw: dict, form: Form) -> tuple[dict, dict]:
    """Website chat: on/off, and an optional greeting per language (empty = the standard greeting). Line breaks are kept."""
    c, errors, langs = copy.deepcopy(raw), {}, raw["languages"]
    greeting = {}
    for lang in langs:
        lines = [" ".join(line.split()) for line in str(form.get(f"greeting_{lang}", "") or "").splitlines()]
        value = "\n".join(lines).strip("\n")
        while "\n\n\n" in value:
            value = value.replace("\n\n\n", "\n\n")
        if len(value) > GREETING_MAX:
            errors[f"greeting_{lang}"] = "too_long"
        elif value:
            greeting[lang] = value
    main = _main(raw)
    if greeting and main not in greeting and f"greeting_{main}" not in errors:
        errors[f"greeting_{main}"] = "main_required"      # other languages fall back to the main one, so it is needed
    c["web_chat"] = {"enabled": bool(form.get("enabled")), **({"greeting": greeting} if greeting else {})}
    return c, errors


def apply_campaigns(raw: dict, form: Form, service_ids: list[str]) -> tuple[dict, dict]:
    """Add a campaign (code, name, optional service) or remove one ("remove" = its code). Codes stay lowercase
    letters and digits, so they fit Telegram's start parameter and a web address without escaping."""
    c, errors = copy.deepcopy(raw), {}
    camps = list(c.get("campaigns", []))
    gone = _text(form, "remove")
    if gone:
        c["campaigns"] = [x for x in camps if x.get("code") != gone]
        return c, errors
    code, name, service = _text(form, "code").lower(), " ".join(_text(form, "name").split()), _text(form, "service")
    if not CAMPAIGN_CODE.match(code):
        errors["code"] = "code"
    elif any(x.get("code") == code for x in camps):
        errors["code"] = "duplicate"
    if not name:
        errors["name"] = "required"
    elif len(name) > 60:
        errors["name"] = "too_long"
    if service and service not in service_ids:
        errors["service"] = "choice"
    if len(camps) >= CAMPAIGNS_MAX:
        errors["code"] = "too_many"
    if not errors:
        camps.append({"code": code, "name": name, **({"service": service} if service else {})})
        c["campaigns"] = camps
    return c, errors
