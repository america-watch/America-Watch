"""One private, isolated rehearsal tick. No scheduling or production writes."""
import argparse
from datetime import datetime, timedelta
import io
import json
from pathlib import Path
import sqlite3
import unittest

from awne import nasa
from awne.collector import MAX_AGE, FetchError, feed_items, get
from awne.packet import identity
from awne.private_trial import private_terminal, run, utc
from awne.verified import approved_origin
from awpe.articles import JST

INTERVAL = 6 * 3600
CHECKS = (
    "awne.test_private_trial.PrivateTest.test_mock_private_delivery",
    "awne.test_v2.Trial.test_crash_lease_and_recovery",
    "awne.test_v2.Trial.test_virtual_three_days",
    "awne.test_replay.ReplayTest.test_restricted_article_never_reaches_staging",
    "awne.test_replay.ReplayTest.test_unknown_delivery_reconciles_from_history",
    "awne.test_publication.PublicationTest.test_conflict_loses_last_slot",
    "awne.test_publication.PublicationTest.test_lost_main_ack_recovers_from_remote",
    "awne.test_publication.PublicationTest.test_day_boundary",
)


def exercise(slot):
    names = [CHECKS[0], CHECKS[1 + slot % (len(CHECKS) - 1)]]
    suite = unittest.defaultTestLoader.loadTestsFromNames(names)
    result = unittest.TextTestRunner(stream=io.StringIO()).run(suite)
    if not result.wasSuccessful() or result.testsRun != 2 or result.skipped:
        raise RuntimeError("isolated_check_failed")
    return names[-1].split(".")[-1]


def live_rows(now):
    feed = "https://www.justice.gov/news/rss"
    body, url = get(feed)
    if url != feed:
        raise FetchError("unexpected_feed")
    rows = feed_items(body, dict(name="Department of Justice", category="政治・選挙・司法",
                                 path_prefix="/opa/pr/"), url, now)
    return nasa.candidates(now) + [r for r in rows if r["published_at"]]


def stage(rows):
    """Use actual recorded intervals. A missed slot or failure resets continuous coverage."""
    phase, count, start, last = "pilot", 0, None, None
    for slot, when, status in rows:
        if last is not None and (slot != last + 1 or when < previous or when - previous > INTERVAL + 3600):
            start, count = None, 0
        last, previous = slot, when
        if status != "ok":
            start, count = None, 0
            continue
        if phase == "pilot":
            count += 1
            if count == 3:
                phase, start = "24h", when
        elif start is None:
            start = when
        elif phase == "24h" and when - start >= 86400:
            phase, start = "72h", when
        elif phase == "72h" and when - start >= 3 * 86400:
            return "complete"
    return phase


def tick(db, anchor, clock=utc, collect=live_rows, editor=run, checks=exercise):
    if anchor.tzinfo is None:
        raise ValueError("missing_timezone")
    now = clock()
    delay = (now - anchor).total_seconds()
    slot = int((delay + 300) // INTERVAL)
    if not 0 <= slot < 22 or not -300 <= delay - slot * INTERVAL <= 3600:
        raise RuntimeError("outside_window")
    with db:
        db.execute("CREATE TABLE IF NOT EXISTS profile(id INTEGER PRIMARY KEY, anchor REAL)")
        db.execute("INSERT OR IGNORE INTO profile VALUES(1, ?)", (anchor.timestamp(),))
        if db.execute("SELECT anchor FROM profile WHERE id=1").fetchone()[0] != anchor.timestamp():
            raise RuntimeError("journal_anchor_mismatch")
    db.execute("""CREATE TABLE IF NOT EXISTS ticks(
        slot INTEGER PRIMARY KEY, started REAL, status TEXT, candidate TEXT UNIQUE,
        check_name TEXT, finished REAL, bytes INTEGER)""")
    def history():
        return db.execute("SELECT slot,started,status FROM ticks ORDER BY slot").fetchall()
    with db:
        db.execute("BEGIN IMMEDIATE")
        prior = history()
        phase = stage(prior)
        if phase == "complete":
            return dict(phase=phase, status="finished")
        if slot > 0 and not prior:
            raise RuntimeError("journal_missing")
        if prior and slot <= prior[-1][0]:
            return dict(phase=phase, status="already_attempted", slot=slot)
        db.execute("INSERT INTO ticks(slot,started,status) VALUES(?,?,'interrupted')", (slot, now.timestamp()))
    info = dict(slot=slot, phase=phase, jst=now.astimezone(JST).isoformat(), delay_seconds=int(delay - slot * INTERVAL))
    try:
        check = checks(slot)
        with db:
            db.execute("UPDATE ticks SET check_name=? WHERE slot=?", (check, slot))
        info["check"] = check
        used = {r[0] for r in db.execute("SELECT candidate FROM ticks WHERE candidate IS NOT NULL")}
        available = []
        for row in collect(now):
            try:
                approved_origin(row)
            except (ValueError, FetchError):
                continue
            if (timedelta(0) <= now - datetime.fromisoformat(row["published_at"]) <= MAX_AGE
                    and identity(row["url"]) not in used):
                available.append(row)
        if not available:
            raise RuntimeError("no_fresh_article")
        candidate = max(available, key=lambda r: datetime.fromisoformat(r["published_at"]))
        cid = identity(candidate["url"])
        with db:
            db.execute("UPDATE ticks SET candidate=? WHERE slot=?", (cid, slot))
        result = editor([candidate])
        if (result["candidate"] != cid or result["edits"] != 1
                or result["cumulative_mock_sends"] != 1 or result["rerun_sends"] != 0):
            raise RuntimeError("delivery_mismatch")
        status, size = "ok", result["local_html_bytes"]
        info.update(candidate=cid, source=candidate["source"], html_bytes=size, mock_sends=1)
    except (RuntimeError, ValueError, OSError, FetchError, AssertionError) as exc:
        safe = {"no_fresh_article", "delivery_mismatch", "isolated_check_failed",
                "unsupported_number", "incomplete_or_restricted", "sentence_mismatch",
                "robots_hold", "missing_charge_status", "invalid_copy", "missing_presumption",
                "unsupported_release", "unexpected_markup", "date_mismatch"}
        status, size = (str(exc) if str(exc) in safe else type(exc).__name__), None
    with db:
        db.execute("UPDATE ticks SET status=?,finished=?,bytes=? WHERE slot=?",
                   (status, clock().timestamp(), size, slot))
    info.update(status=status, next_phase=stage(history()), recorded=len(history()))
    return info


if __name__ == "__main__":
    private_terminal()
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("anchor", type=datetime.fromisoformat)
    parser.add_argument("journal", type=Path)
    args = parser.parse_args()
    if Path.cwd().resolve() in args.journal.resolve().parents:
        raise SystemExit("journal_must_be_outside_checkout")
    if args.journal.is_symlink():
        raise SystemExit("unexpected_symlink")
    con = sqlite3.connect(args.journal)
    try:
        print(json.dumps(tick(con, args.anchor)), flush=True)
    finally:
        con.close()
