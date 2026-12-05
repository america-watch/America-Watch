from datetime import datetime, timezone
import unittest
from unittest.mock import patch

from awne.collector import FetchError
from awne.trend_first import rank, read_region, subjects


class TrendFirstTest(unittest.TestCase):
    def test_groups_cross_region_aliases_and_ranks_matching_candidates(self):
        url = "https://example.org/report"
        rows = [
            {"name": "住宅ローン", "geo": "JP", "traffic": 100, "related": [(url, "Mortgage rates rise")]},
            {"name": "mortgage rates", "geo": "US", "traffic": 500, "related": [(url, "Mortgage rates rise")]},
        ]
        config = {"max_subjects": 5, "weights": {"trend": 40, "freshness": 10}}
        selected = subjects(rows, config)
        self.assertEqual(len(selected), 1)
        self.assertEqual(selected[0]["regions"], ["JP", "US"])
        now = datetime.now(timezone.utc)
        items = [
            {"url": "https://example.org/other", "title": "Other story", "published_at": now.isoformat()},
            {"url": url, "title": "Mortgage rates rise", "published_at": now.isoformat()},
        ]
        self.assertEqual(rank(items, selected, config, now)[0]["url"], url)

    def test_feed_failure_is_recorded(self):
        with patch("awne.trend_first.get", side_effect=FetchError("robots_disallow")):
            status, rows = read_region("JP", datetime.now(timezone.utc))
        self.assertEqual(status["status"], "robots_disallow")
        self.assertEqual(rows, [])
