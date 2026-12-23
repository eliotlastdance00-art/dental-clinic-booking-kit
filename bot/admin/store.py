"""The doctor's settings file (data/doctor.json): validated, atomic saves with history for undo.

The repo's config/clinic.json is the starting template; the first save copies it into data/doctor.json and from
then on the doctor's file is the source of truth for both the bot and the website."""
from __future__ import annotations

import copy
import json
import os
from datetime import datetime
from pathlib import Path
from typing import Callable

from ..config import ROOT, ConfigError, resolve, validate
from ..files import write_json
from ..plan_file import PlanFile

HISTORY_KEEP = 20


def data_dir() -> Path:
    return Path(os.getenv("DATA_DIR") or ROOT / "data")


def settings_path() -> Path:
    return data_dir() / "doctor.json"


class SettingsStore:
    def __init__(self, path: Path | None = None, template: Path | None = None,
                 on_saved: Callable[[dict], None] | None = None):
        self.path = Path(path or settings_path())
        self.template = Path(template or ROOT / "config" / "clinic.json")
        self.history = self.path.parent / "doctor-history"
        self.on_saved = on_saved
        self.plan = PlanFile(self.path.parent / "plan.json")      # read only here: the panel never changes the plan

    def load_raw(self) -> dict:
        """The doctor's own settings (what the forms edit), before presets are applied."""
        src = self.path if self.path.is_file() else self.template
        return json.loads(src.read_text(encoding="utf-8"))

    def with_plan(self, raw: dict) -> dict:
        """The settings with the plan from data/plan.json, for reading only: never save the result."""
        return self.plan.apply(raw)

    def resolved(self) -> dict:
        c = resolve(self.with_plan(self.load_raw()))
        validate(c)
        return c

    def save(self, raw: dict, now: datetime | None = None) -> dict:
        """Validate and write. Returns the resolved config. Raises ConfigError and writes nothing when invalid."""
        candidate = copy.deepcopy(raw)
        resolved = resolve(self.with_plan(candidate))
        validate(resolved)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._archive(now or datetime.now())     # the very first save archives the template, so it can be undone too
        write_json(self.path, candidate)
        if self.on_saved:
            self.on_saved(resolved)
        return resolved

    def versions(self) -> list[Path]:
        return sorted(self.history.glob("*.json"), reverse=True) if self.history.is_dir() else []

    def undo(self, now: datetime | None = None) -> dict:
        """Go back to the previous saved version."""
        versions = self.versions()
        if not versions:
            raise ConfigError("There is no earlier version to restore.")
        previous = json.loads(versions[0].read_text(encoding="utf-8"))
        versions[0].unlink()
        resolved = resolve(self.with_plan(copy.deepcopy(previous)))
        validate(resolved)
        write_json(self.path, previous)
        if self.on_saved:
            self.on_saved(resolved)
        return resolved

    def _archive(self, now: datetime) -> None:
        self.history.mkdir(exist_ok=True)
        name = now.strftime("%Y%m%d-%H%M%S-%f") + ".json"
        source = self.path if self.path.is_file() else self.template
        (self.history / name).write_bytes(source.read_bytes())
        for old in self.versions()[HISTORY_KEEP:]:
            old.unlink()
