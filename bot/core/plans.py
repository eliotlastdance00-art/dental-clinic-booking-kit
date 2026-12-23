"""Plans (Basic / Standard / Premium) and the features they switch on.

config:  "package": "standard",  "features": {"video": false}   # optional per-feature overrides
The resolved flags are written to config["features"] and published to the website, so the site and the bot
always agree on what a doctor's installation offers.

Settings files written before December 2026 have "plan" with the old names. That key is still read, and only with
its old meaning: the old "standard" was the cheapest plan, the new "standard" is the middle one."""
from __future__ import annotations

from datetime import date, timedelta

PLANS = ["basic", "standard", "premium"]
GRACE_DAYS = 7               # after the last day everything stays on for this long, then Basic remains
NOTICE_DAYS = (14, 7, 1)     # the doctor hears about the end this many days before
OLD_PLANS = {"standard": "basic", "pro": "standard", "ultra": "premium"}

# feature -> the cheapest plan that includes it. Booking through Telegram and reminders are not here on purpose: they
# belong to every plan and nothing may switch them off, or a patient would pay for the doctor's bill.
FEATURES = {
    # Basic: patients can book and do not forget
    "web_chat": "basic",        # without Telegram this is the only way to book online
    "symptom_helper": "basic",
    "price_estimate": "basic",
    "export": "basic",          # the bookings are the doctor's own data
    # Standard: free times get filled and patients come back
    "waitlist": "standard",
    "recall": "standard",
    "feedback": "standard",
    "stats": "standard",
    "video": "standard",
    "campaigns": "standard",    # making ad links and seeing their results; links already published always work
    # Premium: patients get an answer when the doctor is busy
    "ai_assistant": "premium",
    "instagram": "premium",
}

PLANNED = {"ai_assistant", "instagram"}      # not built yet (#38, #39)

# listed in older versions but never built, or never limited by a plan: old settings files may still name them
RETIRED = {"telegram", "reminders", "whatsapp", "themes", "seo", "group_chats", "marketing", "custom_domain", "analytics"}


def package_of(raw: dict) -> str:
    """The plan of a settings file: "package", or the old "plan" translated. An unknown name is returned as it is,
    so that validation can report it."""
    if "package" in raw:
        return raw["package"]
    old = raw.get("plan", "standard")
    return OLD_PLANS.get(old, old) if isinstance(old, str) else old


def plan_state(until: date | None, today: date) -> str:
    """"active" through the last day, then "grace" for GRACE_DAYS, then "ended". A plan without an end is always active."""
    if until is None or today <= until:
        return "active"
    return "grace" if today <= until + timedelta(days=GRACE_DAYS) else "ended"


def plan_features(plan: str) -> dict[str, bool]:
    level = PLANS.index(plan)
    return {f: PLANS.index(lowest) <= level for f, lowest in FEATURES.items()}


def resolve_features(plan: str, overrides: dict | None) -> dict[str, bool]:
    flags = plan_features(plan)
    flags.update({f: on for f, on in (overrides or {}).items() if f not in RETIRED})
    return flags


def web_chat_settings(clinic: dict) -> dict:
    """The doctor's own website-chat settings (admin panel → Chat): on/off and an optional greeting per language."""
    raw = clinic.get("web_chat") if isinstance(clinic.get("web_chat"), dict) else {}
    greeting = raw.get("greeting") if isinstance(raw.get("greeting"), dict) else {}
    return {"enabled": raw.get("enabled", True) is not False, "greeting": greeting}


def web_chat_on(clinic: dict) -> bool:
    """The chat answers when the plan includes it and the doctor has not switched it off."""
    return enabled(clinic, "web_chat") and web_chat_settings(clinic)["enabled"]


def enabled(clinic: dict, feature: str) -> bool:
    """True if the doctor's plan (plus overrides) includes the feature. Configs without a plan get Basic."""
    flags = clinic.get("features")
    if not isinstance(flags, dict) or feature not in flags:
        return plan_features(package_of(clinic)).get(feature, False)
    return bool(flags[feature])
