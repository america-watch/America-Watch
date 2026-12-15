from datetime import datetime, timezone
import os
from unittest import TestCase
from unittest.mock import Mock, patch

from awne import nasa
from awne.collector import FetchError
from awne.facts import check_facts
from awne.private_trial import private_terminal, run, validate_numbers
from awne.verified import original

ROW = dict(source="NASA", url=nasa.ORIGIN + "/news-release/space-event/",
           title="Space event", published_at="2026-12-04T02:00:00+00:00", category="AI・技術")
PAGE = ('''<title>Space event - NASA</title><meta name="parsely-pub-date" content="2026-12-04T02:00:00Z">
<article class="post type-press-release"><div class="entry-content">
<div class="media"><p>Unlicensed media caption</p></div>
<p class="wp-block-paragraph">Corrected schedule: Dec. 7.</p>
<ul class="wp-block-list"><li>First item</li><li>Second item</li></ul>
<p class="wp-block-paragraph">''' + "Testing this source. " * 28 + '''</p>
<p class="wp-block-paragraph">Contact newsroom@example.org.</p>
<p class="wp-block-paragraph">-end-</p><p class="wp-block-paragraph">Staff directory</p>
</div></article>''')
COPY = dict(title="宇宙関連イベントの日程を訂正", summary="NASAが訂正した開催予定日は12月7日。",
            body=["発表には二つの項目があります。"])


def reader(row):
    return original(row, Mock(side_effect=["User-agent: *\nAllow: /", PAGE]))


class PrivateTest(TestCase):
    def test_private_only(self):
        with patch.dict(os.environ, {"CI": "true"}), self.assertRaisesRegex(RuntimeError, "private_terminal"):
            private_terminal()

    def test_nasa_text(self):
        text = reader(ROW)
        self.assertIn("Corrected", text)
        self.assertIn("Second item", text)
        for s in ["caption", "directory", "@"]:
            self.assertNotIn(s, text)

    def test_no_fallback(self):
        for change in [PAGE[:-10], PAGE.replace("Space event", "Other event"),
                       PAGE.replace("02:00:00", "01:00:00"), PAGE.replace("First", "Copyright"),
                       PAGE.replace("wp-block-list", "unreviewed")]:
            with self.assertRaises(FetchError):
                original(ROW, Mock(side_effect=["", change]))

    def test_unsupported_values(self):
        validate_numbers(dict(COPY, body=["約100万ドル"]), "Dec. 7 about $1 million")
        with self.assertRaisesRegex(ValueError, "unsupported_number"):
            validate_numbers(dict(COPY, body=["約200万ドル"]), "Dec. 7 about $1 million")

    def test_sentence_is_not_an_indictment(self):
        text = "A former officer was sentenced today to 42 months in prison. An indictment preceded trial."
        check_facts(["元幹部に禁錮42カ月", "判決を受けた。"], text)
        for wrong in ["元幹部に禁錮24カ月", "元幹部の禁錮42カ月が確定", "元幹部を起訴"]:
            with self.assertRaisesRegex(ValueError, "sentence_mismatch"):
                check_facts([wrong, "司法省発表"], text)

    def test_mock_private_delivery(self):
        editor = Mock(return_value=COPY)
        metric = run([ROW], editor, reader, lambda: datetime(2026, 12, 4, 3, tzinfo=timezone.utc))
        editor.assert_called_once()
        self.assertEqual((metric["cumulative_mock_sends"], metric["rerun_sends"]), (1, 0))
        self.assertNotIn(COPY["title"], str(metric))
