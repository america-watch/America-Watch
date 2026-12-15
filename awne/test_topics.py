from datetime import timedelta
from unittest import TestCase
from unittest.mock import Mock

from awne import test_v2 as fixture
from awne.topics import related, similar
from awpe.engine import write_json

JA = "米FRB、政策金利を0.25ポイント引き下げ"
EN = "Federal Reserve cuts rates by 25 basis points"
DAY = "2026-12-04"


class TopicTests(TestCase):
    def test_rate_aliases_and_dates(self):
        old = [dict(title=JA, date=DAY)]
        for headline in (EN, "Fed cuts interest rates 25 bps", "ＦＲＢが０．２５ポイント利下げ"):
            self.assertTrue(related(headline, "2026-12-05", old))
        for headline in ("Fed raises rates by 25 basis points", "Fed cuts rates by 50 basis points",
                         "Fed may cut rates by 25 basis points", "FRB、0.25ポイントの利下げを検討",
                         "ECB cuts rates by 25 basis points", "FRB議事要旨、0.25ポイント利下げの背景"):
            self.assertFalse(related(headline, DAY, old))
        self.assertFalse(related(EN, "2027-01-15", old))

    def test_developments(self):
        for a, b in [("司法省、補助金の不正受給を巡り企業の元幹部を起訴",
                      "司法省、補助金の不正受給を巡り企業の元幹部を追加起訴"),
                     ("Federal court blocks new rule on fuel imports",
                      "Federal court reverses new rule on fuel imports"),
                     ("米国の半導体産業に対する追加支援を提案", "米国の半導体産業に対する追加支援を承認"),
                     ("米当局、企業の元幹部を資金洗浄の疑いで起訴", "米当局、企業の元幹部を資金洗浄の疑いで不起訴"),
                     ("アリゾナ州の輸送用燃料の税額は38セント", "アリゾナ州の輸送用燃料の税額は39セント")]:
            with self.subTest(title=b):
                self.assertFalse(similar(a, b))

    def test_rewording(self):
        self.assertTrue(similar("米司法省、補助金の不正受給を巡り企業の元幹部を起訴",
                                "米司法省が補助金の不正受給を巡り企業の元幹部を起訴"))

    def test_four_stores_prevent_edit(self):
        for store in ("published", "queued", "received", "ledger"):
            with self.subTest(store=store):
                t = fixture.Trial()
                self.addCleanup(t.doCleanups)
                t.setUp()
                t.snapshot["candidates"][0]["title"] = EN
                row = dict(title=JA, date=DAY, path="news/different.html")
                if store == "published":
                    write_json(t.root / "articles.json", [row])
                elif store == "received":
                    write_json(t.inbox / "other.json", {"article": row})
                elif store == "queued":
                    folder = t.queue / "queue" / "different"
                    folder.mkdir()
                    write_json(folder / "article.json", row)
                else:
                    t.ledger.data["articles"][row["path"]] = dict(row=row, story="another", status="unknown")
                reader = Mock(side_effect=AssertionError)
                packet, text = t.bot.prepare(t.inputs, t.at, reader)
                self.assertIsNone(text)
                self.assertFalse(packet["can_edit"])
                reader.assert_not_called()
                self.assertEqual(t.bot.db.execute("SELECT reason FROM events").fetchone(), ("possible_duplicate",))

    def test_late_competing_article_retains_draft(self):
        t = fixture.Trial()
        self.addCleanup(t.doCleanups)
        t.setUp()
        packet, text = t.bot.prepare(t.inputs, t.at, fixture.fetch)
        cid = packet["candidates"][0]["candidate_id"]
        editor = Mock(return_value=dict(fixture.COPY, title=JA))
        t.bot.edit(packet, text, editor, lambda: t.at)
        write_json(t.root / "articles.json", [dict(title="FRBが25bpの利下げ", date=DAY, path="news/a.html")])
        self.assertIsNone(t.connect().validate(cid, t.inputs, t.engine.config, t.at + timedelta(minutes=1)))
        state, saved = t.bot.db.execute("SELECT state,draft FROM jobs").fetchone()
        self.assertEqual(state, "HOLD")
        self.assertTrue(saved)
        editor.assert_called_once()
        t.engine.buffer.send.assert_not_called()

    def test_recheck_on_retry_before_second_fetch(self):
        t = fixture.Trial()
        self.addCleanup(t.doCleanups)
        t.setUp()
        t.snapshot["candidates"][0]["title"] = EN
        reader = Mock(return_value="Synthetic verified content")
        editor = Mock(side_effect=TimeoutError)
        self.assertIsNone(t.tick(t.bot, editor, reader=reader))
        write_json(t.root / "articles.json", [dict(title=JA, date=DAY, path="news/other.html")])
        self.assertIsNone(t.tick(t.connect(), editor, minutes=2, reader=reader))
        editor.assert_called_once()
        reader.assert_called_once()
        self.assertEqual(t.bot.db.execute("SELECT state FROM jobs").fetchone(), ("HOLD",))

    def test_validated_draft_blocks_competing_editor(self):
        t = fixture.Trial()
        self.addCleanup(t.doCleanups)
        t.setUp()
        editor = Mock(return_value=dict(fixture.COPY, title=JA))
        self.assertTrue(t.tick(t.bot, editor))
        t.snapshot["candidates"][0].update(title="Another release", url="https://example.org/second")
        bot = t.connect()
        packet, text = bot.prepare(t.inputs, t.at, lambda _: "Other verified content")
        cid = packet["candidates"][0]["candidate_id"]
        bot.edit(packet, text, lambda *_: dict(fixture.COPY, title="FRBが25bpの利下げ"), lambda: t.at)
        self.assertIsNone(bot.validate(cid, t.inputs, t.engine.config, t.at))
        self.assertEqual(bot.db.execute("SELECT state FROM jobs WHERE id=?", (cid,)).fetchone(), ("HOLD",))
