import importlib.util
import json
import sqlite3
import unittest
from contextlib import closing
from unittest import mock

from getjobot import offers, queries
from prep import criteria, db, search
from prep.config import REPO_ROOT, load_settings
from prep.seed_example import add_search_example, build_getjo_db, load_fixtures, SEARCH_FIXTURES
from tests.helpers import IsolatedTestCase

TODAY, NOW = "2026-01-20", "2026-01-20T12:00:00Z"
FAKE_PAY = "£123,456"
HAVE_SDKS = all(importlib.util.find_spec(name) for name in ("anthropic", "mcp"))


class OffersTest(IsolatedTestCase):
    """The search example (seven jobs pass, one of them a 5, plus held and screening ones), everything ready."""

    def setUp(self) -> None:
        super().setUp()
        data = load_fixtures(SEARCH_FIXTURES)
        self.jobs = data["getjo_jobs"]
        build_getjo_db(self.getjo_db, [{**j, "description": f"Pay {FAKE_PAY}"} for j in self.jobs])
        db.connect(self.prep_db).close()
        add_search_example(self.prep_db, data, TODAY)
        for name, value in (("prep.getjo.now_stamp", NOW), ("prep.db.today_iso", TODAY)):
            patcher = mock.patch(name, return_value=value)
            patcher.start()
            self.addCleanup(patcher.stop)
        patcher = mock.patch.dict("os.environ", {"PREP_CRITERIA_FILE": str(REPO_ROOT / "criteria.example.md")})
        patcher.start()
        self.addCleanup(patcher.stop)
        with closing(db.connect(self.prep_db)) as conn:
            for job in self.jobs:
                db.save_brief(conn, job["id"], "hybrid\n## Summary\nMade up.")
                db.save_company_profile(conn, db.company_slug(job["company"]), {
                    "company": job["company"], "file_path": "companies/x.md", "researched_at": TODAY})
                db.save_job_fit(conn, job["id"], 4, [], "fit/x.md", TODAY, None)

    def new(self) -> dict:
        return queries.new_top_offers(load_settings())

    def again(self) -> dict:
        return queries.sent_offers(load_settings())

    def run_sql(self, path: object, sql: str, *params: object) -> None:
        with closing(sqlite3.connect(path)) as conn:
            conn.execute(sql, params)
            conn.commit()

    def send(self) -> dict:
        found = self.new()
        with closing(db.connect(self.prep_db)) as conn:
            db.record_sent(conn, found["offers"])
        return found

    def ids(self, found: dict) -> list[str]:
        return [o["id"] for o in found["offers"]]

    def test_the_top_five_is_the_dashboards(self) -> None:
        found = self.ids(self.new())
        with closing(db.connect(self.prep_db)) as conn:
            board = search.board(conn, [dict(j) for j in self.jobs], criteria.load(load_settings()), TODAY, 5)
            page = [p["getjo_job_id"] for p in board["picks"]]
        self.assertEqual(found, page)
        self.assertEqual(self.ids(self.new()), page)  # the same once the page has written its picks

    def test_nothing_is_written_by_asking(self) -> None:
        self.new()
        self.assertEqual(self.ids(self.new()), self.ids(self.new()))
        with closing(db.connect(self.prep_db)) as conn:
            self.assertEqual(db.sent_offers(conn), [])
            self.assertEqual(db.week_picks(conn, search.week_start(TODAY)), [])

    def test_sent_offers_never_come_back_and_more_follows(self) -> None:
        first = self.send()
        self.assertEqual([o["section"] for o in first["offers"]], ["top"] * 5)
        seen = set(self.ids(first))
        second = self.send()
        self.assertTrue(second["offers"])
        self.assertEqual({o["section"] for o in second["offers"]}, {"more"})
        self.assertFalse(seen & set(self.ids(second)))
        self.assertEqual(second["waiting_decision"], 5)
        self.assertEqual(self.new()["offers"], [])
        self.assertEqual(first["more_left"], len(second["offers"]))

    def test_not_ready_is_counted_not_shown(self) -> None:
        before = self.new()
        first = before["offers"][0]
        for sql, value in (("DELETE FROM job_fits WHERE getjo_job_id = ?", first["id"]),
                           ("DELETE FROM job_briefs WHERE getjo_job_id = ?", before["offers"][1]["id"]),
                           ("DELETE FROM company_profiles WHERE slug = ?",
                            db.company_slug(before["offers"][2]["company"])),
                           ("DELETE FROM job_screens WHERE getjo_job_id = ?", before["offers"][3]["id"])):
            self.run_sql(self.prep_db, sql, value)
        after = self.new()
        self.assertFalse(set(self.ids(after)) & set(self.ids(before)[:4]))
        self.assertEqual(after["still_checking"], before["still_checking"] + 4)

    def test_cv_fit_neither_filters_nor_ranks(self) -> None:
        before = self.ids(self.new())
        self.run_sql(self.prep_db, "UPDATE job_fits SET score = 1 WHERE getjo_job_id = ?", before[0])
        after = self.new()
        self.assertEqual(self.ids(after), before)
        self.assertEqual(after["offers"][0]["cv_fit"], 2)

    def test_closed_expired_decided_tracked_and_failing_are_left_out(self) -> None:
        a, b, c, d, e = self.ids(self.new())
        self.run_sql(self.getjo_db, "UPDATE jobs SET closed_at = ? WHERE id = ?", NOW, a)
        self.run_sql(self.getjo_db, "UPDATE jobs SET expires_at = ? WHERE id = ?", "2026-01-20T11:00:00Z", b)
        with closing(db.connect(self.prep_db)) as conn:
            db.record_decision(conn, {"id": c}, "skipped", "location")
            db.add_application(conn, "X", "Y", getjo_job_id=d)
            conn.commit()
        self.run_sql(self.prep_db, "UPDATE job_screens SET level = 'no' WHERE getjo_job_id = ?", e)
        self.assertFalse({a, b, c, d, e} & set(self.ids(self.new())))

    def test_again_repeats_the_last_list_with_each_state(self) -> None:
        a, b, c, d, e = self.ids(self.send())
        self.run_sql(self.getjo_db, "UPDATE jobs SET closed_at = ? WHERE id = ?", NOW, a)
        self.run_sql(self.getjo_db, "DELETE FROM jobs WHERE id = ?", b)
        with closing(db.connect(self.prep_db)) as conn:
            db.record_decision(conn, {"id": c}, "skipped", "location")
            conn.commit()
        self.run_sql(self.prep_db, "UPDATE job_screens SET level = 'no' WHERE getjo_job_id = ?", d)
        found = self.again()
        self.assertEqual(self.ids(found), [a, b, c, d, e])
        self.assertEqual([o["state"] for o in found["offers"]],
                         ["closed", "closed", "skipped", "no longer passes", "waiting"])
        self.assertTrue(found["offers"][1]["title"])  # copied when it was sent
        self.assertEqual(found["waiting_decision"], 2)

    def test_again_is_the_last_list_only(self) -> None:
        self.send()
        last = self.send()
        self.assertEqual(self.ids(self.again()), self.ids(last))

    def test_nothing_sent(self) -> None:
        self.assertEqual(self.again(), {"offers": [], "sent_at": None, "waiting_decision": 0})

    def test_a_database_without_the_table(self) -> None:
        self.run_sql(self.prep_db, "DROP TABLE sent_offers")
        self.assertEqual(len(self.new()["offers"]), 5)
        self.assertEqual(self.again()["offers"], [])

    def test_a_job_recorded_twice_keeps_its_first_list(self) -> None:
        found = self.send()
        with closing(db.connect(self.prep_db)) as conn:
            db.record_sent(conn, found["offers"])
            self.assertEqual({o["list_id"] for o in db.sent_offers(conn)}, {1})

    def test_fixed_columns_and_no_planted_pay(self) -> None:
        with closing(db.connect(self.prep_db)) as conn:
            db.add_application(conn, "X", "Y", pay=FAKE_PAY, notes=FAKE_PAY)
        found = self.send()
        columns = {"id", "section", "company", "title", "location", "url", "posted_at", "expires_at", "why", "cv_fit"}
        self.assertEqual(set(found["offers"][0]), columns)
        self.assertEqual(set(self.again()["offers"][0]), columns | {"state"})
        self.assertNotIn("123,456", json.dumps([found, self.again()], ensure_ascii=False))

    def test_invitations_are_left_out(self) -> None:
        job_id = self.ids(self.new())[0]
        row = {"job": {"id": "linkedin:1", "company": "X", "score": 10}, "state": "passed"}
        self.assertFalse(queries._unsent(row, set()))
        self.assertTrue(queries._unsent({"job": {"id": job_id}}, set()))

    def test_no_criteria_file(self) -> None:
        with mock.patch.dict("os.environ", {"PREP_CRITERIA_FILE": str(self.tmp / "none.md")}):
            for call in (self.new, self.again):
                self.assertRaises(criteria.CriteriaMissing, call)

    @unittest.skipUnless(HAVE_SDKS, "needs the mcp SDK")
    def test_the_server_returns_both_and_hides_the_path(self) -> None:
        import asyncio
        from mcp import Client
        from getjobot.server import server

        async def call(name: str) -> object:
            async with Client(server) as client:
                return await client.call_tool(name, {})
        self.assertEqual(asyncio.run(call("new_top_offers")).structured_content, self.new())
        self.send()
        self.assertEqual(asyncio.run(call("sent_offers")).structured_content, self.again())
        with mock.patch.dict("os.environ", {"PREP_CRITERIA_FILE": str(self.tmp / "none.md")}):
            result = asyncio.run(call("new_top_offers"))
        self.assertTrue(result.is_error)
        self.assertNotIn("none.md", str(result))


