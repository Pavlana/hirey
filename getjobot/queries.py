"""What the Hirey MCP server may read: fixed columns, from databases opened read-only.

No MCP here and standard library only, so the data rules are tested without the SDK. Never
returned: pay (applications.pay, the pay gate), job descriptions and message text. Job text
(title, company, location) comes from job boards: it is untrusted and returned as it is.
"""

import sqlite3
from contextlib import closing
from pathlib import Path

from prep import db, getjo
from prep.config import Settings

OFFER_COLUMNS = ("id", "company", "title", "location", "url", "score", "first_seen", "posted_at", "expires_at")
APPLICATION_COLUMNS = ("id", "company", "role", "status", "tier", "link", "date_applied", "last_contact")


class PrepUnavailable(Exception):
    """prep.db does not exist."""


def connect_prep_ro(path: Path) -> sqlite3.Connection:
    """Open prep.db read-only. Not db.connect, which creates the file and changes its schema."""
    if not path.is_file():
        raise PrepUnavailable("Hirey's database was not found")
    conn = sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True, timeout=db.BUSY_TIMEOUT_MS / 1000)
    conn.row_factory = sqlite3.Row
    return conn


def new_offers(settings: Settings, min_score: int, limit: int) -> dict:
    """Open getjo jobs scored `min_score` or more that are neither tracked nor decided, newest first:
    `total` (how many there are) and `offers` (the first `limit`, OFFER_COLUMNS only)."""
    with closing(connect_prep_ro(settings.prep_db)) as prep, closing(getjo.connect_ro(settings.getjo_db)) as jobs:
        found = getjo.matches(jobs, db.excluded_job_ids(prep), min_score)
    offers = [{column: job[column] for column in OFFER_COLUMNS} for job in found[:limit]]
    return {"total": len(found), "offers": offers}


def list_applications(settings: Settings, stage: str) -> dict:
    """The applications at `stage` (a db.APPLICATION_STATUSES value), last changed first: `total` and
    `applications` (APPLICATION_COLUMNS only)."""
    with closing(connect_prep_ro(settings.prep_db)) as prep:
        rows = prep.execute(f"SELECT {', '.join(APPLICATION_COLUMNS)} FROM applications WHERE status = ? "
                            "ORDER BY updated_at DESC, id DESC", (stage,)).fetchall()
    return {"total": len(rows), "applications": [dict(row) for row in rows]}
