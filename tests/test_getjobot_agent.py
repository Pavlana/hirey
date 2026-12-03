import asyncio
import contextlib
import importlib.util
import io
import json
import os
import unittest
from contextlib import closing
from types import SimpleNamespace
from unittest import mock

from prep import db
from prep.config import load_settings
from tests.helpers import IsolatedTestCase

HAVE_SDKS = all(importlib.util.find_spec(name) for name in ("anthropic", "mcp"))
if HAVE_SDKS:
    import anthropic
    from anthropic.types import Message

    from getjobot import agent

FAKE_PAY = "£123,456"


def reply(*content: dict, stop: str = "end_turn") -> "Message":
    return Message.model_validate({
        "id": "msg_1", "type": "message", "role": "assistant", "model": "claude-sonnet-5-5", "content": list(content),
        "stop_reason": stop, "stop_sequence": None, "usage": {"input_tokens": 1, "output_tokens": 1}})


def text(value: str) -> dict:
    return {"type": "text", "text": value}


def use(name: str, tool_input: dict, use_id: str = "toolu_1") -> dict:
    return {"type": "tool_use", "id": use_id, "name": name, "input": tool_input}


class FakeClaude:
    """Plays a script of replies and keeps what it was sent, as it was at that moment."""

    def __init__(self, *script: object) -> None:
        self.script, self.requests = list(script), []
        self.messages = SimpleNamespace(create=self.create)

    async def create(self, **request: object) -> object:
        self.requests.append({**request, "messages": list(request["messages"])})
        step = self.script.pop(0)
        if isinstance(step, Exception):
            raise step
        return step

    def sent(self) -> str:
        return json.dumps(self.requests, default=lambda block: block.to_dict(), ensure_ascii=False)


@unittest.skipUnless(HAVE_SDKS, "needs the anthropic and mcp SDKs: run with getjobot/.venv")
class AgentTest(IsolatedTestCase):
    def setUp(self) -> None:
        super().setUp()
        with closing(db.connect(self.prep_db)) as conn:
            db.add_application(conn, "Initech", "Engineer", status="applied")
            conn.execute("UPDATE applications SET pay = ?", (FAKE_PAY,))
            conn.commit()
        patcher = mock.patch("prep.getjo.now_stamp", return_value="2026-01-20T12:00:00Z")
        patcher.start()
        self.addCleanup(patcher.stop)

    def answer(self, claude: FakeClaude, question: str = "any new jobs?", **kwargs: object) -> str:
        from mcp import Client
        from getjobot.server import server

        async def run() -> str:
            async with Client(server) as hirey:
                return await agent.answer(claude, hirey, "claude-sonnet-5-5",
                                          [{"role": "user", "content": question}], **kwargs)
        return asyncio.run(run())

    def results(self, claude: FakeClaude, request: int = 1) -> list[dict]:
        return claude.requests[request]["messages"][-1]["content"]


