"""The monitoring agent (#103): it passes on the program's health, says so when the program is down, and carries out
the panel's plan command once per id, only over HTTPS and only with exactly the expected fields."""
import asyncio
import json
import re
from datetime import datetime
from pathlib import Path

from aiohttp import web
from aiohttp.test_utils import TestServer

from bot.agent import Agent, plan_text
from bot.plan_file import PlanFile

ROOT = Path(__file__).resolve().parent.parent
NOW = datetime(2026, 12, 25, 9, 0)
CLINIC = {"timezone": "Asia/Ashgabat", "package": "basic", "features": {}, "instance_id": "demo-clinic"}
REPORT = {"status": "ok", "problems": [], "instance_id": "demo-clinic", "version": "0.4.0", "plan": "basic"}


class Panel:
    """A fake monitoring panel: keeps every report and answers with the commands given to it."""

    def __init__(self, answers=None, status=200):
        self.reports, self.answers, self.status, self.auth = [], list(answers or []), status, []

    def app(self) -> web.Application:
        async def post(request):
            self.reports.append(await request.json())
            self.auth.append(request.headers.get("Authorization"))
            if self.status == 307:
                raise web.HTTPTemporaryRedirect("/elsewhere")
            body = self.answers.pop(0) if self.answers else {}
            return web.Response(text=body if isinstance(body, str) else json.dumps(body), status=self.status,
                                content_type="application/json")
        app = web.Application()
        app.router.add_post("/report", post)
        return app


def program(report=REPORT) -> web.Application:
    async def health(request):
        return web.json_response(report, status=200 if report["status"] == "ok" else 503)
    app = web.Application()
    app.router.add_get("/health", health)
    return app


def run(tmp_path, panel, rounds=1, with_program=True, secure=True, token="demo-token"):
    """Run `rounds` rounds of an agent against the fake panel (and program). Returns the agent."""
    async def scenario():
        panel_server = TestServer(panel.app())
        await panel_server.start_server()
        prog = TestServer(program())
        await prog.start_server()
        health_url = str(prog.make_url("/health"))
        if not with_program:
            await prog.close()                                   # the program is stopped: nothing answers there
        agent = Agent(str(panel_server.make_url("/report")), health_url, tmp_path, token=token,
                      clinic=lambda: CLINIC, clock=lambda: NOW)
        agent.secure = secure            # the test panel speaks plain HTTP; the https rule has its own test
        for _ in range(rounds):
            await agent.round()
        await panel_server.close()
        if with_program:
            await prog.close()
        return agent
    return asyncio.run(scenario())


def plan_command(cid="c-1", **extra):
    return {"id": cid, "type": "plan", "package": "standard", "until": "2027-01-31", **extra}


def test_it_passes_on_the_programs_report_with_its_token(tmp_path):
    panel = Panel()
    run(tmp_path, panel)
    sent = panel.reports[0]
    assert {k: sent[k] for k in REPORT} == REPORT
    assert sent["agent"]["results"] == [] and sent["agent"]["version"]
    assert panel.auth == ["Bearer demo-token"]


def test_with_the_program_stopped_the_agent_reports_it(tmp_path):
    PlanFile(tmp_path / "plan.json").set("standard", now=NOW, months=1)
    panel = Panel()
    run(tmp_path, panel, with_program=False)
    sent = panel.reports[0]
    assert sent["status"] == "down" and sent["program"] == "not answering"
    assert sent["problems"][0].startswith("the program does not answer")
    assert sent["instance_id"] == "demo-clinic"
    assert sent["plan"] == "standard" and sent["plan_until"] == "2027-01-25"


def test_the_same_command_sent_twice_changes_the_plan_once(tmp_path):
    panel = Panel([{"commands": [plan_command()]}, {"commands": [plan_command()]}])
    run(tmp_path, panel, rounds=3)
    plan = PlanFile(tmp_path / "plan.json").load()
    assert plan["package"] == "standard" and plan["until"] == "2027-01-31"
    assert len(plan["history"]) == 1 and "c-1" in plan["history"][0]["note"]
    told = [r["agent"]["results"] for r in panel.reports]
    result = {"id": "c-1", "at": "2026-12-25T09:00:00", "ok": True, "result": "Standard until 2027-01-31"}
    assert told == [[], [result], [result]]           # told after it ran, and again after it came a second time


