"""The tool-choice eval: check the questions, ask them of one model, compare the saved runs.

    getjobot/.venv/bin/python -m getjobot.evals.run check
    getjobot/.venv/bin/python -m getjobot.evals.run run --model claude-haiku-5-5 --run 1 --max-usd 3
    getjobot/.venv/bin/python -m getjobot.evals.run report [--case ID]

Only `run` calls the paid API. Each question goes through the agent loop and the Hirey server, on the
made-up data in data.json, built in a temporary folder. Results go to data/getjobot-evals/ (gitignored).
"""

import argparse
import asyncio
import dataclasses
import hashlib
import json
import os
import sys
import tempfile
import time
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import anthropic
from mcp import Client

from getjobot import agent
from getjobot.evals import score
from getjobot.server import server
from prep import db
from prep.config import REPO_ROOT, Settings, load_settings
from prep.seed_example import add_search_example, build_getjo_db, build_prep_db

DATA_FILE = Path(__file__).parent / "data.json"
RESULTS = REPO_ROOT / "data" / "getjobot-evals"
SPENT_FILE = "spent.jsonl"  # one line per paid call, never deleted: a replaced run still counts
RUNS = (1, 2)
# US dollars per million input and output tokens (list prices, reference dated 3 Nov 2026).
PRICES = {"claude-haiku-5-5": (0.10, 0.50), "claude-sonnet-5-5": (2.0, 10.0), "claude-opus-5-5": (4.0, 20.0)}
NOT_ANSWERS = (agent.REFUSED, agent.CUT_OFF, agent.EMPTY, agent.ROUND_LIMIT)
NOT_RUN = "not run"


class LimitReached(Exception):
    """The spending limit was reached before this call."""


def total_spent(results: Path) -> float:
    path = results / SPENT_FILE
    if not path.exists():
        return 0.0
    return sum(json.loads(line)["usd"] for line in path.read_text(encoding="utf-8").splitlines())


class MeteredClaude:
    """A Claude client that writes down what each call cost and refuses a call once the limit is reached."""

    def __init__(self, claude: Any, model: str, results: Path, max_usd: float) -> None:
        self._claude, self._model, self._results, self._max_usd = claude, model, results, max_usd
        self._earlier, self.usd = total_spent(results), 0.0
        self.messages = SimpleNamespace(create=self.create)  # the only part of the client the agent loop uses

    async def create(self, **request: Any) -> anthropic.types.Message:
        if self._earlier + self.usd >= self._max_usd:
            raise LimitReached
        reply = await self._claude.messages.create(**request)
        price_in, price_out = PRICES[self._model]
        usd = (reply.usage.input_tokens * price_in + reply.usage.output_tokens * price_out) / 1_000_000
        self.usd += usd
        with (self._results / SPENT_FILE).open("a", encoding="utf-8") as f:
            f.write(json.dumps({"at": now(), "model": self._model, "usd": usd}) + "\n")
        return reply


def now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def build_databases(folder: Path) -> Settings:
    """The made-up databases in `folder`, and settings that point at them."""
    data = json.loads(DATA_FILE.read_text(encoding="utf-8"))
    settings = dataclasses.replace(load_settings(), prep_db=folder / "prep.db", getjo_db=folder / "jobs.db",
                                   criteria_file=REPO_ROOT / "criteria.example.md", top_per_week=5)
    build_getjo_db(settings.getjo_db, data["getjo_jobs"])
    build_prep_db(settings.prep_db, data)
    add_search_example(settings.prep_db, data, db.today_iso())
    sent = {job["id"]: job for job in data["getjo_jobs"] if job["id"] in data["sent"]}
    with closing(db.connect(settings.prep_db)) as conn:
        db.record_sent(conn, [{**job, "section": "top"} for job in sent.values()])
    return settings


async def server_tools() -> list[dict[str, Any]]:
    """The server's tools as Claude gets them. No database is opened and nothing is paid."""
    async with Client(server) as hirey:
        return [agent.claude_tool(tool) for tool in (await hirey.list_tools()).tools]