class LoopTest(AgentTest):
    def test_answer_without_tools(self) -> None:
        claude = FakeClaude(reply(text("Hello.")))
        self.assertEqual(self.answer(claude), "Hello.")
        self.assertEqual(len(claude.requests), 1)

    def test_claude_gets_the_servers_tools_and_the_model(self) -> None:
        claude = FakeClaude(reply(text("Hello.")))
        self.answer(claude)
        request = claude.requests[0]
        self.assertEqual(request["model"], "claude-sonnet-5-5")
        tools = {tool["name"]: tool for tool in request["tools"]}
        self.assertEqual(set(tools), {"new_offers", "new_top_offers", "sent_offers", "list_applications"})
        self.assertIn("newest first", tools["new_offers"]["description"])
        self.assertEqual(tools["new_offers"]["input_schema"]["properties"]["limit"]["maximum"], 25)

    def test_tool_result_goes_back_to_claude(self) -> None:
        claude = FakeClaude(reply(use("new_offers", {"min_score": 9}), stop="tool_use"), reply(text("One.")))
        self.assertEqual(self.answer(claude), "One.")
        [result] = self.results(claude)
        self.assertEqual((result["tool_use_id"], result["is_error"]), ("toolu_1", False))
        self.assertEqual(json.loads(result["content"])["offers"][0]["company"], "Acme Rockets")

    def test_two_tools_in_one_reply_go_back_in_one_message(self) -> None:
        claude = FakeClaude(reply(use("new_offers", {}, "a"), use("list_applications", {"stage": "applied"}, "b"),
                                  stop="tool_use"), reply(text("Done.")))
        self.answer(claude)
        self.assertEqual([r["tool_use_id"] for r in self.results(claude)], ["a", "b"])

    def test_claudes_reply_is_sent_back_unchanged_with_its_thinking(self) -> None:
        first = reply({"type": "thinking", "thinking": "", "signature": "sig"}, use("new_offers", {}), stop="tool_use")
        claude = FakeClaude(first, reply(text("Done.")))
        self.answer(claude)
        self.assertEqual(claude.requests[1]["messages"][1], {"role": "assistant", "content": first.content})

    def test_bad_argument_and_unknown_tool_are_error_results(self) -> None:
        claude = FakeClaude(reply(use("new_offers", {"limit": 99}, "a"), use("delete_all", {}, "b"), stop="tool_use"),
                            reply(text("Sorry.")))
        self.assertEqual(self.answer(claude), "Sorry.")
        self.assertEqual([r["is_error"] for r in self.results(claude)], [True, True])

    def test_protocol_error_is_an_error_result(self) -> None:
        from mcp import Client, MCPError
        claude = FakeClaude(reply(use("new_offers", {}), stop="tool_use"), reply(text("Sorry.")))
        with mock.patch.object(Client, "call_tool", side_effect=MCPError(-32000, FAKE_PAY)):
            self.answer(claude)
        self.assertTrue(self.results(claude)[0]["is_error"])
        self.assertNotIn("123,456", claude.sent())

    def test_stops_after_six_rounds_without_running_the_last_tools(self) -> None:
        claude = FakeClaude(*[reply(use("new_offers", {}), stop="tool_use") for _ in range(9)])
        with mock.patch("getjobot.queries.new_offers", return_value={"total": 0, "offers": []}) as query:
            self.assertEqual(self.answer(claude), agent.ROUND_LIMIT)
        self.assertEqual((len(claude.requests), query.call_count), (6, 5))

    def test_answer_on_the_sixth_round_counts(self) -> None:
        claude = FakeClaude(*[reply(use("new_offers", {}), stop="tool_use") for _ in range(5)], reply(text("Last.")))
        self.assertEqual(self.answer(claude), "Last.")

    def test_refusal_cut_off_and_empty_replies_give_a_plain_message(self) -> None:
        for step, expected in ((reply(stop="refusal"), agent.REFUSED),
                               (reply(use("new_offers", {}), stop="max_tokens"), agent.CUT_OFF),
                               (reply(text("half"), stop="model_context_window_exceeded"), agent.CUT_OFF),
                               (reply(), agent.EMPTY)):
            with self.subTest(expected=expected):
                claude = FakeClaude(step)
                self.assertEqual(self.answer(claude), expected)
                self.assertEqual(len(claude.requests), 1)

    def test_api_errors_are_plain_messages(self) -> None:
        request = SimpleNamespace(method="POST", url="https://example.invalid")

        def status(cls: type, code: int) -> Exception:
            return cls(FAKE_PAY, response=SimpleNamespace(status_code=code, headers={}, request=request), body=None)
        for error, expected in ((status(anthropic.AuthenticationError, 401), "API key"),
                                (status(anthropic.NotFoundError, 404), "model"),
                                (status(anthropic.RateLimitError, 429), "rate limit"),
                                (status(anthropic.InternalServerError, 500), "500"),
                                (anthropic.APIConnectionError(request=request), "reached")):
            with self.subTest(expected=expected):
                async def call() -> None:
                    await agent.call_claude(FakeClaude(error), {"model": "m", "messages": []})
                with self.assertRaises(agent.AgentError) as raised:
                    asyncio.run(call())
                self.assertIn(expected, str(raised.exception))
                self.assertNotIn("123,456", str(raised.exception))


class ListsTest(AgentTest):
    FOUND = {"offers": [], "more_left": 0, "still_checking": 0, "held": 0, "waiting_decision": 0}

    def lists(self, *script: object) -> tuple[str, dict]:
        lists: dict = {}
        with mock.patch("getjobot.queries.new_top_offers", return_value=self.FOUND):
            return self.answer(FakeClaude(*script), lists=lists), lists

    def ask_list(self) -> "Message":
        return reply(use("new_top_offers", {}), stop="tool_use")

    def test_an_offer_list_is_handed_over(self) -> None:
        self.assertEqual(self.lists(self.ask_list(), reply(text("Here."))), ("Here.", {"new_top_offers": self.FOUND}))

    def test_other_tools_and_errors_are_not(self) -> None:
        self.assertEqual(self.lists(reply(use("new_offers", {}), use("sent_offers", {}, "b"), stop="tool_use"),
                                    reply(text("Sorry."))), ("Sorry.", {}))

    def test_a_list_alone_is_an_answer(self) -> None:
        self.assertEqual(self.lists(self.ask_list(), reply())[0], "")

    def test_no_proper_answer_hands_over_nothing(self) -> None:
        for script in ([self.ask_list(), reply(stop="refusal")], [self.ask_list(), reply(stop="max_tokens")],
                       [self.ask_list() for _ in range(6)]):
            self.assertEqual(self.lists(*script)[1], {})


