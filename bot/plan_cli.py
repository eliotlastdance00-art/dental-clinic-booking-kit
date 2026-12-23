"""The provider's command for one installation's plan:

    python -m bot plan show
    python -m bot plan set standard --months 1 --amount 450 --currency TMT --note "cash"
    python -m bot plan set premium                      (upgrade, keeps the last day)
    python -m bot plan extend --months 3 --amount 1300
    python -m bot plan history"""
from __future__ import annotations

import argparse
import re
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

from .config import ConfigError, load_clinic
from .core.plans import GRACE_DAYS, PLANS, plan_state
from .plan_file import PlanError, PlanFile


def _day(value: str) -> date:
    try:
        return date.fromisoformat(value)
    except ValueError:
        raise argparse.ArgumentTypeError("use a date like 2027-01-31") from None


def _currency(value: str) -> str:
    if not re.fullmatch(r"[A-Za-z]{3}", value):
        raise argparse.ArgumentTypeError("use a three-letter code like TMT")
    return value.upper()


def parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="python -m bot plan", description="The plan of this installation (data/plan.json).")
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("show", help="the active plan")
    sub.add_parser("history", help="all changes and payments")
    s = sub.add_parser("set", help="start a plan or switch to another one")
    s.add_argument("package", choices=PLANS)
    end = s.add_mutually_exclusive_group()
    end.add_argument("--months", type=int, help="ends after this many months from today")
    end.add_argument("--until", type=_day, metavar="YYYY-MM-DD", help="the last day of the plan")
    end.add_argument("--no-end", action="store_true")
    x = sub.add_parser("extend", help="add months after the last day")
    x.add_argument("--months", type=int, required=True)
    for q in (s, x):
        q.add_argument("--amount", help="what the doctor paid, for example 450 or 450.50")
        q.add_argument("--currency", type=_currency, help="default: the clinic's main currency")
        q.add_argument("--note", default="")
    return p


def describe(package: str, until: str | None, today: date) -> str:
    if not until:
        return f"{package.capitalize()}, no end date"
    end = date.fromisoformat(until)
    left, state = (end - today).days, plan_state(end, today)
    when = (f"{left} day(s) left" if left > 0 else "last day today" if left == 0
            else f"ended; everything stays on until {end + timedelta(days=GRACE_DAYS)}" if state == "grace" else "ended; only Basic is on")
    return f"{package.capitalize()} until {until} ({when})"


def main(argv: list[str], file: PlanFile | None = None, clinic: dict | None = None, now: datetime | None = None) -> int:
    args, file = parser().parse_args(argv), file or PlanFile()
    try:
        clinic = clinic or load_clinic()
        now = now or datetime.now(ZoneInfo(clinic["timezone"])).replace(tzinfo=None)
        if args.cmd == "history":
            for h in (file.load() or {}).get("history", []):
                paid = f"  {h['amount']} {h['currency']}" if "amount" in h else ""
                print(f"{h['at']}  {h['action']:<6}  {h['package']:<8}  until {h['until'] or '-'}{paid}  {h.get('note', '')}".rstrip())
            return 0
        if args.cmd in ("set", "extend"):
            paid = {"amount": args.amount, "currency": args.currency or clinic["currency"]["base"], "note": args.note}
            if args.cmd == "extend":
                file.extend(args.months, now=now, **paid)
            else:
                # the first plan file takes over the feature switches that differ from the plan in the settings
                file.set(args.package, now=now, months=args.months, until=args.until, endless=args.no_end,
                         features=_overrides(clinic), **paid)
        plan = file.load()
        if plan is None:
            print(f"{describe(clinic['package'], None, now.date())} (from the settings; there is no plan file)")
        else:
            print(describe(plan["package"], plan.get("until"), now.date()))
        return 0
    except (PlanError, ConfigError) as ex:
        print(f"Error: {ex}")
        return 1


def _overrides(clinic: dict) -> dict:
    from .core.plans import plan_features
    normal = plan_features(clinic["package"])
    return {f: on for f, on in clinic["features"].items() if on != normal[f]}
