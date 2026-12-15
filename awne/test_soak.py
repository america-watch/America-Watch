from datetime import datetime, timedelta, timezone
import json
import sqlite3
from unittest import TestCase
from unittest.mock import Mock

from awne.packet import identity
from awne.soak import stage, tick, INTERVAL
from awne.test_private_trial import ROW


class SoakTest(TestCase):
    def setUp(self):
        self.db = sqlite3.connect(":memory:")
        self.addCleanup(self.db.close)
        self.anchor = datetime(2026, 12, 4, 3, tzinfo=timezone.utc)
        self.reader = Mock(return_value=[ROW])
        self.editor = Mock(return_value=dict(candidate=identity(ROW["url"]), edits=1, local_html_bytes=123,
                                             cumulative_mock_sends=1, rerun_sends=0))

    def step(self, slot):
        return tick(self.db, self.anchor, lambda: self.anchor + timedelta(hours=6*slot),
                    self.reader, self.editor, lambda _: "mock")

    def test_persistent_reservation(self):
        self.assertEqual(self.step(0)["status"], "ok")
        self.assertEqual(self.step(0)["status"], "already_attempted")
        self.assertEqual(self.step(1)["status"], "no_fresh_article")
        self.editor.assert_called_once()

    def test_interruption_never_replays(self):
        self.editor.side_effect = SystemExit
        with self.assertRaises(SystemExit):
            self.step(0)
        self.assertEqual(self.step(0)["status"], "already_attempted")
        self.assertEqual(self.step(1)["status"], "no_fresh_article")
        self.editor.assert_called_once()

    def test_failure_does_not_store_text(self):
        self.editor.side_effect = ValueError("private article")
        self.assertNotIn("private article", json.dumps(self.step(0)))
        self.assertNotIn("private article", str(list(self.db.iterdump())))

    def test_phases_require_elapsed_time(self):
        rows = [(i, i*INTERVAL, "ok") for i in range(19)]
        self.assertEqual(stage(rows[:2]), "pilot")
        self.assertEqual(stage(rows[:3]), "24h")
        self.assertEqual(stage(rows[:6]), "24h")
        self.assertEqual(stage(rows[:7]), "72h")
        self.assertEqual(stage(rows[:-1]), "72h")
        self.assertEqual(stage(rows), "complete")
        self.assertNotEqual(stage(rows[:5]+rows[6:]), "complete")
        self.assertNotEqual(stage(rows[:10]+[(10,10*INTERVAL,"interrupted")]+rows[11:]), "complete")

    def test_no_journal_or_wrong_clock(self):
        with self.assertRaisesRegex(RuntimeError,"journal_missing"):
            self.step(1)
        with self.assertRaisesRegex(RuntimeError,"outside_window"):
            self.step(22)