class PrivacyTest(AgentTest):
    def test_planted_pay_never_reaches_claude_or_the_trace(self) -> None:
        import sqlite3
        with closing(sqlite3.connect(self.getjo_db)) as jobs:
            jobs.execute("UPDATE jobs SET description = ?", (FAKE_PAY,))
            jobs.commit()
        claude = FakeClaude(reply(use("new_offers", {"min_score": 0, "limit": 25}, "a"),
                                  use("list_applications", {"stage": "applied"}, "b"), stop="tool_use"),
                            reply(text("Done.")))
        traced: list = []
        self.answer(claude, trace=lambda label, message: traced.append(message))
        self.assertIn("Initech", claude.sent())
        self.assertNotIn("123,456", claude.sent())
        self.assertNotIn("123,456", json.dumps(traced, ensure_ascii=False))

    def test_logs_hold_tool_names_and_timings_only(self) -> None:
        claude = FakeClaude(reply(use("new_offers", {"min_score": 9}, "a"), use("SECRET-TOOL", {"q": "SECRET-ARG"}, "b"),
                                  stop="tool_use"), reply(text("SECRET-ANSWER")))
        with self.assertLogs("getjobot.agent", "DEBUG") as logs:
            self.answer(claude, "SECRET-QUESTION")
        self.assertEqual(len(logs.output), 2)
        self.assertRegex(logs.output[0], r"new_offers \d+ ms$")
        self.assertRegex(logs.output[1], r"unknown tool \d+ ms$")

    def test_server_gets_the_databases_and_not_the_key(self) -> None:
        with mock.patch.dict(os.environ, {"ANTHROPIC_API_KEY": "SECRET-KEY"}):
            env = agent.server_parameters(load_settings()).env
        self.assertEqual(env, {"PREP_DB": str(self.prep_db), "PREP_GETJO_DB": str(self.getjo_db),
                               "PREP_TOP_PER_WEEK": "5",
                               "PREP_CRITERIA_FILE": str(self.tmp / "private" / "notes" / "criteria.md")})


class CommandTest(AgentTest):
    def run_main(self, *argv: str, **env: str) -> tuple[int, str, str, mock.AsyncMock]:
        out, err = io.StringIO(), io.StringIO()
        with mock.patch.dict(os.environ, {"ANTHROPIC_API_KEY": "", "GETJOBOT_MODEL": "", **env}), \
                mock.patch.object(agent, "ask", mock.AsyncMock(return_value="The answer.")) as ask, \
                mock.patch("logging.basicConfig"), \
                contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            return agent.main(list(argv)), out.getvalue(), err.getvalue(), ask

    def test_prints_the_answer_and_uses_the_default_model(self) -> None:
        code, out, _, ask = self.run_main("q", ANTHROPIC_API_KEY="k")
        self.assertEqual((code, out), (0, "The answer.\n"))
        self.assertEqual(ask.call_args.args[:2], ("q", "claude-sonnet-5-5"))
        self.assertIs(ask.call_args.args[3], agent.no_trace)

    def test_model_from_the_environment(self) -> None:
        ask = self.run_main("q", ANTHROPIC_API_KEY="k", GETJOBOT_MODEL="claude-haiku-5-5")[3]
        self.assertEqual(ask.call_args.args[1], "claude-haiku-5-5")

    def test_missing_key(self) -> None:
        code, _, err, ask = self.run_main("q")
        self.assertEqual((code, err), (2, "ANTHROPIC_API_KEY is not set.\n"))
        ask.assert_not_called()

    def test_trace_is_refused_off_example_data(self) -> None:
        code, _, err, ask = self.run_main("q", "--trace", ANTHROPIC_API_KEY="k")
        self.assertEqual(code, 2)
        self.assertIn("example databases only", err)
        ask.assert_not_called()

    def test_trace_needs_both_example_databases(self) -> None:
        with mock.patch.object(agent, "EXAMPLE_PREP_DB", self.prep_db.resolve()):
            self.assertFalse(agent.on_example_data(load_settings()))
            with mock.patch.object(agent, "EXAMPLE_GETJO_DB", self.getjo_db.resolve()):
                self.assertTrue(agent.on_example_data(load_settings()))
                self.assertEqual(self.run_main("q", "--trace", ANTHROPIC_API_KEY="k")[0], 0)

    def test_a_link_to_another_database_is_not_example_data(self) -> None:
        link = self.tmp.resolve() / "example.db"
        link.symlink_to(self.prep_db)
        with mock.patch.object(agent, "EXAMPLE_PREP_DB", link), \
                mock.patch.object(agent, "EXAMPLE_GETJO_DB", self.getjo_db.resolve()), \
                mock.patch.dict(os.environ, {"PREP_DB": str(link)}):
            self.assertFalse(agent.on_example_data(load_settings()))


if __name__ == "__main__":
    unittest.main()