def test_a_result_stays_untold_until_the_panel_takes_the_report(tmp_path):
    run(tmp_path, Panel([{"commands": [plan_command()]}]))
    failing = Panel(status=500)
    run(tmp_path, failing, rounds=2)
    assert [len(r["agent"]["results"]) for r in failing.reports] == [1, 1]
    later = Panel()
    run(tmp_path, later, rounds=2)
    assert [len(r["agent"]["results"]) for r in later.reports] == [1, 0]


def test_commands_count_only_over_https(tmp_path):
    panel = Panel([{"commands": [plan_command()]}])
    run(tmp_path, panel, rounds=2, secure=False)
    assert PlanFile(tmp_path / "plan.json").load() is None
    assert panel.reports[1]["agent"]["results"] == []
    assert Agent("https://panel.example/report", "http://app:8081/health", tmp_path).secure
    assert not Agent("http://panel.example/report", "http://app:8081/health", tmp_path).secure


def test_only_known_commands_with_exactly_the_expected_fields(tmp_path):
    commands = [
        plan_command("c-extra", months=1),                                   # a field too many
        {"id": "c-missing", "type": "plan", "package": "standard"},           # the last day is missing
        {"id": "c-relative", "type": "extend", "months": 1},                  # "one month more" is not a command
        {"id": "c-shell", "type": "run", "command": "rm -rf /data"},
        plan_command("c-package", package="gold"),
        plan_command("c-day", until="31.01.2027"),
        plan_command("c-past", until="2026-12-01"),
        plan_command("bad id with spaces"),
        "not an object",
    ]
    panel = Panel([{"commands": commands}])
    run(tmp_path, panel, rounds=2)
    assert PlanFile(tmp_path / "plan.json").load() is None
    told = {r["id"]: r for r in panel.reports[1]["agent"]["results"]}
    assert set(told) == {"c-extra", "c-missing", "c-relative", "c-shell", "c-package", "c-day", "c-past"}
    assert all(not r["ok"] for r in told.values())
    assert told["c-relative"]["error"] == told["c-shell"]["error"] == "unknown command"
    assert "exactly these fields" in told["c-extra"]["error"]
    assert "in the past" in told["c-past"]["error"]


def test_a_plan_without_end_and_an_answer_from_an_old_panel(tmp_path):
    panel = Panel(["ok", {"commands": [plan_command("c-2", package="premium", until=None)]}, {"status": "seen"}])
    run(tmp_path, panel, rounds=3)
    plan = PlanFile(tmp_path / "plan.json").load()
    assert plan["package"] == "premium" and plan["until"] is None
    assert panel.reports[2]["agent"]["results"][0]["result"] == plan_text("premium", None) == "Premium, no end date"


def test_a_redirect_is_not_followed_and_counts_as_not_sent(tmp_path):
    panel = Panel(status=307)
    agent = run(tmp_path, panel)
    assert len(panel.reports) == 1 and agent.load()["untold"] == []


def test_compose_starts_the_agent_only_with_monitor_url():
    compose = (ROOT / "compose.yaml").read_text(encoding="utf-8")
    agent = re.split(r"\n  agent:.*\n", compose)[1].split("\n\n", 1)[0]
    assert "scale: 0${MONITOR_URL:+1}" in agent
    assert re.search(r"command: \[python, -m, bot, agent\]", agent)
    assert "ports:" not in agent                                   # it opens no port, it only connects out
    assert "AGENT_HEALTH_URL: http://app:8081/health" in agent
    app = re.split(r"\n  app:.*\n", compose)[1].split("\n\n", 1)[0]
    assert 'HEALTH_PORT: "8081"' in app and 'MONITOR_URL: ""' in app   # the agent reports, the program does not twice
