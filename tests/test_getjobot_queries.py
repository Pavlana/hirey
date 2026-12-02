import json
import sqlite3
from contextlib import closing
from unittest import mock

from getjobot import queries
from prep import db, getjo
from prep.config import load_settings
from prep.seed_example import build_getjo_db
from tests.helpers import IsolatedTestCase

NOW = "2026-01-20T12:00:00Z"  # the fixtures' anchor date
FAKE_PAY = "£123,456"


class NewOffersTest(IsolatedTestCase):
    def setUp(self) -> None:
        super().setUp()
        db.connect(self.prep_db).close()
        patcher = mock.patch("prep.getjo.now_stamp", return_value=NOW)
        patcher.start()
        self.addCleanup(patcher.stop)

    def offers(self, min_score: int = 6, limit: int = 10) -> dict:
        return queries.new_offers(load_settings(), min_score, limit)

    def ids(self, **kwargs: int) -> list[str]:
        return [o["id"] for o in self.offers(**kwargs)["offers"]]

    def test_open_offers_newest_first(self) -> None:
        self.assertEqual(self.ids(), ["ashby:wonka-systems:w2", "workable:hooli-data:77", "ashby:initech-cloud:x1",
                                      "lever:globex-labs:abc", "greenhouse:acme-rockets:1001"])

    def test_min_score(self) -> None:
        self.assertEqual(self.ids(min_score=8), ["lever:globex-labs:abc", "greenhouse:acme-rockets:1001"])

    def test_limit_shortens_the_list_not_the_total(self) -> None:
        found = self.offers(limit=2)
        self.assertEqual((found["total"], len(found["offers"])), (5, 2))

    def test_no_offers(self) -> None:
        self.assertEqual(self.offers(min_score=10), {"total": 0, "offers": []})

    def test_tracked_and_skipped_jobs_are_left_out(self) -> None:
        with closing(db.connect(self.prep_db)) as conn:
            db.add_application(conn, "Acme Rockets", "Platform Engineer", getjo_job_id="greenhouse:acme-rockets:1001")
            db.record_decision(conn, {"id": "lever:globex-labs:abc"}, "skipped", "location")
            conn.commit()
        self.assertEqual(self.ids(min_score=8), [])

    def test_fixed_columns(self) -> None:
        for offer in self.offers()["offers"]:
            self.assertEqual(set(offer), {"id", "company", "title", "location", "url", "score", "first_seen",
                                          "posted_at", "expires_at"})  # written out: a new column must be a decision

    def test_planted_pay_never_comes_out(self) -> None:
        build_getjo_db(self.getjo_db, [{**j, "description": f"Pay {FAKE_PAY}"} for j in self.fixtures["getjo_jobs"]])
        with closing(db.connect(self.prep_db)) as conn:
            db.add_application(conn, "Acme Rockets", "Platform Engineer", pay=FAKE_PAY)
        found = self.offers()
        self.assertEqual(found["total"], 5)
        self.assertNotIn("123,456", json.dumps(found, ensure_ascii=False))

    def test_both_databases_refuse_writes(self) -> None:
        for conn in (queries.connect_prep_ro(self.prep_db), getjo.connect_ro(self.getjo_db)):
            with closing(conn), self.assertRaisesRegex(sqlite3.OperationalError, "readonly"):
                conn.execute("CREATE TABLE planted (x)")

    def test_missing_prep_db_is_not_created(self) -> None:
        self.prep_db.unlink()
        with self.assertRaises(queries.PrepUnavailable):
            self.offers()
        self.assertFalse(self.prep_db.exists())


class ListApplicationsTest(IsolatedTestCase):
    def setUp(self) -> None:
        super().setUp()
        with closing(db.connect(self.prep_db)) as conn:
            for company, status in (("Acme Rockets", "applied"), ("Globex Labs", "to_apply"), ("Initech", "applied")):
                app_id = db.add_application(conn, company, "Engineer", status=status, pay=FAKE_PAY, notes=FAKE_PAY,
                                            contact="Example Recruiter", next_action=FAKE_PAY)
                conn.execute("UPDATE applications SET updated_at = ? WHERE id = ?", (f"2026-01-0{app_id}", app_id))
            conn.commit()

    def list(self, stage: str) -> dict:
        return queries.list_applications(load_settings(), stage)

    def test_only_that_stage_last_changed_first(self) -> None:
        found = self.list("applied")
        self.assertEqual(found["total"], 2)
        self.assertEqual([a["company"] for a in found["applications"]], ["Initech", "Acme Rockets"])

    def test_no_applications_at_the_stage(self) -> None:
        self.assertEqual(self.list("offer"), {"total": 0, "applications": []})

    def test_fixed_columns(self) -> None:
        self.assertEqual(set(self.list("to_apply")["applications"][0]),
                         {"id", "company", "role", "status", "tier", "link", "date_applied", "last_contact"})

    def test_planted_pay_notes_and_contact_never_come_out(self) -> None:
        text = json.dumps(self.list("applied"), ensure_ascii=False)
        self.assertNotIn("123,456", text)
        self.assertNotIn("Example Recruiter", text)
