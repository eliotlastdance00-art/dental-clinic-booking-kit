"""Prices are stored in the base currency (e.g. TMT) and shown in other currencies with configured rates."""
from __future__ import annotations

SYMBOLS = {"USD": "${n}", "EUR": "€{n}", "TMT": "{n} TMT", "RUB": "{n} ₽", "TRY": "{n} ₺"}


def convert(amount: float, code: str, currency: dict) -> float:
    """Convert an amount in the base currency to `code`. rates[code] = base units per 1 unit of code."""
    if code == currency["base"]:
        return amount
    return amount / currency["rates"][code]


def fmt(amount: float, code: str) -> str:
    n = f"{round(amount):,}".replace(",", " ")
    return SYMBOLS.get(code, "{n} " + code).format(n=n)


def price_text(amount: float, currency: dict, approx: bool = True) -> str:
    """'175 TMT (≈ $50 · €46)' — base price plus approximate other display currencies."""
    base = currency["base"]
    s = fmt(amount, base)
    others = [c for c in currency.get("display", [base]) if c != base]
    if approx and others and amount:
        s += " (≈ " + " · ".join(fmt(convert(amount, c, currency), c) for c in others) + ")"
    return s
