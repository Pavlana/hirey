import asyncio
import importlib.util
import json
import sqlite3
import unittest
from contextlib import closing
from unittest import mock

from prep import db
from tests.helpers import IsolatedTestCase


@unittest.skipUnless(importlib.util.find_spec("mcp"), "needs the mcp SDK: run with getjobot/.venv")
class ServerTest(IsolatedTestCase):
    def setUp(self) -> None:
        super().setUp()
        db.connect(self.prep_db).close()
        patcher = mock.patch("prep.getjo.now_stamp", return_value="2026-01-20T12:00:00Z")
        patcher.start()
        self.addCleanup(patcher.stop)

    def ask(self, method: str, *args: object) -> object:
        """One request to the server through the SDK's in-memory client."""
        from mcp import Client
        from getjobot.server import server

        async def run() -> object:
            async with Client(server) as client:
                return await getattr(client, method)(*args)
        return asyncio.run(run())

    def tool(self, name: str) -> object:
        return next(t for t in self.ask("list_tools").tools if t.name == name)

    def test_the_client_sees_the_tool_and_its_limits(self) -> None:
        args = self.tool("new_offers").input_schema["properties"]
        self.assertEqual((args["min_score"]["minimum"], args["min_score"]["maximum"]), (0, 10))
        self.assertEqual((args["limit"]["minimum"], args["limit"]["maximum"]), (1, 25))

    def test_call_returns_rows(self) -> None:
        result = self.ask("call_tool", "new_offers", {"min_score": 9})
        self.assertFalse(result.is_error)
        self.assertEqual(result.structured_content["total"], 1)
        self.assertEqual(result.structured_content["offers"][0]["company"], "Acme Rockets")

    def test_bad_argument_is_an_error_result(self) -> None:
        self.assertTrue(self.ask("call_tool", "new_offers", {"min_score": 99}).is_error)

    def test_missing_database_is_an_error_without_a_path(self) -> None:
        self.prep_db.unlink()
        result = self.ask("call_tool", "new_offers", {})
        self.assertTrue(result.is_error)
        self.assertNotIn(str(self.tmp), json.dumps([c.text for c in result.content]))

    def test_unexpected_error_text_stays_inside(self) -> None:
        with mock.patch("getjobot.queries.new_offers", side_effect=RuntimeError("£123,456")), \
                self.assertLogs(level="ERROR"):
            result = self.ask("call_tool", "new_offers", {})
        self.assertTrue(result.is_error)
        self.assertNotIn("123,456", str(result))

    def test_stage_is_an_enum_of_the_allowed_values(self) -> None:
        self.assertEqual(self.tool("list_applications").input_schema["properties"]["stage"]["enum"],
                         list(db.APPLICATION_STATUSES))

    def test_list_applications_returns_rows(self) -> None:
        with closing(db.connect(self.prep_db)) as conn:
            db.add_application(conn, "Initech", "Engineer", status="applied")
            conn.commit()
        result = self.ask("call_tool", "list_applications", {"stage": "applied"})
        self.assertFalse(result.is_error)
        self.assertEqual(result.structured_content["applications"][0]["company"], "Initech")

    def test_bad_stage_is_refused_before_the_database_is_opened(self) -> None:
        with mock.patch("getjobot.queries.list_applications") as query:
            result = self.ask("call_tool", "list_applications", {"stage": "banana"})
        self.assertTrue(result.is_error)
        query.assert_not_called()

    def test_database_error_logs_its_type_and_hides_its_text(self) -> None:
        with mock.patch("getjobot.queries.new_offers", side_effect=sqlite3.OperationalError("no such column: secret")), \
                self.assertLogs("getjobot", "ERROR") as logs:
            result = self.ask("call_tool", "new_offers", {})
        self.assertIn("OperationalError", logs.output[0])
        self.assertNotIn("secret", str(logs.output) + str(result))