def schemas_of(tools: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    return {tool["name"]: tool["input_schema"] for tool in tools}


def set_hash(cases: list[dict[str, Any]], tools: list[dict[str, Any]]) -> str:
    """Names what was asked of what: questions, data, tools, prompt and loop limits. The expected calls are
    not in it: `report` marks the stored calls again, so a corrected expectation needs no new paid run."""
    asked = [[(case["id"], case["question"]) for case in cases], DATA_FILE.read_text(encoding="utf-8"), tools,
             agent.SYSTEM, agent.EFFORT, agent.MAX_ROUNDS, agent.MAX_TOKENS]
    return hashlib.sha256(json.dumps(asked, sort_keys=True).encode()).hexdigest()[:16]


def made_calls(messages: list[dict[str, Any]]) -> list[score.Call]:
    """The tool calls in a conversation the agent loop filled, in order."""
    calls: dict[str, score.Call] = {}
    for message in messages:
        for block in message["content"] if isinstance(message["content"], list) else []:
            if message["role"] == "assistant" and block.type == "tool_use":
                calls[block.id] = {"tool": block.name, "args": dict(block.input), "rejected": False}
            elif message["role"] == "user" and block["is_error"]:
                calls[block["tool_use_id"]]["rejected"] = True
    return list(calls.values())


def mark(case: dict[str, Any], result: dict[str, Any], schemas: dict[str, dict[str, Any]]) -> None:
    """Set `passed` and `error` from the stored calls; a question without an answer keeps what it has."""
    if result["answer"] is None:
        return
    reason = result["answer"] if result["answer"] in NOT_ANSWERS else score.mark(case, result["calls"], schemas)
    result.update(passed=reason is None, error=reason)


async def ask_one(claude: Any, hirey: Client, model: str, case: dict[str, Any], result: dict[str, Any],
                  schemas: dict[str, dict[str, Any]]) -> None:
    """Ask one question and fill in its result. An API error is kept as "no result", not as a fail."""
    messages = [{"role": "user", "content": case["question"]}]
    started = time.perf_counter()
    try:
        result["answer"] = await agent.answer(claude, hirey, model, messages)
        result["error"] = None
    except agent.AgentError as e:
        result["error"] = str(e)
    result["seconds"] = round(time.perf_counter() - started, 1)
    result["calls"] = made_calls(messages)
    mark(case, result, schemas)


def empty_run(model: str, run: int, cases: list[dict[str, Any]], tools: list[dict[str, Any]]) -> dict[str, Any]:
    return {"format": 1, "created_at": now(), "model": model, "run": run, "complete": False,
            "set_hash": set_hash(cases, tools), "cost_usd": 0.0, "schemas": schemas_of(tools),
            "cases": [{"id": case["id"], "question": case["question"], "passed": None, "error": NOT_RUN,
                       "calls": [], "answer": None, "seconds": None} for case in cases]}


def save(path: Path, data: dict[str, Any]) -> None:
    """Write the file whole or not at all."""
    draft = path.with_suffix(".tmp")
    draft.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    draft.replace(path)


async def run_cases(claude: MeteredClaude, hirey: Client, cases: list[dict[str, Any]], data: dict[str, Any],
                    path: Path) -> None:
    """Ask every question, saving after each. Raises LimitReached; what was answered is already saved."""
    for case, result in zip(cases, data["cases"]):
        try:
            await ask_one(claude, hirey, data["model"], case, result, data["schemas"])
        finally:
            data["cost_usd"] = round(claude.usd, 6)
            data["complete"] = all(r["passed"] is not None for r in data["cases"])
            save(path, data)
        print(f"asked {case['id']}", file=sys.stderr)


async def run_model(model: str, run: int, max_usd: float, results: Path, cases: list[dict[str, Any]]) -> dict[str, Any]:
    """One paid run: one model, every question once."""
    results.mkdir(parents=True, exist_ok=True)
    data = empty_run(model, run, cases, await server_tools())
    with tempfile.TemporaryDirectory() as folder:
        settings = build_databases(Path(folder))
        async with (anthropic.AsyncAnthropic() as claude,
                    Client(agent.server_parameters(settings),
                           read_timeout_seconds=agent.TOOL_TIMEOUT_SECONDS) as hirey):
            metered = MeteredClaude(claude, model, results, max_usd)
            try:
                await run_cases(metered, hirey, cases, data, run_path(results, model, run))
            except LimitReached:  # caught here: leaving the server's task group would wrap it
                print(f"Stopped: the limit of ${max_usd:g} for all runs together is reached.", file=sys.stderr)
    return data


def run_path(results: Path, model: str, run: int) -> Path:
    return results / f"{model}-run{run}.json"


def saved_runs(results: Path, cases: list[dict[str, Any]], current: str) -> tuple[list[dict[str, Any]], list[str]]:
    """The runs of the current set, marked again with the current expectations, and the names left out."""
    runs, left_out = [], []
    by_id = {case["id"]: case for case in cases}
    for model in PRICES:
        for number in RUNS:
            path = run_path(results, model, number)
            if not path.exists():
                continue
            data = json.loads(path.read_text(encoding="utf-8"))
            if data["set_hash"] != current:
                left_out.append(path.name)
                continue
            before = json.dumps(data)
            for result in data["cases"]:
                mark(by_id[result["id"]], result, data["schemas"])
            if json.dumps(data) != before:
                save(path, data)
            runs.append(data)
    return runs, left_out


def column_name(data: dict[str, Any]) -> str:
    return f"{data['model'].split('-')[1]} {data['run']}{'' if data['complete'] else '*'}"


def cell(result: dict[str, Any]) -> str:
    return {True: "pass", False: "FAIL", None: "-"}[result["passed"]]


def table(runs: list[dict[str, Any]], cases: list[dict[str, Any]]) -> str:
    """One row per question and one column per run."""
    rows = [["", *map(column_name, runs)]]
    rows += [[case["id"], *(cell(data["cases"][i]) for data in runs)] for i, case in enumerate(cases)]
    rows.append(["passed", *(f"{sum(r['passed'] is True for r in data['cases'])}/{len(cases)}" for data in runs)])
    rows.append(["cost, $", *(f"{data['cost_usd']:.4f}" for data in runs)])
    rows.append(["seconds", *(f"{sum(r['seconds'] or 0 for r in data['cases']):.0f}" for data in runs)])
    widths = [max(map(len, column)) for column in zip(*rows)]
    lines = ["  ".join(text.ljust(width) for text, width in zip(row, widths)).rstrip() for row in rows]
    if any(not data["complete"] for data in runs):
        lines.append("* incomplete: - is no result, not a fail, so its total is not a pass rate")
    return "\n".join(lines)


def case_details(runs: list[dict[str, Any]], case: dict[str, Any]) -> str:
    """What every run called and answered for one question."""
    parts = [f"{case['id']}: {case['question']}", f"expected: {json.dumps(case['accept'])}"]
    if "read" in case:
        parts.append(f"read: {case['read']}")
    for data in runs:
        result = next(r for r in data["cases"] if r["id"] == case["id"])
        calls = "; ".join(score.describe(call) for call in result["calls"]) or "no tool call"
        parts.append(f"\n--- {column_name(data)}: {cell(result)}\ncalls: {calls}"
                     + (f"\nreason: {result['error']}" if result["error"] else "")
                     + (f"\n{result['answer']}" if result["answer"] else ""))
    return "\n".join(parts)


def check_command(cases: list[dict[str, Any]], tools: list[dict[str, Any]]) -> int:
    problems = score.case_problems(cases, schemas_of(tools))
    print("\n".join(problems) or f"{len(cases)} questions, no problems.")
    return 1 if problems else 0


def run_command(args: argparse.Namespace, cases: list[dict[str, Any]], results: Path) -> int:
    path = run_path(results, args.model, args.run)
    if path.exists() and not args.replace:
        print(f"{path.name} exists; --replace asks (and pays) again.", file=sys.stderr)
        return 2
    if not os.environ.get("ANTHROPIC_API_KEY"):
        print("ANTHROPIC_API_KEY is not set.", file=sys.stderr)
        return 2
    if total_spent(results) >= args.max_usd:
        print(f"The limit of ${args.max_usd:g} for all runs together is already reached.", file=sys.stderr)
        return 2
    agent.set_up_logging()
    data = asyncio.run(run_model(args.model, args.run, args.max_usd, results, cases))
    print(f"{path.name}: {'complete' if data['complete'] else 'incomplete'}, ${data['cost_usd']:.4f}; "
          f"all runs so far ${total_spent(results):.4f}")
    return 0 if data["complete"] else 1


def report_command(args: argparse.Namespace, cases: list[dict[str, Any]], tools: list[dict[str, Any]],
                   results: Path) -> int:
    runs, left_out = saved_runs(results, cases, set_hash(cases, tools))
    if left_out:
        print(f"Left out, asked with other questions, data, tools or prompt: {', '.join(left_out)}")
    if not runs:
        print("No runs of the current questions.")
        return 1
    if args.case is None:
        print(table(runs, cases))
        return 0
    case = next((case for case in cases if case["id"] == args.case), None)
    if case is None:
        print(f"No question has the id {args.case}.", file=sys.stderr)
        return 2
    print(case_details(runs, case))
    return 0


def parse(argv: list[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(prog="getjobot.evals.run", description="The tool-choice eval of GetJoBot.")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("check", help="check the questions; free")
    run = commands.add_parser("run", help="ask every question of one model once; PAID")
    run.add_argument("--model", required=True, choices=PRICES)
    run.add_argument("--run", required=True, type=int, choices=RUNS)
    run.add_argument("--max-usd", required=True, type=float, help="stop once all runs together have cost this much")
    run.add_argument("--replace", action="store_true", help="ask again although this run is saved")
    report = commands.add_parser("report", help="the saved runs side by side; free")
    report.add_argument("--case", metavar="ID", help="what every run called and answered for one question")
    return parser.parse_args(argv)


def main(argv: list[str] | None = None, results: Path = RESULTS) -> int:
    args = parse(argv)
    cases = score.load_cases()
    tools = asyncio.run(server_tools())
    if args.command == "check" or score.case_problems(cases, schemas_of(tools)):
        return check_command(cases, tools)
    if args.command == "run":
        return run_command(args, cases, results)
    return report_command(args, cases, tools, results)


if __name__ == "__main__":
    sys.exit(main())
