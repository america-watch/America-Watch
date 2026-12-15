from unittest import TestCase
from unittest.mock import Mock

from awne import energy
from awne.collector import FetchError
from awne.verified import original

ROW = dict(source=energy.NAME, title="A state's fuel supply", published_at="2026-12-08",
           url=energy.ORIGIN + "/todayinenergy/detail.php?id=12345")
PAGE = """<div class="tie-article"><span class="date">December 8, 2026</span>
<h1>A state’s fuel supply</h1><div class="source"><p>Photo credit</p></div>
<p>Test introduction.</p><p>""" + "Test paragraph. " * 35 + """</p><p>Final paragraph.</p>
<p>Principal contributor: EIA Staff</p><div class="do-not-print"><p>Tags</p></div></div>"""
FACTS = """Without any operating petroleum refineries.
More than half of the gasoline consumed in Arizona comes from refineries in PADD 3, including Texas and New Mexico.
Most shipments of refined products enter the state via two major pipelines.
New pipeline projects, including the Western Gateway project, have been proposed.
In 2020, combined state and federal taxes averaged 31 cents per gallon—well below the national average of 61 cents per gallon."""


class EnergyTest(TestCase):
    def test_credit_and_graphics_excluded(self):
        text = original(ROW, Mock(side_effect=["", PAGE]))
        self.assertTrue(text.endswith("Final paragraph."))
        for marker in ["Photo credit", "Tags", "contributor"]:
            self.assertNotIn(marker, text)

    def test_page_binding(self):
        for markup in [PAGE[:-6], PAGE.replace("December 8", "December 9"),
                       PAGE.replace("state’s", "city’s"), PAGE.replace("Principal", "Guest"),
                       PAGE.replace("Final", "Copyright"), PAGE + PAGE]:
            with self.assertRaises(FetchError):
                original(ROW, Mock(side_effect=["", markup]))

    def test_closed_url_policy(self):
        reader = Mock()
        for row in [dict(ROW, source="Other"), dict(ROW, url=ROW["url"]+"&a=1"),
                    dict(ROW, url=ROW["url"].replace("www.", "unreviewed."))]:
            with self.assertRaisesRegex(FetchError, "policy_hold"):
                original(row, reader)
        reader.assert_not_called()

    def test_comparison_and_status(self):
        item = energy.brief("", FACTS)
        energy.verify_brief(item, FACTS)
        self.assertIn("2020年", item["body"][1])
        self.assertIn("平均31セント", item["body"][1])
        for body in [item["body"][1].replace("31", "61"), item["body"][0].replace("提案", "完了")]:
            with self.assertRaisesRegex(ValueError, "energy_unverified_copy"):
                energy.verify_brief(dict(item, body=[body]), FACTS)
        for altered in [FACTS.replace("31", "88"), FACTS.replace("proposed", "completed"),
                        FACTS.replace("gallon", "liter"), FACTS + FACTS]:
            with self.assertRaises(ValueError):
                energy.brief("", altered)

    def test_policy_before_packet_limit(self):
        from awne.test_v2 import Trial
        from awne.packet import build
        from awne.v2 import reviewed_inputs
        trial = Trial()
        self.addCleanup(trial.doCleanups)
        trial.setUp()
        newer = [dict(ROW, source="Unreviewed", url=f"https://example.org/{i}", title=str(i),
                      published_at=trial.at.isoformat(), category="経済") for i in range(9)]
        trial.snapshot["sources"].append(dict(source="Unreviewed", feed="ok"))
        trial.snapshot["candidates"][:0] = newer
        raw = build(*trial.inputs, trial.at)
        self.assertEqual(len(raw["candidates"]), 8)
        filtered = build(*reviewed_inputs(trial.inputs), trial.at)
        self.assertEqual([r["source"] for r in filtered["candidates"]], ["Federal Reserve"])
        self.assertEqual(len(trial.snapshot["candidates"]), 10)

    def test_missing_feed_case_never_fetches_article(self):
        from awne.replay_energy import replay, FEED
        reader = Mock()
        with self.assertRaisesRegex(ValueError, "rss_case_unavailable"):
            list(replay(lambda _: (b"<rss><channel/></rss>", FEED), reader, Mock()))
        reader.assert_not_called()

    def test_old_charge_in_sentencing_story_is_not_a_new_indictment(self):
        reader = Mock()
        for title in ("Defendant sentenced", "Previously charged defendant convicted", "Indictment dismissed"):
            row = dict(ROW, source="Department of Justice", title=title,
                       url="https://www.justice.gov/opa/pr/test-case")
            with self.assertRaisesRegex(FetchError, "policy_hold"):
                original(row, reader)
        reader.assert_not_called()
