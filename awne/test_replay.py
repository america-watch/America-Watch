"""Offline checks. Never use live news or services during CI."""
import unittest
from unittest.mock import Mock, patch

from awne.collector import FetchError
from awne.replay_fomc import replay, DATES


def synthetic(row):
    bounds = {"2024-09-18": "4-3/4 to 5", "2024-11-07": "4-1/2 to 4-3/4",
              "2024-12-18": "4-1/4 to 4-1/2"}
    day = row["published_at"][:10]
    change = "1/2" if day == "2024-09-18" else "1/4"
    return ("The Committee decided to lower the target range for the federal funds rate "
            f"by {change} percentage point to {bounds[day]} percent. "
            "The Committee will continue reducing its holdings of Treasury securities "
            "and agency debt and agency mortgage-backed securities. "
            "Voting for the monetary policy action were A and B.")


class ReplayTest(unittest.TestCase):
    def test_three_decisions_on_one_ledger(self):
        wait = Mock()
        source = Mock(side_effect=synthetic)
        with patch("socket.create_connection", side_effect=AssertionError("network")):
            metrics = list(replay(source, wait))
        self.assertEqual([x["release"] for x in metrics], list(DATES))
        self.assertEqual([x["cumulative_mock_sends"] for x in metrics], [1, 2, 3])
        self.assertEqual(len({x["candidate"] for x in metrics}), 3)
        self.assertEqual([x["jst"] for x in metrics], ["2024-09-19", "2024-11-08", "2024-12-19"])
        self.assertEqual(source.call_count, 3)
        self.assertEqual(wait.call_count, 2)

    def test_restricted_article_never_reaches_staging(self):
        with patch("awne.replay_fomc.stage") as stage, self.assertRaisesRegex(RuntimeError, "robots_hold"):
            list(replay(Mock(side_effect=FetchError("robots_hold")), Mock()))
        stage.assert_not_called()

    def test_tampered_remote_bytes_prevent_delivery(self):
        with patch("awne.replay_fomc.git_bytes", return_value=b"wrong"):
            with self.assertRaisesRegex(RuntimeError, "public_verification_pending"):
                list(replay(synthetic, Mock()))

    def test_unknown_delivery_reconciles_from_history(self):
        from awne.test_v2 import Trial
        from awne.replay_fomc import run_one
        from awpe.buffer import BufferError
        from awpe.articles import verify_public

        trial = Trial()
        self.addCleanup(trial.doCleanups)
        trial.setUp()
        trial.public.side_effect = verify_public
        buffer = trial.engine.buffer
        buffer.send.side_effect = BufferError("buffer_transport_or_json")
        with patch("awpe.articles.public_matches", return_value=True):
            with self.assertRaisesRegex(RuntimeError, "delivery_unknown"):
                run_one(trial, DATES[0], 1, synthetic)
            record, = trial.ledger.data["articles"].values()
            trial.now += 1800
            trial.engine.run()
            self.assertEqual(record["status"], "unknown")
            trial.now += 3600
            buffer.history.side_effect = None
            buffer.history.return_value = {
                "edges": [{"node": {"id": "mock-found", "channelId": trial.engine.config["channel"],
                                    "status": "sent", "text": record["text"]}}],
                "pageInfo": {"hasNextPage": False},
            }
            trial.engine.run()
            buffer.send.assert_called_once()
            self.assertEqual(record["buffer_id"], "mock-found")
            self.assertEqual(record["status"], "sent")
