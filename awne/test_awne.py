from datetime import datetime, timezone
from unittest.mock import patch

from awpe.articles import JST
from awpe.engine import git, write_json
from awpe import test_engine as fixtures
from awpe.test_engine import CONFIG, PATH, ROW, SLUG, submission
from awne.collector import consolidate, federal_register_items, feed_items, inspect, normalized, source_identity
from awne.submission import stage, push_staged
from awne.editorial import unpack

import unittest

NOW = datetime(2026, 12, 4, 12, tzinfo=JST)


class CollectorTest(unittest.TestCase):
    def test_tracking_removed_and_expired_candidates_dropped(self):
        body = b"""<rss version="2.0"><channel>
        <item><title>First</title><link>https://example.org/report?utm_source=rss&amp;id=2</link>
        <pubDate>Fri, 04 Dec 2026 02:30:00 GMT</pubDate></item>
        <item><title>Copy</title><link>https://example.org/report?id=2#feed</link>
        <pubDate>Fri, 04 Dec 2026 02:30:00 GMT</pubDate></item>
        <item><title>Older</title><link>https://example.org/old</link>
        <pubDate>Mon, 30 Nov 2026 02:30:00 GMT</pubDate></item></channel></rss>"""
        now = NOW.astimezone(timezone.utc)
        rows = feed_items(body, {"name": "Agency"}, "https://example.org/", now)
        self.assertEqual([r["url"] for r in consolidate(rows, now)], ["https://example.org/report?id=2"])
        self.assertEqual(normalized("https://EXAMPLE.org/a?gclid=x"), "https://example.org/a")

    def test_federal_register_pdf_and_article_share_source_identity(self):
        pdf = "https://public-inspection.federalregister.gov/2026-24517.pdf"
        html = "https://www.federalregister.gov/documents/2026/12/03/2026-24517/rule"
        self.assertEqual(source_identity(pdf), source_identity(html))
        self.assertNotEqual(source_identity(pdf), source_identity("https://example.com/2026-24517.pdf"))

    def test_federal_register_is_date_only_and_requires_overlap_review(self):
        body = b"""{"results":[
          {"type":"Rule","title":"A final rule","publication_date":"2026-12-03",
           "html_url":"https://www.federalregister.gov/documents/example"},
          {"type":"Notice","title":"A notice","publication_date":"2026-12-03",
           "html_url":"https://www.federalregister.gov/documents/notice"}
        ]}"""
        items = federal_register_items(body, {"name": "Federal Register"}, NOW)
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0]["publication_precision"], "date")
        self.assertTrue(items[0]["requires_document_hunter_check"])
        self.assertEqual(items[0]["status"], "unverified")

    @patch("awne.collector.get", side_effect=TimeoutError)
    def test_feed_timeout_is_isolated_and_retried(self, get):
        state, rows = inspect({"name": "Agency", "mode": "collect", "feed": "https://example.org/feed"}, NOW, False)
        self.assertEqual(state["feed"], "TimeoutError")
        self.assertEqual(rows, [])
        self.assertEqual(get.call_count, 2)


class IntakeTest(unittest.TestCase):
    def setUp(self):
        helper = fixtures.EngineTest()
        helper.setUp()
        self.addCleanup(helper.doCleanups)
        self.site = helper.root
        self.drafts = helper.queue
        self.ledger = helper.ledger.data
        self.queue = self.site.parent / "queue-worktree"
        git(self.site, "worktree", "add", "--detach", str(self.queue), "HEAD")
        git(self.queue, "push", "origin", "HEAD:refs/heads/awne/rehearsal")

    def test_atomic_and_idempotent_handoff(self):
        folder, _ = submission(self.drafts)
        accepted, held = stage(self.site, self.queue, folder.parent, self.ledger, CONFIG, NOW)
        self.assertEqual(accepted, [PATH])
        self.assertFalse(held)
        push_staged(self.queue, "refs/heads/awne/rehearsal")
        changed = git(self.queue, "diff", "--name-only", "HEAD^", "HEAD").splitlines()
        self.assertEqual(len(changed), 3)
        self.assertIn(f"queue/{SLUG}/article.html", changed)
        self.assertIn(f"queue/{SLUG}/article.json", changed)
        self.assertFalse(stage(self.site, self.queue, folder.parent, self.ledger, CONFIG, NOW)[0])
        self.assertTrue(folder.is_dir())

    def test_single_transfer_expands_and_validates(self):
        folder, html = submission(self.drafts)
        inbox = self.site.parent / "editorial"
        inbox.mkdir()
        transfer = inbox / f"{SLUG}.json"
        import json
        write_json(transfer, {"article": json.loads((folder / "article.json").read_text()),
                              "html": html.decode()})
        expanded = self.site.parent / "expanded"
        (inbox / "invalid.json").write_text("{")
        self.assertEqual(unpack(inbox, expanded), {"invalid.json": "invalid_transfer_json"})
        self.assertEqual(stage(self.site, self.queue, expanded, self.ledger, CONFIG, NOW)[0], [PATH])
        self.assertTrue(transfer.is_file())

    def test_bad_sources_and_daily_limit(self):
        folder, _ = submission(self.drafts, verified_sources=[])
        accepted, held = stage(self.site, self.queue, folder.parent, self.ledger, CONFIG, NOW)
        self.assertEqual(held[SLUG], "missing_verified_sources")
        self.assertFalse(accepted)
        write_json(self.site / "articles.json", [ROW | {"path": f"archive.html#{i}"} for i in range(12)])
        self.assertFalse(stage(self.site, self.queue, folder.parent, self.ledger, CONFIG, NOW)[0])

    def test_malformed_manifest_and_bad_metadata_are_held(self):
        folder, html = submission(self.drafts)
        (folder / "article.json").write_text("{bad JSON")
        self.assertEqual(stage(self.site, self.queue, folder.parent, self.ledger, CONFIG, NOW)[1][SLUG],
                         "JSONDecodeError")
        submission(self.drafts)
        (folder / "article.html").write_bytes(html.replace(b"og:title", b"unexpected:title"))
        self.assertEqual(stage(self.site, self.queue, folder.parent, self.ledger, CONFIG, NOW)[1][SLUG],
                         "invalid_social_metadata")

    def test_conflicting_push_preserves_draft_and_can_restage(self):
        folder, _ = submission(self.drafts)
        rival = self.site.parent / "rival"
        git(self.site, "worktree", "add", "--detach", str(rival), "HEAD")
        git(rival, "commit", "--allow-empty", "-m", "Concurrent queue update")
        push_staged(rival, "refs/heads/awne/rehearsal")
        stage(self.site, self.queue, folder.parent, self.ledger, CONFIG, NOW)
        with self.assertRaisesRegex(RuntimeError, "git_push_failed"):
            push_staged(self.queue, "refs/heads/awne/rehearsal")
        self.assertTrue((folder / "article.json").is_file())
        git(self.queue, "fetch", "origin", "refs/heads/awne/rehearsal")
        git(self.queue, "reset", "--hard", "FETCH_HEAD")
        self.assertEqual(stage(self.site, self.queue, folder.parent, self.ledger, CONFIG, NOW)[0], [PATH])
        push_staged(self.queue, "refs/heads/awne/rehearsal")
