"""Plans (Standard / Pro / Ultra) and the feature flags they switch on.

config:  "plan": "pro",  "features": {"whatsapp": false}   # optional per-feature overrides
The resolved flags are written to config["features"] and published to the website, so the site and the bot
always agree on what a doctor's installation offers."""
from __future__ import annotations

PLANS = ["standard", "pro", "ultra"]

# feature -> the cheapest plan that includes it
FEATURES = {
    # Standard: website, admin panel, three languages, Telegram booking with reminders
    "telegram": "standard",
    "reminders": "standard",
    "symptom_helper": "standard",
    "price_estimate": "standard",
    # Pro: more channels and tools that keep the calendar full
    "web_chat": "pro",
    "whatsapp": "pro",
    "waitlist": "pro",
    "feedback": "pro",
    "stats": "pro",
    "export": "pro",
    "video": "pro",
    "themes": "pro",
    "seo": "pro",
    # Ultra: AI assistant and marketing
    "ai_assistant": "ultra",
    "group_chats": "ultra",
    "recall": "ultra",
    "marketing": "ultra",
    "instagram": "ultra",
    "custom_domain": "ultra",
    "analytics": "ultra",
}


def plan_features(plan: str) -> dict[str, bool]:
    level = PLANS.index(plan)
    return {f: PLANS.index(lowest) <= level for f, lowest in FEATURES.items()}


def resolve_features(plan: str, overrides: dict | None) -> dict[str, bool]:
    flags = plan_features(plan)
    flags.update(overrides or {})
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
    """True if the doctor's plan (plus overrides) includes the feature. Configs without a plan get Standard."""
    flags = clinic.get("features")
    if not isinstance(flags, dict) or feature not in flags:
        return plan_features(clinic.get("plan", "standard")).get(feature, False)
    return bool(flags[feature])
