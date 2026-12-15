"""Publication races, isolated bare origin and fake delivery only."""
import json
from unittest import TestCase
from unittest.mock import patch

from awne.publication import GuardedEngine
from awpe import test_engine as fx
from awpe.engine import git, write_json, stage_publication, GitFailure


class PublicationTest(TestCase):
    history = fx.EngineTest.history

    def setUp(self):
        with patch.object(fx, "Engine", GuardedEngine):
            fx.EngineTest.setUp(self)
        self.remote = self.root.parent / "remote"

    def remote_rows(self):
        return json.loads(git(self.remote, "show", "main:articles.json"))

    def advance(self, count, title=None):
        write_json(self.root / "articles.json", [
            dict(fx.ROW, title=title or f"先行記事{i}", path=f"news/prior-{i}.html")
            for i in range(count)])
        git(self.root, "commit", "-am", f"competing publisher {count}")
        git(self.root, "push", "origin", "main")

    def assert_blocked(self, reason):
        self.assertEqual(self.ledger.data["articles"][fx.PATH]["reason"], reason)
        self.assertNotIn(fx.PATH, [x["path"] for x in self.remote_rows()])
        self.engine.buffer.send.assert_not_called()

    def test_limit_after_admission(self):
        fx.submission(self.queue)
        self.engine.admissions(1)
        self.advance(12)
        self.engine.run()
        self.assertEqual(len(self.remote_rows()), 12)
        self.assert_blocked("publication_daily_limit")

    def test_two_staged_one_slot(self):
        self.advance(11)
        fx.submission(self.queue)
        fx.submission(self.queue, slug=fx.SLUG+"-second", title="別件")
        self.engine.run()
        self.assertEqual(len(self.remote_rows()), 12)
        self.engine.buffer.send.assert_called_once()
        self.assertEqual(self.ledger.data["articles"][f"news/{fx.SLUG}-second.html"]["reason"],
                         "publication_daily_limit")

    def test_same_topic_appears_after_staging(self):
        fx.submission(self.queue, title="FRBが0.25ポイントの利下げ")
        self.engine.admissions(1)
        self.advance(1, "Federal Reserve cuts rates by 25 basis points")
        self.engine.run()
        self.assert_blocked("publication_possible_duplicate")

    def test_source_published_under_other_path(self):
        fx.submission(self.queue)
        self.engine.admissions(1)
        stage_publication(self.root, [(dict(fx.ROW, title="別見出し", path="news/other.html"),
                                      f'<a href="{fx.SOURCE}?utm_source=x">source</a>'.encode())])
        self.engine.run()
        self.assert_blocked("publication_duplicate_source")

    def test_recovery_even_at_limit(self):
        self.advance(11)
        _, content = fx.submission(self.queue)
        self.engine.admissions(1)
        stage_publication(self.root, [(fx.ROW, content)])
        before = git(self.remote, "rev-parse", "main")
        self.engine.run()
        self.engine.run()
        self.assertEqual(git(self.remote, "rev-parse", "main"), before)
        self.engine.buffer.send.assert_called_once()

    def test_day_boundary(self):
        fx.submission(self.queue)
        self.now += 12 * 3600 - 30
        self.engine.run()
        self.assert_blocked("jst_boundary")
        self.now += 130
        self.engine.run()
        self.assert_blocked("publication_day_changed")

    def race(self, counts):
        def competing_push(root, entries):
            if counts:
                self.advance(counts.pop(0))
            stage_publication(root, entries)
        fx.submission(self.queue)
        with patch("awpe.engine.stage_publication", side_effect=competing_push) as stage:
            self.engine.run()
            return stage.call_count

    def test_conflict_loses_last_slot(self):
        self.assertEqual(self.race([12]), 1)
        self.assert_blocked("publication_daily_limit")
        self.assertFalse((self.root / fx.PATH).exists())

    def test_conflict_retries_once_if_room(self):
        self.assertEqual(self.race([1]), 2)
        self.assertEqual(len(self.remote_rows()), 2)
        self.engine.buffer.send.assert_called_once()

    def test_two_conflicts_leave_durable_staging(self):
        with self.assertRaises(GitFailure):
            self.race([1, 2])
        saved = json.loads(git(self.remote, "show", fx.CONFIG["ledger_ref"] + ":ledger.json"))
        self.assertEqual(saved["articles"][fx.PATH]["status"], "staged")
        self.engine.buffer.send.assert_not_called()
        self.assertFalse((self.root / fx.PATH).exists())
        self.engine.run()
        self.engine.buffer.send.assert_called_once()

    def test_ledger_changes_before_publication(self):
        fx.submission(self.queue)
        self.engine.admissions(1)
        ref = fx.CONFIG["ledger_ref"]
        previous = git(self.remote, "rev-parse", ref)
        tree = git(self.remote, "rev-parse", ref + "^{tree}")
        commit = git(self.root, "commit-tree", tree, "-p", previous, stdin="other runner\n")
        git(self.root, "push", "origin", commit + ":" + ref)
        with self.assertRaisesRegex(RuntimeError, "ledger_advanced"):
            self.engine.run()
        self.assertEqual(self.remote_rows(), [])
        self.engine.buffer.send.assert_not_called()

    def test_lost_main_ack_recovers_from_remote(self):
        fx.submission(self.queue)
        def lost_ack(root, entries):
            stage_publication(root, entries)
            raise GitFailure("push", "connection reset")
        with patch("awpe.engine.stage_publication", side_effect=lost_ack), self.assertRaises(GitFailure):
            self.engine.run()
        self.engine.buffer.send.assert_not_called()
        self.assertFalse((self.root / fx.PATH).exists())
        self.assertEqual(len(self.remote_rows()), 1)
        before = git(self.remote, "rev-parse", "main")
        self.engine.run()
        self.engine.run()
        self.engine.buffer.send.assert_called_once()
        self.assertEqual(git(self.remote, "rev-parse", "main"), before)

    def test_clock_rolls_over_during_screening(self):
        fx.submission(self.queue)
        self.engine.admissions(1)
        screen = self.engine._screen
        def delayed(paths):
            checked = screen(paths)
            self.now += 24 * 3600
            return checked
        with patch.object(self.engine, "_screen", side_effect=delayed):
            self.engine.run()
        self.assert_blocked("publication_day_changed")
