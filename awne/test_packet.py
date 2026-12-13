from datetime import datetime, timedelta, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from awne.packet import build
from awpe.engine import write_json


class PacketTest(unittest.TestCase):
    def test_packet_excludes_blocked_and_duplicate_sources(self):
        now = datetime(2026, 12, 13, tzinfo=timezone.utc)
        date = now.date().isoformat()
        duplicate = "https://example.org/duplicate"
        with TemporaryDirectory() as directory:
            root = Path(directory)
            inbox = root / "editorial"
            inbox.mkdir()
            (root / "queue").mkdir()
            published = {"path": "news/already.html", "date": date, "title": "Published"}
            write_json(root / "articles.json", [published])
            write_json(inbox / "already.json", {"article": {**published, "verified_sources": [duplicate]}})
            rows = []
            for index, url in enumerate((duplicate, "https://nypost.com/article", "https://example.org/new")):
                rows.append({"url": url, "title": f"Title {index}", "source": "Example",
                             "published_at": now.isoformat(), "category": "AI・技術"})
            snapshot = {"checked_at": now.isoformat(), "candidates": rows,
                        "sources": [{"source": "Example", "feed": "ok"}]}
            packet = build(root, snapshot, inbox, root, {"articles": {}}, now)
            self.assertEqual(packet["unique_today"], 1)
            self.assertEqual(packet["max_submissions"], 1)
            self.assertEqual([row["url"] for row in packet["candidates"]], [rows[-1]["url"]])
            stale = build(root, snapshot, inbox, root, {"articles": {}}, now + timedelta(hours=3))
            self.assertFalse(stale["can_edit"])
            self.assertEqual(stale["hold_reason"], "STALE_CANDIDATE_STORE")
