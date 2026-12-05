from datetime import datetime, timezone
import unittest
from unittest.mock import patch

from awne.collector import FetchError
from awne.trend_first import rank, read_region, read_trends24, subjects, survey_region, survey_slot


class TrendFirstTest(unittest.TestCase):
    def test_groups_cross_region_aliases_and_ranks_matching_candidates(self):
        url = "https://example.org/report"
        rows = [
            {"name": "住宅ローン", "geo": "JP", "traffic": 100, "related": [(url, "Mortgage rates rise")]},
            {"name": "mortgage rates", "geo": "US", "traffic": 500, "related": [(url, "Mortgage rates rise")]},
        ]
        config = {"max_subjects": 5, "jp_limit": 20, "us_limit": 10, "weights": {"trend": 40, "freshness": 10}}
        selected = subjects(rows, config)
        self.assertEqual(len(selected), 1)
        self.assertEqual(selected[0]["regions"], ["US", "JP"])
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

    def test_us_topics_are_prioritized_by_overlap_and_japan_only_topics_are_excluded(self):
        rows = [
            {"name": "Japan only", "geo": "JP", "traffic": 900, "related": []},
            {"name": "California wildfire", "geo": "JP", "traffic": 100, "related": []},
            {"name": "Interest rates", "geo": "US", "traffic": 500, "related": []},
            {"name": "California wildfire", "geo": "US", "traffic": 400, "related": []},
        ]
        config = {"max_subjects": 5, "jp_limit": 20, "us_limit": 10}
        self.assertEqual([row["name"] for row in subjects(rows, config)],
                         ["California wildfire", "Interest rates"])
        self.assertEqual([row["name"] for row in subjects(rows[:1] + rows[2:], config)],
                         ["Interest rates", "California wildfire"])

    def test_san_diego_slots_follow_daylight_saving_time(self):
        config = {"survey_timezone": "America/Los_Angeles", "survey_hours": [0, 8, 16]}
        for month, offset in ((1, 8), (7, 7)):
            for hour in (0, 8, 16):
                local = survey_slot(datetime(2026, month, 5, (hour + offset) % 24, 12,
                                             tzinfo=timezone.utc), config)
                self.assertEqual(local.hour, hour)
                self.assertEqual(local.astimezone(timezone.utc).hour, (hour + offset) % 24)

    def test_trends24_only_reads_latest_card_and_rejects_it_when_stale(self):
        now = datetime(2026, 12, 5, 20, tzinfo=timezone.utc)
        body = f"""<h3 data-timestamp="{now.timestamp()}">latest</h3>
        <ol class="trend-card__list"><li><a class="trend-link">News &amp; Policy</a></li></ol>
        <ol class="trend-card__list"><li><a class="trend-link">Old story</a></li></ol>""".encode()
        with patch("awne.trend_first.get", return_value=(body, "https://trends24.in/japan/")):
            status, rows = read_trends24("JP", now)
            self.assertEqual(status["items"], 1)
            self.assertEqual(rows[0]["name"], "News & Policy")
            status, rows = read_trends24("JP", now.replace(day=6))
            self.assertEqual(status["status"], "stale_or_future_trend_card")
            self.assertEqual(rows, [])

    def test_trends24_failure_keeps_rss_fallback_and_both_statuses(self):
        with patch("awne.trend_first.read_trends24", return_value=({"status": "failed"}, [])):
            with patch("awne.trend_first.read_region", return_value=({"status": "ok"}, [{"geo": "US"}])):
                statuses, rows = survey_region("US", datetime.now(timezone.utc), "trends24")
        self.assertEqual([status["status"] for status in statuses], ["failed", "ok"])
        self.assertEqual(rows, [{"geo": "US"}])
