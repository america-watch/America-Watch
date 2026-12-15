"""Opt-in historical replay. Only the three source pages and robots are live."""
from datetime import datetime, timedelta
import json
import subprocess
import time
from unittest.mock import Mock, patch

from awne import test_v2 as setup
from awne.collector import feed_items
from awne.editorial import unpack
from awne.fomc import brief
from awne.submission import stage
from awne.render import slug_for
from awne.verified import ORIGIN, original
from awpe.articles import JST, verify_public
from awpe.engine import git, write_json

DATES = ("20240918", "20241107", "20241218")


def replay(fetch=original, pause=time.sleep):
    trial = setup.Trial()
    try:
        trial.setUp()
        # Test fixture uses a temporary bare origin and a mock Buffer.
        remote = trial.root.parent / "remote"
        trial.assertEqual(git(trial.root, "remote", "get-url", "origin").strip(), str(remote))
        trial.assertIsInstance(trial.engine.buffer, Mock)
        trial.public.side_effect = verify_public
        trial.engine.buffer.send.side_effect = [
            {"id": "mock-" + day, "status": "sent"} for day in DATES]
        with patch("awpe.articles.public_matches", side_effect=lambda base, path, expected:
                   git_bytes(trial.root, path) == expected):
            for index, day in enumerate(DATES, 1):
                if index > 1:
                    pause(62)
                yield run_one(trial, day, index, fetch)
    finally:
        trial.doCleanups()


def git_bytes(root, path):
    # Compare published objects from the bare Git remote against local bytes.
    return subprocess.check_output(["git", "show", "main:" + path], cwd=root.parent / "remote")


def run_one(trial, day, index, fetch):
    published = datetime.strptime(day, "%Y%m%d").replace(hour=19, tzinfo=JST)
    now = published + timedelta(hours=7)
    trial.now = int(now.timestamp())
    url = f"{ORIGIN}/newsevents/pressreleases/monetary{day}a.htm"
    rss = (f"<rss><channel><item><title>{setup.TITLE}</title><link>{url}</link>"
           f"<pubDate>{published.isoformat()}</pubDate></item></channel></rss>")
    rows = feed_items(rss, dict(name="Federal Reserve", category="経済・金融・生活"), ORIGIN, now)
    trial.snapshot.update(checked_at=now.isoformat(), candidates=rows)
    return process(trial, day, index, fetch, brief, lambda: now)


def process(trial, day, index, fetch, compose, clock):
    editor = Mock(side_effect=compose)
    bot = trial.connect()
    config = trial.engine.config
    preview = bot.cycle(lambda: trial.inputs, config, editor, clock, fetch)
    if not preview:
        reason = bot.db.execute("SELECT reason FROM events ORDER BY rowid DESC LIMIT 1").fetchone()
        raise RuntimeError(reason[0] if reason else "no_candidate")
    now = clock()
    trial.now = int(now.timestamp())
    item, (row, html) = preview
    cid = item["candidate_id"]
    packet = json.loads(bot.db.execute("SELECT packet FROM jobs WHERE id=?", (cid,)).fetchone()[0])
    write_json(trial.inbox / (slug_for(packet, packet["candidates"][0]) + ".json"), item)
    drafts = trial.root.parent / ("draft-" + day)
    processed = {path.stem for path in (trial.queue / "queue").iterdir()}
    trial.assertEqual(unpack(trial.inbox, drafts, processed=processed, packets={packet["packet_id"]: packet},
                             config=config, now=now), {})
    path = row["path"]
    trial.assertEqual(stage(trial.root, trial.queue, drafts, trial.ledger.data, config, now), ([path], {}))
    trial.engine.run()
    trial.engine.run()
    if trial.ledger.data["articles"][path]["status"] == "unknown":
        trial.assertEqual(trial.engine.buffer.send.call_count, index)
        raise RuntimeError("delivery_unknown")
    if trial.ledger.data["articles"][path]["status"] == "published":
        trial.assertEqual(trial.engine.buffer.send.call_count, index - 1)
        raise RuntimeError("public_verification_pending")
    trial.assertEqual(git_bytes(trial.root, path), html.encode())
    trial.assertEqual(trial.ledger.data["articles"][path]["status"], "sent")
    trial.assertEqual(trial.engine.buffer.send.call_count, index)
    trial.assertIsNone(trial.connect().cycle(lambda: trial.inputs, config, editor, clock, fetch))
    editor.assert_called_once()
    return dict(release=day, jst=row["date"], candidate=cid, edits=editor.call_count,
                local_html_bytes=len(html.encode()), cumulative_mock_sends=index, rerun_sends=0)


if __name__ == "__main__":
    for metric in replay():
        print(json.dumps(metric), flush=True)
