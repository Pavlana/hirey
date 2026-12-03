"""prep.cli prepare: the work new offers need is queued without a page, exactly as a page load queues it."""

import os
import shutil
from contextlib import closing
from unittest import mock

from prep import assistant, db, search, web
from prep.config import load_settings
from prep.seed_example import SEARCH_FIXTURES, add_search_example, build_getjo_db, build_prep_db, load_fixtures
from tests.helpers import IsolatedTestCase
from tests.test_search import EXAMPLE, PEMBERTON
from tests.test_web import HOST, TODAY


class PrepareTest(IsolatedTestCase):
    def setUp(self) -> None:
        super().setUp()
        extra = load_fixtures(SEARCH_FIXTURES)
        build_getjo_db(self.getjo_db, self.fixtures["getjo_jobs"] + extra["getjo_jobs"])
        build_prep_db(self.prep_db, self.fixtures)
        add_search_example(self.prep_db, extra, TODAY)
        self.env(PREP_CRITERIA_FILE=str(EXAMPLE), PREP_WORKER_RESEARCH="71")
        for patcher in (mock.patch("prep.db.today_iso", return_value=TODAY),
                        mock.patch.object(assistant, "dev3_path", return_value="/fake/dev3")):
            patcher.start()
            self.addCleanup(patcher.stop)
        patcher = mock.patch.object(assistant, "_send", return_value=1)
        self.send = patcher.start()
        self.addCleanup(patcher.stop)

    def env(self, **values: str) -> None:
        patcher = mock.patch.dict(os.environ, values)
        patcher.start()
        self.addCleanup(patcher.stop)

    def rows(self) -> dict[str, tuple]:
        with closing(db.connect(self.prep_db)) as conn:
            return {r["getjo_job_id"]: (r["worker"], r["force"]) for r in db.open_briefs(conn)}

    def queue_like_the_page(self) -> dict[str, tuple]:
        """The queue after a load of New offers, on a copy of the database."""
        before = self.tmp / "before.db"
        shutil.copy(self.prep_db, before)
        with mock.patch.object(assistant, "notify_briefs_in_background"):
            self.assertEqual(web.handle(load_settings(), "GET", "/?view=offers", HOST, today=TODAY)[0], 200)
        found = self.rows()
        for path in self.tmp.glob("prep.db*"):
            path.unlink()
        shutil.copy(before, self.prep_db)
        return found

    def check_same_as_page(self) -> dict[str, tuple]:
        page = self.queue_like_the_page()
        before = self.rows()
        code, _, err = self.run_cli("prepare")
        self.assertEqual(code, 0, err)
        self.assertEqual(self.rows(), page)
        self.assertNotEqual(page, before)
        return page

    def test_same_queue_as_the_page(self) -> None:
        self.assertNotIn(PEMBERTON, self.check_same_as_page())

    def test_same_queue_with_the_reserve(self) -> None:
        with closing(db.connect(self.prep_db)) as conn, conn:
            conn.execute("DELETE FROM job_screens WHERE getjo_job_id = ?", (PEMBERTON,))
            conn.execute("DELETE FROM brief_requests WHERE getjo_job_id = ?", (PEMBERTON,))
        self.env(PREP_TOP_PER_WEEK="20")
        self.assertIn(PEMBERTON, self.check_same_as_page())

    def test_same_queue_without_criteria(self) -> None:
        self.env(PREP_CRITERIA_FILE=str(self.tmp / "none.md"))
        self.check_same_as_page()

    def test_pings_once_then_nothing_more(self) -> None:
        _, out, _ = self.run_cli("prepare")
        self.assertIn("Research worker pinged.", out)
        self.send.assert_called_once()
        argv = self.send.call_args.args[0][0]
        self.assertIn("seq:71", argv)
        self.assertEqual(argv[-1], "/research briefs")
        rows = self.rows()
        _, out, _ = self.run_cli("prepare")
        self.assertIn("Queued: 0 jobs", out)
        self.assertNotIn("pinged", out)
        self.send.assert_called_once()
        self.assertEqual(self.rows(), rows)

    def test_the_packet_asks_for_all_four(self) -> None:
        self.env(PREP_PRIVATE_DIR=str(self.tmp))
        self.run_cli("prepare")
        out = self.run_cli("brief", "next")[1]
        for part in ("brief save --job", "Top 5 screen", "research save --job", "fit save --job"):
            self.assertIn(part, out)

    def test_changes_no_picks_applications_or_decisions(self) -> None:
        def state() -> list:
            with closing(db.connect(self.prep_db)) as conn:
                return [[tuple(r) for r in conn.execute(f"SELECT * FROM {t}")]
                        for t in ("applications", "top_picks", "job_decisions")]
        before = state()
        self.run_cli("prepare")
        self.assertEqual(state(), before)

    def test_a_failed_ping_keeps_the_work_queued(self) -> None:
        self.send.return_value = 0
        code, out, _ = self.run_cli("prepare")
        self.assertEqual(code, 0)
        self.assertIn("Research worker not pinged: the work stays queued.", out)
        self.assertTrue(self.rows())

    def test_getjo_missing(self) -> None:
        self.env(PREP_GETJO_DB=str(self.tmp / "gone.db"))
        before = self.rows()
        code, _, err = self.run_cli("prepare")
        self.assertEqual(code, 1)
        self.assertIn("nothing queued", err)
        self.assertEqual(self.rows(), before)
        self.send.assert_not_called()

    def test_reserve_counts_passed_jobs_not_acted_on(self) -> None:
        def row(job_id: str, score: int, state: str) -> dict:
            return {"job": {"id": job_id, "score": score}, "state": state}
        rows = [row("a", 8, "passed"), row("b", 7, "held"), row("c", 6, "failed"), row("five", 5, "screening")]
        self.assertEqual(search.reserve_ids(rows, {}, 2), [])
        self.assertEqual(search.reserve_ids(rows, {}, 3), ["five"])
        self.assertEqual(search.reserve_ids(rows, {"a": {}}, 2), ["five"])
