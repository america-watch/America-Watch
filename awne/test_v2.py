from datetime import datetime, timedelta
import json
import unittest
from unittest.mock import Mock, patch

from awne.collector import feed_items, FetchError
from awne.v2 import Rehearsal, check_copy, similar
from awne.verified import original, ORIGIN
from awne.render import slug_for
from awne.publication import GuardedEngine
from awne.editorial import unpack
from awne.submission import stage
from awpe import test_engine as fixture
from awpe.engine import git, write_json
from awpe.articles import JST

TITLE = "Federal Reserve issues FOMC statement"
URL = ORIGIN + "/newsevents/pressreleases/monetary20261204a.htm"
PAGE = (f"<title>Federal Reserve Board - {TITLE}</title><svg><title>Lock</title></svg>"
        '<div id="article"><p class="article__time">December 4, 2026</p><div class="col-xs-12 col-sm-8 col-md-8">'
        '<p>Test fixture. ' + 'Synthetic data. ' * 35 + '</p><p>Voting for the test.</p></div></div>')
COPY = dict(title="隔離試験の結果", summary="試験用の要約", body=["試験用の本文です。"])


def fetch(row):
    return original(row, lambda url: "" if url.endswith("robots.txt") else PAGE)


class Trial(unittest.TestCase):
    history = fixture.EngineTest.history

    def setUp(self):
        with patch.object(fixture, "Engine", GuardedEngine):
            fixture.EngineTest.setUp(self)
        self.at = datetime.fromtimestamp(self.now, JST)
        self.queue.mkdir()
        git(self.queue, "init")
        git(self.queue, "config", "user.name", "Test")
        git(self.queue, "config", "user.email", "test@example.org")
        (self.queue / "queue").mkdir()
        self.inbox = self.root.parent / "editorial"
        self.inbox.mkdir()
        rss = (f"<rss><channel><item><title>{TITLE}</title><link>{URL}</link>"
               f"<pubDate>{self.at.isoformat()}</pubDate></item></channel></rss>")
        rows = feed_items(rss, dict(name="Federal Reserve", category="経済"), ORIGIN, self.at)
        self.snapshot = dict(checked_at=self.at.isoformat(), candidates=rows,
                             sources=[dict(source="Federal Reserve", feed="ok")])
        self.inputs = self.root, self.snapshot, self.inbox, self.queue, self.ledger.data
        self.path = self.root.parent / "test.sqlite"
        self.bot = self.connect()

    def connect(self):
        bot = Rehearsal(self.path)
        self.addCleanup(bot.db.close)
        return bot

    def test_pipeline(self):
        packet, text = self.bot.prepare(self.inputs, self.at, fetch)
        self.assertNotIn("Synthetic", json.dumps(packet))
        row, = packet["candidates"]
        cid = row["candidate_id"]
        editor = Mock(return_value=COPY)
        item = self.bot.edit(packet, text, editor, lambda: self.at)
        with patch("awne.v2.render", side_effect=OSError), self.assertRaises(OSError):
            self.bot.validate(cid, self.inputs, fixture.CONFIG, self.at)
        bot = self.connect()
        self.assertEqual(bot.edit(packet, None, editor, lambda: self.at), item)
        editor.assert_called_once()
        _, (manifest, html) = bot.validate(cid, self.inputs, fixture.CONFIG, self.at)
        self.assertNotIn(b"Synthetic", self.path.read_bytes())
        self.assertIn("全文翻訳ではありません", html)
        write_json(self.inbox / (slug_for(packet, row) + ".json"), item)
        drafts = self.root.parent / "drafts"
        self.assertEqual(unpack(self.inbox, drafts, packets={packet["packet_id"]:packet},
                                config=fixture.CONFIG, now=self.at), {})
        self.assertEqual(stage(self.root, self.queue, drafts, self.ledger.data, fixture.CONFIG, self.at),
                         ([manifest["path"]], {}))
        self.engine.run()
        self.engine.run()
        self.engine.buffer.send.assert_called_once()
        self.assertEqual(self.ledger.data["articles"][manifest["path"]]["status"], "sent")
        self.assertFalse(bot.prepare(self.inputs, self.at, fetch)[0]["can_edit"])

    def test_robots_paywall_and_exclusions(self):
        row = self.snapshot["candidates"][0]
        request = Mock(return_value="User-agent: *\nDisallow: /")
        with self.assertRaisesRegex(FetchError, "robots_hold"):
            original(row, request)
        request.assert_called_once()
        for page in ("<p>snippet</p>", PAGE.replace("December 4", "December 5"), PAGE.replace("Voting", "subscribe to Voting")):
            with self.assertRaises(FetchError):
                original(row, Mock(side_effect=["", page]))
        with self.assertRaises(FetchError):
            original(dict(row, url="https://nypost.com/a"), request)
        request.assert_called_once()

    def test_no_snippet_fallback(self):
        packet, text = self.bot.prepare(self.inputs, self.at, Mock(side_effect=TimeoutError))
        self.assertEqual(packet["hold_reason"], "NO_VERIFIED_BODY")
        self.assertIsNone(text)
        blocked = Mock()
        self.bot.prepare(self.inputs, self.at, blocked)
        blocked.assert_not_called()

    def test_bound_retry(self):
        packet, text = self.bot.prepare(self.inputs, self.at, fetch)
        editor = Mock(side_effect=TimeoutError)
        with self.assertRaises(ValueError):
            self.bot.edit(packet, text+"x", editor, lambda: self.at)
        for _ in range(2):
            self.assertIsNone(self.bot.edit(packet, text, editor, lambda: self.at))
        with self.assertRaises(ValueError):
            self.bot.edit(packet, text, editor, lambda: self.at)
        self.assertEqual(editor.call_count, 2)

    def test_capacity_change_and_restart(self):
        packet, text = self.bot.prepare(self.inputs, self.at, fetch)
        cid = packet["candidates"][0]["candidate_id"]
        self.assertFalse(self.connect().prepare(self.inputs, self.at, fetch)[0]["can_edit"])
        self.bot.edit(packet, text, lambda *_: COPY, lambda: self.at)
        write_json(self.root / "articles.json", [dict(path=str(i), title=str(i), date=packet["date"])
                                                for i in range(12)])
        with self.assertRaisesRegex(ValueError, "DAILY_LIMIT"):
            self.bot.validate(cid, self.inputs, fixture.CONFIG, self.at)

    def test_expiry(self):
        packet, text = self.bot.prepare(self.inputs, self.at, fetch)
        later = self.at + timedelta(hours=2)
        with self.assertRaises(ValueError):
            self.bot.edit(packet, text, Mock(), lambda: later)
        self.assertTrue(self.bot.prepare(self.inputs, later, fetch)[0]["can_edit"])

    def test_copy_and_topic(self):
        with self.assertRaises(ValueError):
            check_copy(dict(COPY, body=["本文" + "abc"*25]), "abc"*25)
        self.assertTrue(similar("US court blocks new rule on imports", "Court blocks new US rule on imports"))
        self.assertFalse(similar("US court blocks new rule on imports", "US court orders a new election"))

    def test_next_source_after_failure(self):
        other = dict(self.snapshot["candidates"][0], source="Example", title="Other",
                     url="https://example.org/story")
        self.snapshot["sources"].append(dict(source="Example", feed="ok"))
        self.snapshot["candidates"].insert(0, other)
        packet, text = self.bot.prepare(self.inputs, self.at, fetch)
        self.assertTrue(text)
        self.assertEqual(packet["candidates"][0]["url"], URL)
        self.assertIn(("policy_hold",), list(self.bot.db.execute("SELECT reason FROM events")))

    def test_busy_writer_and_midnight(self):
        before = self.at.replace(hour=23, minute=58)
        self.snapshot["checked_at"] = before.isoformat()
        other = self.connect()
        import sqlite3
        with self.bot.db:
            self.bot.db.execute("BEGIN IMMEDIATE")
            with self.assertRaises(sqlite3.OperationalError):
                other.prepare(self.inputs, before, fetch)
        packet, text = other.prepare(self.inputs, before, fetch)
        self.assertEqual(datetime.fromisoformat(packet["expires_at"]), before + timedelta(minutes=2))
        with self.assertRaises(ValueError):
            other.edit(packet, text, Mock(), lambda: before + timedelta(minutes=2))

    def test_wrong_model(self):
        from awne.local_editor import local_editor
        with self.assertRaisesRegex(ValueError, "wrong_model"):
            local_editor(self.path)

    def test_justice_release(self):
        row = dict(source="Department of Justice", title="Test indictment",
                   url="https://www.justice.gov/opa/pr/test-case", published_at="2026-12-04")
        page = ('<title>Office of Public Affairs | Test indictment | United States Department of Justice</title>'
                '<div class="node-content node-press-release"><time datetime="2026-12-04T12:00:00Z"></time>'
                '<div class="text-formatted field_body"><p>Test indictment</p><p>Test</p><p>'
                + 'Synthetic data. '*40 + '</p></div></div><p>Unrelated</p>')
        body = original(row, Mock(side_effect=["", page]))
        self.assertNotIn("Unrelated", body)
        with self.assertRaisesRegex(ValueError, "missing_charge_status"):
            check_copy(COPY, body)

    def test_missing_decision(self):
        statement = "lower the target range for the test rate by 1/2 percentage point"
        with self.assertRaisesRegex(ValueError, "missing_rate_cut"):
            check_copy(COPY, statement)
        check_copy(dict(COPY, title="試験金利を0.5ポイント引き下げ"), statement)

    def test_untrusted_model_error_is_not_logged(self):
        packet, text = self.bot.prepare(self.inputs, self.at, fetch)
        self.bot.edit(packet, text, Mock(side_effect=ValueError(text)), lambda: self.at)
        self.assertNotIn(b"Synthetic", self.path.read_bytes())

    def tick(self, bot, editor, minutes=0, reader=fetch):
        return bot.cycle(lambda: self.inputs, fixture.CONFIG, editor,
                         lambda: self.at + timedelta(minutes=minutes), reader)

    def test_crash_lease_and_recovery(self):
        editor = Mock(side_effect=[SystemExit(), COPY])
        with self.assertRaises(SystemExit):
            self.tick(self.bot, editor)
        second = self.connect()
        self.assertIsNone(self.tick(second, editor, 6))
        self.assertEqual(editor.call_count, 1)
        validated = self.tick(second, editor, 8)
        self.assertEqual(validated[0]["title"], COPY["title"])
        self.assertEqual(self.tick(self.bot, editor, 9), validated)
        self.assertEqual(editor.call_count, 2)
        item, (manifest, _) = validated
        write_json(self.inbox / (manifest["path"].split("/")[-1][:-5] + ".json"), item)
        self.assertIsNone(self.tick(second, editor, 10))
        self.assertEqual(second.db.execute("SELECT state FROM jobs").fetchone(), ("HANDOFF_SEEN",))

    def test_crash_twice_never_calls_again(self):
        editor = Mock(side_effect=SystemExit)
        for minute in [0, 8]:
            with self.assertRaises(SystemExit):
                self.tick(self.connect(), editor, minute)
        self.assertIsNone(self.tick(self.connect(), editor, 16))
        self.assertEqual(editor.call_count, 2)
        self.assertEqual(self.bot.db.execute("SELECT state,attempts FROM jobs").fetchone(), ("HOLD", 2))

    def test_changed_source_after_timeout(self):
        editor = Mock(side_effect=TimeoutError)
        self.assertIsNone(self.tick(self.bot, editor))
        self.assertIsNone(self.tick(self.connect(), editor, 2, lambda r: fetch(r) + "changed"))
        editor.assert_called_once()
        self.assertEqual(self.bot.db.execute("SELECT state FROM jobs").fetchone(), ("HOLD",))

    def test_validation_recovery_without_source_or_editor(self):
        editor = Mock(return_value=COPY)
        with patch("awne.v2.render", side_effect=OSError), self.assertRaises(OSError):
            self.tick(self.bot, editor)
        reader = Mock(side_effect=AssertionError)
        self.assertEqual(self.tick(self.connect(), editor, 1, reader)[0]["summary"], COPY["summary"])
        editor.assert_called_once()
        reader.assert_not_called()
        self.assertIsNone(self.tick(self.bot, editor, 121))
        self.assertEqual(self.bot.db.execute("SELECT state FROM jobs").fetchone(), ("HOLD",))

    def test_virtual_three_days(self):
        # Advance a test clock, not an elapsed-time soak test.
        editor = Mock(return_value=COPY)
        written = []
        for day in range(3):
            for hour in range(24):
                now = self.at.replace(hour=0) + timedelta(days=day, hours=hour, minutes=7)
                self.snapshot["checked_at"] = now.isoformat()
                source = self.snapshot["candidates"][0]
                source.update(url=f"https://example.org/story-{day}-{hour}",
                              published_at=now.isoformat(), title=f"Test {day} {hour}")
                bot = self.connect()
                editor.return_value = dict(COPY, title=f"仮想時計の試験記事 {day}-{hour}")
                preview = bot.cycle(lambda: self.inputs, fixture.CONFIG, editor, lambda: now,
                                    lambda _: "Synthetic source for a clock test")
                if hour >= 12:
                    self.assertIsNone(preview)
                    continue
                item, (manifest, _) = preview
                self.assertEqual(manifest["date"], now.date().isoformat())
                write_json(self.inbox / (manifest["path"].split("/")[-1][:-5] + ".json"), item)
                written.append(manifest["path"])
        self.assertEqual(len(set(written)), 36)
        self.assertEqual(editor.call_count, 36)
        self.assertEqual(self.bot.db.execute(
            "SELECT COUNT(*) FROM jobs WHERE state='HANDOFF_SEEN'").fetchone(), (36,))

    def test_untrusted_fetch_error_is_not_logged(self):
        self.tick(self.bot, Mock(), reader=Mock(side_effect=FetchError("PRIVATE CONTENT")))
        self.assertNotIn(b"PRIVATE CONTENT", self.path.read_bytes())
