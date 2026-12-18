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

    @patch("awne.collector.get")
    def test_access_hold_stays_off_network_in_collection_and_probe(self, get):
        source = {"name": "Agency", "mode": "access-hold", "feed": "https://example.org/feed",
                  "hold_reason": "robots_disallow"}
        for probe in (False, True):
            status, rows = inspect(source, NOW, probe)
            self.assertEqual(status["feed"], "access-hold")
            self.assertEqual(status["hold_reason"], "robots_disallow")
            self.assertEqual(rows, [])
        get.assert_not_called()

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

    def test_processed_transfer_is_skipped_before_parsing(self):
        inbox = self.site.parent / "editorial"
        inbox.mkdir()
        (inbox / "already-sent.json").write_text("intentionally unreadable")
        (inbox / "new-draft.json").write_text("intentionally unreadable")
        held = unpack(inbox, self.site.parent / "expanded", processed={"already-sent"})
        self.assertEqual(held, {"new-draft.json": "invalid_transfer_json"})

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
        self.assertTrue(enabled("packet-request", flags, "refs/heads/main"))
        disabled_request = dict(flags, packet_request_enabled=False)
        self.assertTrue(enabled("collect", disabled_request, "refs/heads/main"))
        self.assertFalse(enabled("packet-request", disabled_request, "refs/heads/main"))
        self.assertFalse(enabled("packet-request", dict(flags, collect_enabled=False),
                                 "refs/heads/main"))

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

    def test_no_candidate_push_for_timestamp_only_changes(self):
        helper = fixtures.EngineTest()
        helper.setUp()
        self.addCleanup(helper.doCleanups)
        reports = [
            ("03:00", "ok", ["one"]),
            ("04:00", "ok", ["one"]),
            ("05:00", "http_503", ["one"]),
            ("06:00", "http_503", []),
            ("09:00", "http_503", []),
        ]
        heads = []
        for at, status, titles in reports:
            checked = f"2026-12-06T{at}:00+00:00"
            report = {"checked_at": checked, "sources": [{"feed": status}],
                      "candidates": [{"title": title, "fetched_at": checked} for title in titles]}
            with patch("awne.production.collect", side_effect=lambda action, path, site: write_json(path, report)):
                with TemporaryDirectory() as work:
                    collect_and_save(helper.root, Path(work))
            git(helper.root, "fetch", "origin", CANDIDATE_REF)
            heads.append(git(helper.root, "rev-parse", "FETCH_HEAD"))
        self.assertEqual(heads[0], heads[1])
        self.assertEqual(len(set(heads)), 4)

    def test_production_intake_reads_only_the_new_inbox_and_preserves_trial(self):
        helper = fixtures.EngineTest()
        helper.setUp()
        self.addCleanup(helper.doCleanups)
        site = helper.root
        queue_ref = CONFIG["queue_ref"]
        git(site, "push", "origin", f"HEAD:{queue_ref}")
        (site / "awpe").mkdir()
        write_json(site / "awpe/config.json", CONFIG)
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
        self.assertFalse(any("rehearsal" in path for path in files))
        self.assertTrue((inbox / f"{day}-rehearsal.json").is_file())
        accepted_head = git(site, "rev-parse", "FETCH_HEAD")
        # A later recovery scan sees the same inbox, even if the event was delivered twice.
        with TemporaryDirectory() as work:
            receive_drafts(site, Path(work))
        git(site, "fetch", "origin", queue_ref)
        self.assertEqual(git(site, "rev-parse", "FETCH_HEAD"), accepted_head)
        # A later inbox commit has no corresponding event handler invocation.
        # The next recovery scan discovers it directly from the saved inbox.
        missed = day + "-missed-event"
        source = "https://www.example.gov/recovery-source"
        draft, html = submission(helper.queue, slug=missed, date=day, title="定期回復試験",
                                 verified_at=now.isoformat())
        manifest = json.loads((draft / "article.json").read_text())
        for original in manifest["verified_sources"]:
            html = html.replace(original.encode(), source.encode())
        manifest["verified_sources"] = [source]
        write_json(inbox / f"{missed}.json", {"article": manifest, "html": html.decode()})
        git(editor, "add", "editorial")
        git(editor, "commit", "-m", "Save without invoking the event handler")
        git(editor, "push", "origin", "HEAD:refs/heads/awne/editorial-inbox")
        git(site, "fetch", "origin", queue_ref)
        self.assertEqual(git(site, "rev-parse", "FETCH_HEAD"), accepted_head)
        with TemporaryDirectory() as work:
            receive_drafts(site, Path(work))
        git(site, "fetch", "origin", queue_ref)
        recovered = git(site, "ls-tree", "-r", "--name-only", "FETCH_HEAD").splitlines()
        self.assertIn(f"queue/{missed}/article.json", recovered)
        self.assertIn(f"queue/{missed}/article.html", recovered)

    def test_collect_prepares_packet_without_request_branch(self):
        helper = fixtures.EngineTest()
        helper.setUp()
        self.addCleanup(helper.doCleanups)
        site = helper.root
        (site / "awpe").mkdir()
        write_json(site / "awpe/config.json", CONFIG)
        for name, ref in (("queue", CONFIG["queue_ref"]),
                          ("editorial", "refs/heads/awne/editorial-inbox")):
            branch = site.parent / ("seed-" + name)
            git(site, "worktree", "add", "--detach", str(branch), "HEAD")
            (branch / name).mkdir()
            (branch / name / ".keep").write_text("")
            git(branch, "add", name)
            git(branch, "commit", "-m", "Seed empty " + name)
            git(branch, "push", "origin", "HEAD:" + ref)
        def collect_stub(action, path, root):
            now = datetime.now(timezone.utc)
            write_json(path, {"checked_at": now.isoformat(), "sources": [
                {"source": "Example", "feed": "ok"}], "candidates": [
                {"source": "Example", "url": "https://example.org/new", "title": "News",
                 "category": "AI・技術", "published_at": now.isoformat()}]})
        with patch("awne.production.collect", side_effect=collect_stub):
            with TemporaryDirectory() as work:
                collect_and_save(site, Path(work), editor_packet=True)
        git(site, "fetch", "origin", CANDIDATE_REF)
        packet = json.loads(git(site, "show", "FETCH_HEAD:editorial_packet.json"))
        self.assertTrue(packet["can_edit"])
        self.assertNotIn("request_id", packet)
        self.assertEqual(packet["candidates"][0]["url"], "https://example.org/new")
        self.assertEqual(packet["max_submissions"], 1)
        self.assertEqual(set(git(site, "diff-tree", "--root", "--no-commit-id", "--name-only",
                                 "-r", "FETCH_HEAD").splitlines()),
                         {"candidates.json", "editorial_packet.json"})
        self.assertFalse(git(site, "ls-remote", "origin", "refs/heads/awne/packet-requests"))

    def test_packet_intake_recovers_saved_draft_once_from_packet_history(self):
        from datetime import timedelta

        helper = fixtures.EngineTest()
        helper.setUp()
        self.addCleanup(helper.doCleanups)
        site = helper.root
        queue_ref = CONFIG["queue_ref"]
        git(site, "push", "origin", f"HEAD:{queue_ref}")
        (site / "awpe").mkdir()
        write_json(site / "awpe/config.json", CONFIG)
        now = datetime.now(JST)
        day = now.date().isoformat()

        seed = site.parent / "packet-store"
        git(site, "worktree", "add", "--detach", str(seed), "HEAD")
        packet_path = seed / "editorial_packet.json"
        candidates = [
            {"candidate_id": name, "story_id": f"source-{name}", "source": "Example",
             "category": "AI・技術", "published_at": now.isoformat(),
             "url": f"https://example.gov/{name}"}
            for name in ("first", "second")
        ]
        packet = {"packet_id": "valid", "can_edit": True, "max_submissions": 1,
                  "generated_at": now.isoformat(), "date": day, "candidates": candidates,
                  "expires_at": (now + timedelta(minutes=5)).isoformat()}
        for record in (packet, dict(packet, packet_id="newer", candidates=[])):
            write_json(packet_path, record)
            git(seed, "add", packet_path.name)
            git(seed, "commit", "-m", f"Seed packet {record['packet_id']}")
        git(seed, "push", "origin", f"HEAD:{CANDIDATE_REF}")

        editor = site.parent / "editor"
        git(site, "worktree", "add", "--detach", str(editor), "HEAD")
        inbox = editor / "editorial"
        inbox.mkdir()
        for candidate in candidates:
            slug = f"{day}-{candidate['story_id']}"
            write_json(inbox / f"{slug}.json", {
                "packet_id": "valid", "candidate_id": candidate["candidate_id"],
                "title": f"検証原稿 {candidate['candidate_id']}", "summary": "要約", "body": ["本文"],
                "category": candidate["category"], "source_name": candidate["source"],
                "source_published_at": candidate["published_at"], "source_url": candidate["url"],
                "verified_at": now.isoformat(),
            })
        git(editor, "add", "editorial")
        git(editor, "commit", "-m", "Save two drafts for one packet")
        git(editor, "push", "origin", "HEAD:refs/heads/awne/editorial-inbox")

        heads = []
        for _ in range(2):
            with TemporaryDirectory() as work:
                receive_drafts(site, Path(work), editor_packet=True)
            git(site, "fetch", "origin", queue_ref)
            heads.append(git(site, "rev-parse", "FETCH_HEAD"))
        self.assertEqual(heads[0], heads[1])
        files = git(site, "ls-tree", "-r", "--name-only", heads[0], "--", "queue").splitlines()
        self.assertEqual(files, [
            f"queue/{day}-source-first/article.html",
            f"queue/{day}-source-first/article.json",
        ])

        # Exercise the real verifier and publishing code with an isolated Git remote,
        # simulated Pages responses and a Buffer test double.
        from unittest.mock import MagicMock
        from awpe.articles import verify_public
        from awpe.engine import checkout_ref

        checkout_ref(site, helper.queue, queue_ref)
        helper.now = int(now.timestamp())
        helper.public.side_effect = verify_public
        path = f"news/{day}-source-first.html"
        ready = False
        verified_paths = []

        def pages_response(request, timeout):
            requested_path = request.full_url.removeprefix(CONFIG["base_url"])
            response = MagicMock()
            response.status = 200
            response.geturl.return_value = request.full_url
            response.read.return_value = (
                b"stale Pages response" if requested_path == path and not ready
                else (site / requested_path).read_bytes()
            )
            if ready:
                verified_paths.append(requested_path)
            response.__enter__.return_value = response
            return response

        def send(text):
            self.assertEqual(verified_paths[-2:], ["articles.json", path])
            self.assertIn(CONFIG["base_url"] + path, text)
            git(site, "fetch", "origin", CONFIG["ledger_ref"])
            ledger = json.loads(git(site, "show", "FETCH_HEAD:ledger.json"))
            self.assertEqual(ledger["articles"][path]["status"], "in_flight")
            return {"id": "simulated-buffer-id", "status": "sent"}

        helper.engine.buffer.send.side_effect = send
        with patch("awpe.articles.urlopen", side_effect=pages_response):
            helper.engine.run()
            helper.engine.buffer.send.assert_not_called()
            self.assertEqual(helper.ledger.data["articles"][path]["status"], "published")
            ready = True
            helper.now += 1800
            helper.engine.run()
            helper.engine.run()
        helper.engine.buffer.send.assert_called_once()
        self.assertEqual(helper.ledger.data["articles"][path]["status"], "sent")

    def test_packet_request_is_bound_to_head_and_deduplicated(self):
        from awne.production import REQUEST_PATH, REQUEST_REF, read_packet_request

        helper = fixtures.EngineTest()
        helper.setUp()
        self.addCleanup(helper.doCleanups)
        site = helper.root
        request = site / REQUEST_PATH
        request.parent.mkdir()
        request_id = "request-test-01"
        write_json(request, {"purpose": "editorial-packet", "request_id": request_id})
        git(site, "add", REQUEST_PATH)
        git(site, "commit", "-m", "Request packet")
        sha = git(site, "rev-parse", "HEAD")
        git(site, "push", "origin", f"HEAD:{REQUEST_REF}")
        self.assertEqual(read_packet_request(site, sha), request_id)
        with self.assertRaisesRegex(ValueError, "request_commit_superseded"):
            read_packet_request(site, "0" * 40)

        def collect_stub(mode, path, root):
            write_json(path, {"candidates": []})

        with patch("awne.production.collect", side_effect=collect_stub) as collect_mock, patch(
            "awne.production.build_editor_packet",
            return_value={"packet_id": "test", "candidates": [], "hold_reason": "NO_CANDIDATE"},
        ):
            for _ in range(2):
                with TemporaryDirectory() as work:
                    collect_and_save(site, Path(work), editor_packet=True, request_id=request_id)
            collect_mock.assert_called_once()
        git(site, "fetch", "origin", CANDIDATE_REF)
        packet = json.loads(git(site, "show", "FETCH_HEAD:editorial_packet.json"))
        self.assertEqual(packet["request_id"], request_id)
