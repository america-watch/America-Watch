import unittest
from awne.facts import check_facts, guidance

RATE = "The Committee decided to lower the target range for the federal funds rate by 1/2 percentage point to 4-3/4 to 5 percent."
DISSENT = "Voting for the action were A and B. C preferred to lower the target range for the federal funds rate by 1/4 percentage point."
CHARGE = "The indictment is an allegation. The defendant is presumed innocent."
LEAD = ["FRBが0.5ポイントの利下げ", "誘導目標を4.75〜5％とした。"]


class FactsTest(unittest.TestCase):
    def test_dissent_is_not_decision(self):
        self.assertIn("0.5ポイント", guidance(RATE + DISSENT))
        check_facts(LEAD, RATE + DISSENT)
        for headline in ("0.25ポイントの利下げ", "0.5ポイントの利上げ", "10.5ポイントの利下げ"):
            with self.subTest(headline=headline), self.assertRaisesRegex(ValueError, "missing_rate_cut"):
                check_facts([headline, LEAD[1]], RATE + DISSENT)

    def test_equivalent_units(self):
        for unit in ("50bp", "50ベーシスポイント", "０．５％ポイント"):
            check_facts([unit + "引き下げ", "目標は4.75%から5.00%"], RATE)

    def test_wrong_range(self):
        with self.assertRaisesRegex(ValueError, "missing_target_range"):
            check_facts([LEAD[0], "5〜5.25%が目標"], RATE)

    def test_other_decisions(self):
        hike = RATE.replace("lower", "raise").replace("1/2", "¼")
        check_facts(["0.25ポイント利上げ", LEAD[1]], hike)
        with self.assertRaisesRegex(ValueError, "ambiguous_decision"):
            guidance(hike + RATE)
        self.assertEqual(guidance("The Committee maintained the rate."), "")

    def test_charge_and_presumption(self):
        check_facts(["米司法省が起訴を発表", "被告には無罪の推定が働く。"], CHARGE)
        for title, status in [("不起訴", "missing_charge_status"), ("起訴せず", "missing_charge_status"),
                              ("起訴後に有罪判決", "unsupported_conviction"), ("起訴", "missing_presumption")]:
            with self.subTest(title=title), self.assertRaisesRegex(ValueError, status):
                check_facts([title, "司法省発表"], CHARGE)

    def test_metrics_do_not_leak_untrusted_text(self):
        from unittest.mock import Mock
        from awne.compare_editors import compare
        secret = "Sensitive source text"
        fetch = Mock(return_value=secret)
        editor = Mock(side_effect=ValueError(secret))
        metrics = list(compare([editor, editor], fetch))
        self.assertEqual(fetch.call_count, 2)
        self.assertEqual(len(metrics), 4)
        self.assertNotIn(secret, repr(metrics))
        self.assertEqual(metrics[0]["fingerprint"], metrics[1]["fingerprint"])


class BriefTest(unittest.TestCase):
    def test_majority_and_alternative(self):
        from awne.fomc import brief
        from awne.v2 import check_copy
        text = RATE + " Voting for the monetary policy action were A and B. Voting against was C, who preferred to lower the target range for the federal funds rate by 1/4 percentage point."
        item = brief("", text)
        check_copy(item, text)
        self.assertIn("0.5ポイント", item["title"])
        self.assertIn("4.75〜5％", item["summary"])
        self.assertIn("0.25ポイント", item["body"][-1])
        with self.assertRaisesRegex(ValueError, "unsupported_dissent"):
            brief("", text.replace("preferred to lower", "preferred to raise"))

    def test_incomplete_and_unfamiliar_statements(self):
        from awne.fomc import brief
        vote = " Voting for the monetary policy action were A and B."
        for text in (RATE, RATE + vote, RATE.replace("4-3/4", "4-1/4") + vote,
                     RATE.replace("lower", "retain") + vote, CHARGE):
            with self.subTest(text=text), self.assertRaises(ValueError):
                brief("", text)

    def test_nonbreaking_hyphen_and_hold_vote(self):
        from awne.fomc import brief
        assets = (" The Committee will continue reducing its holdings of Treasury securities"
                  " and agency debt and agency mortgage‑backed securities.")
        vote = " Voting for the monetary policy action were A and B."
        dissent = " Voting against was C, who preferred to maintain the target range for the federal funds rate."
        self.assertEqual(len(brief("", RATE + assets + vote)["body"]), 1)
        item = brief("", RATE + assets + vote + dissent)
        self.assertIn("据え置き", item["body"][-1])
