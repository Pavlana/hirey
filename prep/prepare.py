"""Queue the agent work new job offers need before they can be shown: brief, screen, company research and CV fit.

One brief request per job covers all four: `brief next` prints each part the job still lacks (cli._brief_next). The
dashboard queues on page load (web._queue_briefs) and `python -m prep.cli prepare` without a page; both call
queue_work. Nothing is tracked, no status changes and the week's picks are left alone.
"""

import logging
import sqlite3
from collections.abc import Callable
from contextlib import closing

from prep import assistant, criteria, db, getjo, search
from prep.config import Settings

log = logging.getLogger("prep.prepare")
Ping = Callable[[Settings, int, int | None], object]


def queue_work(settings: Settings, conn: sqlite3.Connection, new: list[dict], opened: list[str],
               reserve: list[str], crit: criteria.Criteria | None, ping: Ping) -> list[str]:
    """Queue job briefs the agent has not been asked for: every new offer scored at least
    brief_auto_min_score, and the job of an open panel (`opened`: an untracked offer, or an open
    application's getjo job), once ever. With a criteria file (Top 5), every new offer plain code does not
    fail instead, the screen and company check with the brief (db.queue_screens), and none for a job it
    fails; `reserve` (search.reserve_ids: jobs scored getjo.READ_FLOOR that could fill the Top 5 when too
    few 6+ jobs can) get theirs the same way. Calls `ping` (assistant.notify_briefs or its background
    version) once when any were added. Returns the job ids queued now."""
    if crit is not None:  # Top 5: no agent work on a job plain code already fails (Staff, Manchester, ...)
        checks = db.company_checks(conn)
        new = [j for j in new if not search.plain_fail(j, checks.get(db.company_slug(j["company"] or "")), crit)]
    wanted = [j["id"] for j in new if (j["score"] or 0) >= settings.brief_auto_min_score]
    wanted += opened
    added = db.queue_missing_briefs(conn, wanted)
    for job_id in opened:  # an offer whose brief was written before job fits: its CV fit, once
        if job_id not in added and db.find_by_job(conn, job_id) is None and db.queue_job_fit(conn, job_id):
            added.append(job_id)
    if crit is not None:  # ... and every other candidate gets its brief, screen and company check
        added += [j for j in db.queue_screens(conn, [j["id"] for j in new] + list(reserve)) if j not in added]
    if added:
        log.info("%d job brief(s) queued", len(added))
        seq = assistant.pick(settings, conn, "research")
        if seq:
            db.assign_briefs(conn, added, seq)
        ping(settings, len(added), seq)
    return added


def prepare(settings: Settings, conn: sqlite3.Connection, today: str, crit: criteria.Criteria | None,
            ping: Ping) -> list[str]:
    """queue_work for getjo's open offers that are not tracked or decided, as New offers' default view does
    it. Returns the job ids queued now. Raises getjo.GetjoUnavailable or sqlite3.Error when getjo cannot be read."""
    with closing(getjo.connect_ro(settings.getjo_db)) as gconn:
        pool = getjo.matches(gconn, db.excluded_job_ids(conn), getjo.READ_FLOOR)
    new = [j for j in pool if j["score"] >= getjo.LIST_MIN]
    reserve = []
    if crit is not None:
        rows = search.evaluate_all(conn, pool + search.invite_jobs(conn), crit, today)
        reserve = search.reserve_ids(rows, search.decisions(conn), settings.top_per_week)
    return queue_work(settings, conn, new, [], reserve, crit, ping)
