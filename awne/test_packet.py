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

    def test_invalid_and_document_hunter_candidates_never_mark_packet_ready(self):
        now = datetime(2026, 12, 18, 12, tzinfo=timezone.utc)
        with TemporaryDirectory() as directory:
            root = Path(directory)
            inbox = root / "editorial"
            inbox.mkdir()
            (root / "queue").mkdir()
            write_json(root / "articles.json", [])
            base = {"source": "Federal Register", "published_at": now.isoformat(),
                    "category": None, "title": "Rule"}
            rows = [dict(base, url=f"https://www.federalregister.gov/documents/{i}")
                    for i in range(8)]
            rows += [
                dict(base, category="経済", url="https://www.federalregister.gov/rule"),
                dict(base, source="Example", category="経済", requires_document_hunter_check=True,
                     url="https://example.org/review"),
                dict(base, source="Example", category="AI・技術", url="http://example.org/insecure"),
                dict(base, source="Example", category="AI・技術", published_at="invalid",
                     url="https://example.org/malformed"),
                dict(base, source="Example", category=" ", url="https://example.org/blank"),
            ]
            snapshot = {"checked_at": now.isoformat(), "candidates": rows,
                        "sources": [{"source": name, "feed": "ok"}
                                    for name in ("Federal Register", "Example")]}
            packet = build(root, snapshot, inbox, root, {"articles": {}}, now)
            self.assertFalse(packet["can_edit"])
            self.assertEqual(packet["max_submissions"], 0)
            self.assertEqual(packet["hold_reason"], "NO_ELIGIBLE_CANDIDATE")
            self.assertEqual(packet["candidate_exclusions"], {
                "invalid_metadata": 11, "document_hunter_review": 2})
            rows.append(dict(base, source="Example", category="AI・技術", title="Valid article",
                             url="https://example.org/valid"))
            ready = build(root, snapshot, inbox, root, {"articles": {}}, now)
            self.assertTrue(ready["can_edit"])
            self.assertEqual([row["url"] for row in ready["candidates"]], ["https://example.org/valid"])

    def test_source_limit_preserves_other_eligible_sources(self):
        now = datetime(2026, 12, 18, 12, tzinfo=timezone.utc)
        with TemporaryDirectory() as directory:
            root = Path(directory)
            inbox = root / "editorial"
            inbox.mkdir()
            (root / "queue").mkdir()
            write_json(root / "articles.json", [])
            rows = [{"source": "Example", "category": "AI・技術", "title": f"Article {i}",
                     "published_at": (now - timedelta(minutes=i)).isoformat(),
                     "url": f"https://example.org/{i}"} for i in range(8)]
            rows.append(dict(rows[-1], source="Another", title="Different article",
                             url="https://another.example/article"))
            snapshot = {"checked_at": now.isoformat(), "candidates": rows,
                        "sources": [{"source": name, "feed": "ok"}
                                    for name in ("Example", "Another")]}
            ready = build(root, snapshot, inbox, root, {"articles": {}}, now)
            self.assertTrue(ready["can_edit"])
            self.assertEqual([row["source"] for row in ready["candidates"]],
                             ["Example", "Example", "Another"])
            self.assertEqual(ready["candidate_exclusions"]["source_limit"], 6)

    def test_lightweight_inbox_renders_and_validates_for_awpe(self):
        from awne.editorial import unpack
        from awne.render import slug_for
        from awpe.articles import read_submission

        now = datetime(2026, 12, 13, tzinfo=timezone.utc)
        candidate = {"candidate_id": "example", "story_id": "source-example",
                     "category": "AI・技術", "source": "Example",
                     "published_at": now.isoformat(), "url": "https://example.org/source"}
        packet = {"packet_id": "test", "date": now.date().isoformat(), "can_edit": True,
                  "max_submissions": 1, "generated_at": now.isoformat(),
                  "expires_at": (now + timedelta(hours=1)).isoformat(), "candidates": [candidate]}
        config = {"base_url": "https://example.org/", "site_name": "America Watch",
                  "twitter_site": "@watch_americaJP"}
        item = {"packet_id": "test", "candidate_id": "example", "category": "AI・技術",
                "title": "見出し & 説明", "summary": "原稿の要約", "body": ["本文 <script>"],
                "source_name": "Example", "source_url": candidate["url"],
                "source_published_at": now.isoformat(), "verified_at": now.isoformat()}
        slug = slug_for(packet, candidate)
        with TemporaryDirectory() as directory:
            root = Path(directory)
            inbox = root / "editorial"
            inbox.mkdir()
            transfer = inbox / f"{slug}.json"
            write_json(transfer, item)
            drafts = root / "drafts"
            self.assertEqual(unpack(inbox, drafts, packets={"test": packet}, config=config, now=now), {})
            row, html, story = read_submission(drafts / slug, config, now.date())
            self.assertEqual((row["title"], story), (item["title"], candidate["story_id"]))
            self.assertIn(b"&lt;script&gt;", html)
            expired = unpack(inbox, root / "expired", packets={"test": packet}, config=config,
                             now=now + timedelta(hours=1))
            self.assertEqual(expired[transfer.name], "packet_expired")
            write_json(transfer, dict(item, source_url="https://example.org/other"))
            wrong = unpack(inbox, root / "wrong", packets={"test": packet}, config=config, now=now)
            self.assertEqual(wrong[transfer.name], "candidate_source_mismatch")
