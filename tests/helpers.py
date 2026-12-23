"""Test config: the demo doctor's settings with the general-dentist preset (checkup, cleaning, filling ...)."""
import json

from bot.channels import Dispatcher
from bot.config import ROOT, resolve, validate
from bot.send_queue import SendQueue


def general_clinic() -> dict:
    raw = json.loads((ROOT / "config" / "clinic.json").read_text(encoding="utf-8"))
    raw["specialty"] = "general"
    c = resolve(raw)
    validate(c)
    return c


def dispatcher_for(engine) -> Dispatcher:
    """As in `python -m bot`: the messages wait in the clinic's own database, by the clinic's clock."""
    return Dispatcher(SendQueue(engine.db, engine.now))
