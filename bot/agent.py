"""The monitoring agent (#103): python -m bot agent, in its own container next to the program, only when MONITOR_URL is set.

Every few minutes (HEARTBEAT_MINUTES, default 5) it:
1. asks the program for its health report (AGENT_HEALTH_URL, the program's HEALTH_PORT);
2. sends that report to the monitoring panel (MONITOR_URL, with MONITOR_TOKEN). When the program does not answer, it
   sends a report that says so instead of falling silent;
3. carries out the commands in the panel's answer.

It opens no port: it only connects out. Commands count only when MONITOR_URL is https, a redirect is never followed,
and only known commands with exactly the expected fields are taken. Nothing runs in a shell and no patient data is read.

Commands (the panel's answer, JSON):  {"commands": [{"id": "c-41", "type": "plan", "package": "standard", "until": "2027-01-31"}]}
- "plan": the plan as an exact result, never "one month more": package and its last day (null: no end).
Each command has an id. Its result is kept in data/agent.json and sent with the next report ("agent": {"results": [...]});
a command whose id was seen before is not carried out again, its kept result is sent again instead.
A panel from before this ignores the extra "agent" part, and an answer without commands changes nothing."""
from __future__ import annotations

import asyncio
import json
import logging
import os
import re
from datetime import date, datetime
from pathlib import Path
from typing import Callable
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo

import aiohttp

from . import __version__
from .core.plans import PLANS
from .files import write_json
from .plan_file import PlanError, PlanFile

log = logging.getLogger("dental-bot")
STATE_FILE = "agent.json"
KEEP_RESULTS = 500                       # ids remembered, so a command sent again is not carried out twice
TIMEOUT = aiohttp.ClientTimeout(total=10)
ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.:-]{0,63}")
DAY = re.compile(r"\d{4}-\d{2}-\d{2}")
FIELDS = {"plan": {"id", "type", "package", "until"}}      # every known command and exactly its fields


class CommandError(ValueError):
    """A command that is not carried out; its text is the result told to the panel."""


def plan_text(package: str, until: str | None) -> str:
    return f"{package.capitalize()} until {until}" if until else f"{package.capitalize()}, no end date"


