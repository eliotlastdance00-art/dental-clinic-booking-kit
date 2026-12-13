"""Rebuilds the public website from the doctor's current settings (same steps as scripts/build_site.sh)."""
from __future__ import annotations

import json
import logging
import shutil
import subprocess
from pathlib import Path

from ..config import ROOT

log = logging.getLogger("dental-bot")


def build_site(out: Path, clinic: dict, uploads: Path | None = None) -> bool:
    """Write the site into `out` (replaced atomically by building next to it). Returns False if pre-rendering failed."""
    tmp = out.with_name(out.name + ".building")
    shutil.rmtree(tmp, ignore_errors=True)
    shutil.copytree(ROOT / "site", tmp)
    (tmp / "data" / "locales").mkdir(parents=True)
    (tmp / "data" / "clinic.json").write_text(json.dumps(clinic, ensure_ascii=False), encoding="utf-8")
    for f in (ROOT / "locales").glob("*.json"):
        shutil.copy(f, tmp / "data" / "locales" / f.name)
    if uploads and uploads.is_dir():
        shutil.copytree(uploads, tmp / "media", dirs_exist_ok=True)
    try:
        subprocess.run(["node", str(ROOT / "scripts" / "prerender.mjs"), str(tmp)], check=True, capture_output=True, timeout=60)
    except (OSError, subprocess.SubprocessError) as e:
        log.error("Website pre-render failed (is Node 18+ installed?): %s", e)
        shutil.rmtree(tmp, ignore_errors=True)
        return False
    old = out.with_name(out.name + ".old")
    shutil.rmtree(old, ignore_errors=True)
    if out.exists():
        out.rename(old)
    tmp.rename(out)
    shutil.rmtree(old, ignore_errors=True)
    return True
