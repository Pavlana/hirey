"""What the Hirey MCP server may read: fixed columns, from databases opened read-only.

No MCP here and standard library only, so the data rules are tested without the SDK. Never
returned: pay (applications.pay, the pay gate), job descriptions and message text. Job text
(title, company, location) comes from job boards: it is untrusted and returned as it is.
"""

import sqlite3
from contextlib import closing
from pathlib import Path

from prep import criteria, db, getjo, search
from prep.config import Settings

OFFER_COLUMNS = ("id", "company", "title", "location", "url", "score", "first_seen", "posted_at", "expires_at")
APPLICATION_COLUMNS = ("id", "company", "role", "status", "tier", "link", "date_applied", "last_contact")
TOP_OFFER_COLUMNS = ("id", "company", "title", "location", "url", "posted_at", "expires_at")
OFFERS_PER_LIST = 5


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


def new_top_offers(settings: Settings) -> dict:
    """The next offers never sent before, at most OFFERS_PER_LIST: the week's Top 5 first, then More (passed jobs
    scored getjo.LIST_MIN or more, by rank). Only ready ones (_ready), checked against both databases now. Recruiters'
    invitations are left out: the user already has them. Raises criteria.CriteriaMissing."""
    crit = criteria.load(settings)
    with closing(connect_prep_ro(settings.prep_db)) as prep, closing(getjo.connect_ro(settings.getjo_db)) as jobs:
        today = db.today_iso()
        pool = getjo.matches(jobs, db.excluded_job_ids(prep))
        rows = search.evaluate_all(prep, pool + search.invite_jobs(prep), crit, today)
        decided = search.decisions(prep)
        top = search.top_ids(prep, rows, decided, today, settings.top_per_week)
        reserve = search.reserve_ids(rows, decided, settings.top_per_week)
        sent = {o["getjo_job_id"] for o in db.sent_offers(prep)}
        by_id = {r["job"]["id"]: r for r in rows}
        more = [r for r in rows if r["state"] == "passed" and r["job"]["id"] not in top and _scored(r)]
        wanted = [(section, r) for section, group in (("top", [by_id[i] for i in top]), ("more", more))
                  for r in group if _unsent(r, sent)]
        ready = [(section, r) for section, r in wanted if _ready(prep, r["job"])]
        screening = [r for r in rows if r["state"] == "screening" and _unsent(r, sent)
                     and (_scored(r) or r["job"]["id"] in reserve)]
        held = [r for r in rows if r["state"] == "held" and _unsent(r, sent) and _scored(r)]
        offers = [{"section": section, **{column: r["job"][column] for column in TOP_OFFER_COLUMNS},
                   "why": r["why"], "cv_fit": _fit(prep, r["job"]["id"])} for section, r in ready[:OFFERS_PER_LIST]]
    return {"offers": offers, "more_left": len(ready) - len(offers),
            "still_checking": len(screening) + len(wanted) - len(ready), "held": len(held),
            "waiting_decision": sum(1 for j in pool if j["id"] in sent)}


def sent_offers(settings: Settings) -> dict:
    """The last list sent, in its order, with each job's `state` now: waiting (for the user's decision), closed,
    no longer passes, or what the user did with it. Raises criteria.CriteriaMissing."""
    crit = criteria.load(settings)
    with closing(connect_prep_ro(settings.prep_db)) as prep, closing(getjo.connect_ro(settings.getjo_db)) as jobs:
        sent = db.sent_offers(prep)
        last = [o for o in sent if o["list_id"] == sent[-1]["list_id"]]
        known = getjo.jobs_by_id(jobs, {o["getjo_job_id"] for o in last})
        rows = {r["job"]["id"]: r for r in search.evaluate_all(prep, list(known.values()), crit, db.today_iso())}
        decided, excluded, now = search.decisions(prep), db.excluded_job_ids(prep), getjo.now_stamp()
        open_ids = {j["id"] for j in getjo.matches(jobs, excluded)}
        offers = []
        for o in last:
            row = rows.get(o["getjo_job_id"])
            job = row["job"] if row else {"id": o["getjo_job_id"], **{c: o.get(c) for c in TOP_OFFER_COLUMNS[1:]}}
            offers.append({"section": o["section"], **{column: job[column] for column in TOP_OFFER_COLUMNS},
                           "why": row["why"] if row else "", "cv_fit": _fit(prep, job["id"]),
                           "state": _state(job["id"], row, decided, excluded, now)})
    return {"offers": offers, "sent_at": last[0]["sent_at"] if last else None,
            "waiting_decision": sum(1 for o in sent if o["getjo_job_id"] in open_ids)}


def _scored(row: dict) -> bool:
    return (row["job"].get("score") or 0) >= getjo.LIST_MIN


def _unsent(row: dict, sent: set[str]) -> bool:
    return row["job"]["id"] not in sent and db.invite_id_of(row["job"]["id"]) is None


def _ready(prep: sqlite3.Connection, job: dict) -> bool:
    """True when the job's screen, brief, company research and CV fit are all saved."""
    return (job["id"] in db.job_screens(prep) and bool(db.job_briefs(prep, {job["id"]}))
            and db.company_profile(prep, db.company_slug(job["company"] or "")) is not None
            and db.job_fit(prep, job["id"]) is not None)


def _fit(prep: sqlite3.Connection, job_id: str) -> int | None:
    """The CV fit out of 10: shown only, it filters and ranks nothing."""
    fit = db.job_fit(prep, job_id)
    return search.fit_on_ten(fit["score"]) if fit else None


def _state(job_id: str, row: dict | None, decided: dict, excluded: set[str], now: str) -> str:
    if job_id in excluded:
        return decided[job_id]["decision"] if job_id in decided else "tracked"
    if row is None or getjo.job_state(row["job"], now, 0)["closed"]:
        return "closed"
    return "waiting" if row["state"] == "passed" else "no longer passes"
