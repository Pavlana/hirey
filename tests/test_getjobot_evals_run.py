import asyncio
import contextlib
import importlib.util
import io
import json
import os
import sqlite3
import unittest
from contextlib import closing
from unittest import mock

from prep import db
from tests.helpers import IsolatedTestCase

HAVE_SDKS = all(importlib.util.find_spec(name) for name in ("anthropic", "mcp"))
if HAVE_SDKS:
    from mcp import Client

    from getjobot import agent, queries
    from getjobot.evals import run, score
    from getjobot.server import server
    from tests.test_getjobot_agent import FakeClaude, reply, text, use

MODEL = "claude-haiku-5-5"
FAKE_PAY = "£123,456"
CASES = [{"id": "new", "question": "Any new jobs?", "accept": [[{"tool": "new_offers"}]]},
         {"id": "none", "question": "What is 2+2?", "accept": [[]]}]


@unittest.skipUnless(HAVE_SDKS, "needs the anthropic and mcp SDKs: run with getjobot/.venv")
class RunTest(IsolatedTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.results = self.tmp / "results"
        self.results.mkdir()
        self.tools = asyncio.run(run.server_tools())
        (self.tmp / "data").mkdir()
        settings = run.build_databases(self.tmp / "data")
        patcher = mock.patch.dict(os.environ, {"PREP_DB": str(settings.prep_db), "PREP_GETJO_DB": str(settings.getjo_db)})
        patcher.start()
        self.addCleanup(patcher.stop)
        self.settings = settings

    def ask(self, *script: object, max_usd: float = 1.0, number: int = 1) -> dict:
        data = run.empty_run(MODEL, number, CASES, self.tools)
        self.claude = FakeClaude(*script)

        async def go() -> None:
            metered = run.MeteredClaude(self.claude, MODEL, self.results, max_usd)
            async with Client(server) as hirey:
                with contextlib.suppress(run.LimitReached):
                    await run.run_cases(metered, hirey, CASES, data, run.run_path(self.results, MODEL, number))
        with contextlib.redirect_stderr(io.StringIO()):
            asyncio.run(go())
        saved = json.loads(run.run_path(self.results, MODEL, number).read_text())
        self.assertEqual(saved, data)
        return saved

    def good(self) -> list:
        return [reply(use("new_offers", {}), stop="tool_use"), reply(text("Thirty.")), reply(text("Four."))]

    def test_the_data_holds_a_sent_list_and_more_offers_than_one_list(self) -> None:
        fresh, sent = queries.new_top_offers(self.settings), queries.sent_offers(self.settings)
        self.assertTrue(fresh["offers"] and fresh["more_left"] and sent["offers"])
        self.assertFalse({o["id"] for o in fresh["offers"]} & {o["id"] for o in sent["offers"]})

    def test_a_complete_run(self) -> None:
        data = self.ask(*self.good())
        self.assertTrue(data["complete"])
        self.assertEqual([(c["passed"], c["error"], c["answer"]) for c in data["cases"]],
                         [(True, None, "Thirty."), (True, None, "Four.")])
        self.assertEqual(data["cases"][0]["calls"], [{"tool": "new_offers", "args": {}, "rejected": False}])

    def test_cost_is_kept_for_all_runs_together(self) -> None:
        data = self.ask(*self.good())
        self.assertAlmostEqual(data["cost_usd"], 3 * 0.60 / 1_000_000, places=6)
        self.ask(*self.good(), number=2)
        self.assertAlmostEqual(run.total_spent(self.results), 6 * 0.60 / 1_000_000)

    def test_the_limit_stops_the_run_and_keeps_what_was_answered(self) -> None:
        data = self.ask(*self.good(), max_usd=2 * 0.60 / 1_000_000)
        self.assertEqual(len(self.claude.requests), 2)
        self.assertFalse(data["complete"])
        self.assertEqual([(c["passed"], c["error"]) for c in data["cases"]], [(True, None), (None, run.NOT_RUN)])

    def test_earlier_runs_count_towards_the_limit(self) -> None:
        self.ask(*self.good())
        data = self.ask(*self.good(), number=2, max_usd=3 * 0.60 / 1_000_000)
        self.assertEqual(self.claude.requests, [])
        self.assertEqual(data["cost_usd"], 0)

    def test_an_api_error_is_no_result(self) -> None:
        import anthropic
        error = anthropic.APIConnectionError(request=mock.Mock())
        data = self.ask(error, reply(text("Four.")))
        self.assertFalse(data["complete"])
        self.assertEqual((data["cases"][0]["passed"], data["cases"][0]["error"]), (None, "Claude could not be reached"))
        self.assertTrue(data["cases"][1]["passed"])

    def test_wrong_rejected_and_refused_fail(self) -> None:
        data = self.ask(reply(use("new_offers", {"limit": 99}), stop="tool_use"), reply(text("Sorry.")),
                        reply(stop="refusal"))
        self.assertEqual([(c["passed"], c["error"]) for c in data["cases"]],
                         [(False, "rejected call: new_offers"), (False, agent.REFUSED)])

    def test_planted_pay_never_reaches_a_result(self) -> None:
        with closing(sqlite3.connect(self.settings.getjo_db)) as jobs, closing(db.connect(self.settings.prep_db)) as prep:
            jobs.execute("UPDATE jobs SET description = ?", (FAKE_PAY,))
            prep.execute("UPDATE applications SET pay = ?", (FAKE_PAY,))
            jobs.commit()
            prep.commit()
        self.ask(reply(use("new_offers", {"limit": 25}, "a"), use("list_applications", {"stage": "applied"}, "b"),
                       stop="tool_use"), reply(text("Done.")), reply(text("Four.")))
        self.assertIn("Vinery", self.claude.sent())
        self.assertNotIn("123,456", self.claude.sent())
        self.assertNotIn("123,456", run.run_path(self.results, MODEL, 1).read_text())

    def test_the_stdio_server_reads_the_made_up_data(self) -> None:
        async def total() -> int:
            async with Client(agent.server_parameters(self.settings)) as hirey:
                return json.loads(agent.result_text(await hirey.call_tool("new_offers", {})))["total"]
        self.assertEqual(asyncio.run(total()), 30)

    def report(self, cases: list, **kwargs: object) -> tuple[list, list]:
        return run.saved_runs(self.results, cases, run.set_hash(cases, self.tools))

    def test_report_marks_again_with_the_current_expectations(self) -> None:
        self.ask(*self.good())
        stricter = [{**CASES[0], "accept": [[{"tool": "new_offers", "args": {"min_score": 8}}]]}, CASES[1]]
        [data], _ = self.report(stricter)
        self.assertEqual(data["cases"][0]["error"], "called: new_offers()")
        self.assertFalse(json.loads(run.run_path(self.results, MODEL, 1).read_text())["cases"][0]["passed"])

    def test_runs_of_another_set_are_left_out(self) -> None:
        self.ask(*self.good())
        runs, left_out = self.report([{**CASES[0], "question": "Other?"}, CASES[1]])
        self.assertEqual((runs, left_out), ([], [f"{MODEL}-run1.json"]))

    def test_table_and_details(self) -> None:
        self.ask(*self.good())
        self.ask(*self.good(), number=2, max_usd=5 * 0.60 / 1_000_000)
        runs, _ = self.report(CASES)
        lines = run.table(runs, CASES).splitlines()
        self.assertEqual(lines[0].split(), ["haiku", "1", "haiku", "2*"])
        self.assertEqual(lines[2].split(), ["none", "pass", "-"])
        self.assertEqual(lines[3].split(), ["passed", "2/2", "1/2"])
        self.assertIn("not a pass rate", lines[-1])
        details = run.case_details(runs, CASES[0])
        self.assertIn("calls: new_offers()", details)
        self.assertIn("Thirty.", details)


@unittest.skipUnless(HAVE_SDKS, "needs the anthropic and mcp SDKs: run with getjobot/.venv")
class CommandTest(IsolatedTestCase):
    def main(self, *argv: str, key: str = "k") -> tuple[int, str, str, mock.AsyncMock]:
        out, err = io.StringIO(), io.StringIO()
        with mock.patch.dict(os.environ, {"ANTHROPIC_API_KEY": key}), \
                mock.patch.object(run, "run_model", mock.AsyncMock(
                    return_value={"complete": True, "cost_usd": 0.0})) as run_model, \
                mock.patch("logging.basicConfig"), contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            try:
                code = run.main(list(argv), self.tmp)
            except SystemExit as e:
                code = e.code
        return code, out.getvalue(), err.getvalue(), run_model

    RUN = ("run", "--model", MODEL, "--run", "1")

    def test_the_committed_cases_are_fine(self) -> None:
        code, out, _, _ = self.main("check")
        self.assertEqual((code, out), (0, f"{len(score.load_cases())} questions, no problems.\n"))

    def test_run_needs_a_limit_a_key_and_money_left(self) -> None:
        for argv, key in ((self.RUN, "k"), ((*self.RUN, "--max-usd", "3"), ""), ((*self.RUN, "--max-usd", "0"), "k")):
            with self.subTest(argv=argv, key=key):
                code, _, _, run_model = self.main(*argv, key=key)
                self.assertEqual(code, 2)
                run_model.assert_not_called()

    def test_a_saved_run_is_not_replaced_unasked(self) -> None:
        run.run_path(self.tmp, MODEL, 1).write_text("{}")
        self.assertEqual(self.main(*self.RUN, "--max-usd", "3")[0], 2)
        code, _, _, run_model = self.main(*self.RUN, "--max-usd", "3", "--replace")
        self.assertEqual(code, 0)
        run_model.assert_called_once()

    def test_mistaken_cases_stop_a_run(self) -> None:
        with mock.patch.object(score, "load_cases", return_value=[]):
            code, out, _, run_model = self.main(*self.RUN, "--max-usd", "3")
        self.assertEqual((code, out), (1, "there are no cases\n"))
        run_model.assert_not_called()

    def test_report_without_runs(self) -> None:
        self.assertEqual(self.main("report")[:2], (1, "No runs of the current questions.\n"))


if __name__ == "__main__":
    unittest.main()
