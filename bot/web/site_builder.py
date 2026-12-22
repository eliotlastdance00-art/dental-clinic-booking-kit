"""Rebuilds the public website from the doctor's current settings (same steps as scripts/build_site.sh)."""
from __future__ import annotations

import json
import logging
import shutil
import subprocess
from pathlib import Path

from ..config import ROOT, public_clinic

log = logging.getLogger("dental-bot")


CHAT_ENDPOINT = "chat/api"


def build_site(out: Path, clinic: dict, uploads: Path | None = None, chat: bool = False) -> bool:
    """Write the site into `out` (replaced atomically by building next to it). Returns False if pre-rendering failed.

    chat=True when this server answers the website chat API: the page then opens the chat from its book buttons
    (if the plan includes "web_chat"). Static copies (GitHub Pages, build_site.sh) have no chat and keep Telegram links."""
    tmp = out.with_name(out.name + ".building")
    shutil.rmtree(tmp, ignore_errors=True)
    shutil.copytree(ROOT / "site", tmp)
    (tmp / "data" / "locales").mkdir(parents=True)
    pub = public_clinic(clinic)
    data = {**pub, "chat_endpoint": CHAT_ENDPOINT} if chat else {k: v for k, v in pub.items() if k != "chat_endpoint"}
    (tmp / "data" / "clinic.json").write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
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
