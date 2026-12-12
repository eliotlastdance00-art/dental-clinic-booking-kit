"""Bot texts in several languages (locales/<lang>.json, section "bot")."""
from __future__ import annotations

import json
from datetime import date

from .config import ROOT


class Translator:
    def __init__(self, languages: list[str], default: str):
        self.default = default
        self.languages = languages
        self.data = {lang: json.loads((ROOT / "locales" / f"{lang}.json").read_text(encoding="utf-8")) for lang in languages}

    def t(self, lang: str, key: str, **kw) -> str:
        bot = self.data.get(lang, self.data[self.default])["bot"]
        s = bot.get(key) or self.data[self.default]["bot"][key]
        return s.format(**kw) if kw else s

    def language_name(self, lang: str) -> str:
        return self.data[lang]["language_name"]

    def date(self, lang: str, d: date) -> str:
        loc = self.data.get(lang, self.data[self.default])
        return f"{loc['weekdays_short'][d.weekday()]} {d.day} {loc['months_short'][d.month - 1]}"

    def weekday(self, lang: str, index: int) -> str:
        return self.data.get(lang, self.data[self.default])["weekdays_short"][index]

    def pick(self, telegram_code: str | None) -> str:
        """Map a Telegram language_code (e.g. 'ru', 'en-US') to a supported language."""
        code = (telegram_code or "").split("-")[0].lower()
        return code if code in self.languages else self.default
