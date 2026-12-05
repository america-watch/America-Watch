from datetime import datetime, timezone
import json
from tempfile import TemporaryDirectory
from unittest.mock import patch

from awpe.articles import JST
from awpe.engine import git, write_json
from awpe import test_engine as fixtures
from awpe.test_engine import CONFIG, PATH, ROW, SLUG, submission
from awne.collector import consolidate, federal_register_items, feed_items, inspect, normalized, source_identity
from awne.submission import stage, push_staged
from awne.editorial import unpack
from awne.production import CANDIDATE_REF, collect_and_save, enabled, receive_drafts

import unittest
from pathlib import Path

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


class ProductionTest(unittest.TestCase):
    def test_production_gate_keeps_each_job_independent(self):
        flags = {"collect_enabled": True, "intake_enabled": False}
        self.assertTrue(enabled("collect", flags, "refs/heads/main"))
        self.assertFalse(enabled("intake", flags, "refs/heads/main"))
        self.assertFalse(enabled("collect", flags, "refs/heads/awne/production-review"))
        self.assertFalse(enabled("collect", {"collect_enabled": "true"}, "refs/heads/main"))

    def test_candidate_store_initializes_and_keeps_previous_snapshot(self):
        helper = fixtures.EngineTest()
        helper.setUp()
        self.addCleanup(helper.doCleanups)
        def collect(action, path, site):
            self.assertEqual(action, "collect")
            self.assertEqual(site, helper.root)
            prior = json.loads(path.read_text()) if path.exists() else {"candidates": []}
            write_json(path, {"candidates": prior["candidates"] + ["new"]})
        with patch("awne.production.collect", side_effect=collect):
            for attempt in range(2):
                with TemporaryDirectory() as work:
                    collect_and_save(helper.root, Path(work))
        git(helper.root, "fetch", "origin", CANDIDATE_REF)
        self.assertEqual(json.loads(git(helper.root, "show", "FETCH_HEAD:candidates.json")),
                         {"candidates": ["new", "new"]})

    def test_production_intake_reads_only_the_new_inbox_and_preserves_trial(self):
        helper = fixtures.EngineTest()
        helper.setUp()
        self.addCleanup(helper.doCleanups)
        site = helper.root
        queue_ref = CONFIG["queue_ref"]
        git(site, "push", "origin", f"HEAD:{queue_ref}")
        (site / "awpe").mkdir()
        write_json(site / "awpe/config.json", CONFIG | {"stock_expiry_enabled": True})
        editor = site.parent / "editor"
        git(site, "worktree", "add", "--detach", str(editor), "HEAD")
        inbox = editor / "editorial"
        inbox.mkdir()
        now = datetime.now(JST)
        day = now.date().isoformat()
        examples = [(day + "-real-test", "入稿試験記事", ()),
                    (day + "-rehearsal", "隔離試験用・公開禁止", ("隔離試験",))]
        for slug, title, markers in examples:
            draft, html = submission(helper.queue, slug=slug, date=day, title=title, verified_at=now.isoformat())
            body = html.decode() + "".join(f"<p>{marker}</p>" for marker in markers)
            write_json(inbox / f"{slug}.json", {"article": json.loads((draft / "article.json").read_text()), "html": body})
        git(editor, "add", "editorial")
        git(editor, "commit", "-m", "Seed editorial envelopes")
        git(editor, "push", "origin", "HEAD:refs/heads/awne/editorial-inbox")
        with TemporaryDirectory() as work:
            receive_drafts(site, Path(work))
        git(site, "fetch", "origin", queue_ref)
        files = git(site, "ls-tree", "-r", "--name-only", "FETCH_HEAD").splitlines()
        self.assertIn(f"queue/{day}-real-test/article.html", files)
        self.assertIn(f"queue/{day}-real-test/article.json", files)
        queued = json.loads(git(site, "show", f"FETCH_HEAD:queue/{day}-real-test/article.json"))
        self.assertIn("stock_saved_at", queued)
        self.assertFalse(any("rehearsal" in path for path in files))
        self.assertTrue((inbox / f"{day}-rehearsal.json").is_file())

class StockExpiryTest(unittest.TestCase):
    def test_first_git_save_sets_expiry_and_edit_does_not_extend_it(self):
        from datetime import timedelta
        from awpe.articles import stock_expiry

        with TemporaryDirectory() as directory:
            repo = Path(directory)
            inbox = repo / "editorial"
            inbox.mkdir()
            git(repo, "init", "-q")
            git(repo, "config", "user.name", "Test")
            git(repo, "config", "user.email", "test@example.org")
            path = inbox / "stock.json"
            write_json(path, {"article": {"stock_saved_at": "untrusted"}, "html": "first"})
            git(repo, "add", ".")
            git(repo, "commit", "-qm", "first save", env={"GIT_COMMITTER_DATE": NOW.isoformat()})
            write_json(path, {"article": {}, "html": "edited"})
            git(repo, "commit", "-qam", "edit", env={"GIT_COMMITTER_DATE": (NOW + timedelta(hours=2)).isoformat()})
            drafts = repo / "expanded"
            self.assertEqual(unpack(inbox, drafts, track_stock=True), {})
            row = json.loads((drafts / "stock" / "article.json").read_text())
            self.assertEqual(stock_expiry(row), (NOW + timedelta(hours=8)).timestamp())