class Agent:
    def __init__(self, monitor_url: str, health_url: str, folder: Path, *, token: str | None = None,
                 instance_id: str | None = None, plan_file: PlanFile | None = None,
                 clinic: Callable[[], dict] | None = None, clock: Callable[[], datetime] | None = None):
        self.monitor_url, self.health_url, self.token = monitor_url, health_url, token
        self.secure = urlsplit(monitor_url).scheme == "https"
        self.path = Path(folder) / STATE_FILE
        self.instance_id = instance_id
        self.plan_file = plan_file or PlanFile(Path(folder) / "plan.json")
        self._clinic = clinic
        self.clock = clock
        if not self.secure:
            log.warning("MONITOR_URL is not https: reports are sent, but commands in the answers are ignored")

    # ---------- state: results by id, and which of them the panel has not heard yet ----------
    def load(self) -> dict:
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
            if isinstance(data.get("results"), dict) and isinstance(data.get("untold"), list):
                return data
        except FileNotFoundError:
            pass
        except (OSError, ValueError, AttributeError) as ex:
            log.error("%s is broken (%s); starting with no kept results", self.path.name, type(ex).__name__)
        return {"results": {}, "untold": []}

    def save(self, state: dict) -> None:
        results = state["results"]
        for old in list(results)[:-KEEP_RESULTS]:
            del results[old]
        state["untold"] = [i for i in state["untold"] if i in results]
        write_json(self.path, state)

    # ---------- one round ----------
    async def round(self) -> dict:
        """Read the program's health, send it, carry out the answer's commands. Returns the report that was sent."""
        state = self.load()
        async with aiohttp.ClientSession(timeout=TIMEOUT) as session:
            report = await self.health(session)
            told = list(state["untold"])
            report["agent"] = {"version": __version__, "results": [state["results"][i] for i in told]}
            answer = await self.send(session, report)
        if answer is not None:
            state["untold"] = [i for i in state["untold"] if i not in told]
            for result in self.carry_out(answer, state):
                log.info("Command %s: %s", result["id"], result.get("result") or result.get("error"))
        self.save(state)
        return report

    async def health(self, session: aiohttp.ClientSession) -> dict:
        try:
            async with session.get(self.health_url, allow_redirects=False) as resp:
                report = await resp.json(content_type=None)
            if isinstance(report, dict) and report.get("status") in ("ok", "degraded", "down"):
                return report
            problem = f"the program gave no health report (HTTP {resp.status})"
        except (aiohttp.ClientError, asyncio.TimeoutError, ValueError) as ex:
            problem = f"the program does not answer ({type(ex).__name__})"
        return self.silent_report(problem)

    def silent_report(self, problem: str) -> dict:
        """What the agent can tell by itself when the program is not there: that, and the plan from the plan file."""
        plan = None
        try:
            plan = self.plan_file.load()
        except Exception as ex:                         # the report must go out anyway
            log.warning("The plan file could not be read: %s", type(ex).__name__)
        instance = self.instance_id
        if not instance:
            try:
                instance = self.clinic().get("instance_id")
            except Exception:
                instance = None
        return {"status": "down", "problems": [problem], "instance_id": instance or "unnamed",
                "version": __version__, "plan": plan and plan.get("package"), "plan_until": plan and plan.get("until"),
                "program": "not answering", "time": self.now().isoformat(timespec="minutes")}

    async def send(self, session: aiohttp.ClientSession, report: dict) -> dict | None:
        """The panel's answer, or None when the report did not arrive. A non-JSON answer is an empty one."""
        headers = {"Authorization": f"Bearer {self.token}"} if self.token else {}
        try:
            async with session.post(self.monitor_url, json=report, headers=headers, allow_redirects=False) as resp:
                if resp.status >= 300:
                    log.warning("The monitoring panel answered HTTP %s", resp.status)
                    return None
                try:
                    answer = await resp.json(content_type=None)
                except ValueError:
                    answer = None
        except (aiohttp.ClientError, asyncio.TimeoutError) as ex:
            log.warning("The report could not be sent: %s", type(ex).__name__)
            return None
        return answer if isinstance(answer, dict) else {}

    # ---------- commands ----------
    def carry_out(self, answer: dict, state: dict) -> list[dict]:
        commands = answer.get("commands")
        if commands is None:
            return []
        if not self.secure:
            log.warning("Commands from a panel without https are ignored")
            return []
        if not isinstance(commands, list):
            log.warning("The panel's commands are not a list; ignored")
            return []
        done = []
        for command in commands[:20]:
            cid = command.get("id") if isinstance(command, dict) else None
            if not isinstance(cid, str) or not ID.fullmatch(cid):
                log.warning("A command without a valid id is ignored")
                continue
            if cid in state["results"]:                 # sent twice: carried out once, its result is told again
                if cid not in state["untold"]:
                    state["untold"].append(cid)
                continue
            result = {"id": cid, "at": self.now().isoformat(timespec="seconds")}
            try:
                result |= {"ok": True, "result": self.run(command)}
            except CommandError as ex:
                result |= {"ok": False, "error": str(ex)}
            except Exception as ex:                      # kept as failed, so it is not tried again with the same id
                log.exception("Command %s failed", cid)
                result |= {"ok": False, "error": f"failed: {type(ex).__name__}"}
            state["results"][cid] = result
            state["untold"].append(cid)
            done.append(result)
        return done

    def run(self, command: dict) -> str:
        kind = command.get("type")
        if kind not in FIELDS:
            raise CommandError("unknown command")
        if set(command) != FIELDS[kind]:
            raise CommandError(f"a {kind} command has exactly these fields: {', '.join(sorted(FIELDS[kind]))}")
        return self.set_plan(command["package"], command["until"], command["id"])

    def set_plan(self, package, until, cid: str) -> str:
        if package not in PLANS:
            raise CommandError(f"package must be one of {', '.join(PLANS)}")
        if until is not None and (not isinstance(until, str) or not DAY.fullmatch(until)):
            raise CommandError("until must be a date like 2027-01-31, or null for no end")
        try:
            last = date.fromisoformat(until) if until else None
        except ValueError:
            raise CommandError("until must be a date like 2027-01-31, or null for no end") from None
        from .plan_cli import _overrides
        clinic = self.clinic()
        try:
            self.plan_file.set(package, now=self.now(), until=last, endless=last is None, features=_overrides(clinic),
                               note=f"monitoring panel, command {cid}")
        except PlanError as ex:
            raise CommandError(str(ex)) from None
        return plan_text(package, until)

    def clinic(self) -> dict:
        if self._clinic:
            return self._clinic()
        from .config import load_clinic
        return load_clinic()

    def now(self) -> datetime:
        if self.clock:
            return self.clock()
        try:
            return datetime.now(ZoneInfo(self.clinic()["timezone"])).replace(tzinfo=None)
        except Exception:
            return datetime.now()


def main() -> int:
    """python -m bot agent"""
    from . import jobs
    from .admin.store import data_dir
    monitor = os.getenv("MONITOR_URL", "").strip()
    if not monitor:
        print("The agent needs MONITOR_URL, the address of the monitoring panel.")
        return 1
    agent = Agent(monitor, os.getenv("AGENT_HEALTH_URL", "http://127.0.0.1:8081/health").strip(), data_dir(),
                  token=os.getenv("MONITOR_TOKEN", "").strip() or None, instance_id=os.getenv("INSTANCE_ID", "").strip() or None)
    minutes = max(1, int(os.getenv("HEARTBEAT_MINUTES", "5")))
    log.info("Monitoring agent %s: reports every %s min", __version__, minutes)
    try:
        asyncio.run(jobs.every(minutes * 60, agent.round, first=5))
    except KeyboardInterrupt:
        pass
    return 0