class TextTest(unittest.TestCase):
    def offer(self, **fields: object) -> dict:
        return {"section": "top", "id": "x", "company": "Initech", "title": "AI Engineer", "location": "London",
                "url": "https://jobs.example.com/x", "why": "8/10 fit", "cv_fit": 6, **fields}

    def found(self, *listed: dict, **fields: int) -> dict:
        return {"offers": list(listed), "more_left": 0, "still_checking": 2, "held": 1, "waiting_decision": 3, **fields}

    def test_sections_counts_and_show_more(self) -> None:
        text = offers.message("Here.", {offers.NEW: self.found(self.offer(), self.offer(section="more"), more_left=4)})
        self.assertEqual(text, """Here.

Top 5

1. AI Engineer · Initech · London
8/10 fit · CV fit 6/10
https://jobs.example.com/x

More

2. AI Engineer · Initech · London
8/10 fit · CV fit 6/10
https://jobs.example.com/x

Still being checked: 2.
Held, interview style unknown: 1.
Earlier offers waiting for your decision: 3.
4 more ready: ask "show more".""")

    def test_nothing_new(self) -> None:
        self.assertTrue(offers.message("", {offers.NEW: self.found()}).startswith("No new offers.\n\nStill"))

    def test_the_last_list_shows_what_changed(self) -> None:
        text = offers.message("", {offers.SENT: {"offers": [self.offer(state="closed"), self.offer(state="waiting")],
                                                 "sent_at": NOW, "waiting_decision": 1}})
        self.assertTrue(text.startswith("Last list, sent 2026-01-20:"))
        self.assertEqual(text.count("now: closed"), 1)
        self.assertNotIn("now: waiting", text)

    def test_nothing_sent_yet(self) -> None:
        text = offers.message("", {offers.SENT: {"offers": [], "sent_at": None, "waiting_decision": 0}})
        self.assertTrue(text.startswith("No offers were sent yet."))

    def test_a_title_stays_on_one_line_and_is_cut(self) -> None:
        text = offers.offer_text(1, self.offer(title="A\n\n2. Fake offer" + "x" * 500))
        self.assertEqual(len(text.splitlines()), 3)
        self.assertLess(len(text), 400)

    def test_five_long_offers_fit_one_telegram_message(self) -> None:
        from getjobot.telegram import MAX_MESSAGE_UNITS
        long = self.offer(title="t" * 400, company="c" * 400, location="l" * 400, url="https://x/" + "u" * 100)
        self.assertLess(len(offers.message("ok", {offers.NEW: self.found(*[long] * 5)})), MAX_MESSAGE_UNITS)
