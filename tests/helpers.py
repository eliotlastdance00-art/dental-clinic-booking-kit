"""Test config: the demo doctor's settings with the general-dentist preset (checkup, cleaning, filling ...)."""
import json

from bot.config import ROOT, resolve, validate


def general_clinic() -> dict:
    raw = json.loads((ROOT / "config" / "clinic.json").read_text(encoding="utf-8"))
    raw["specialty"] = "general"
    c = resolve(raw)
    validate(c)
    return c
