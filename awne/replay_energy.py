"""Opt-in historical RSS replay. No writes outside the test fixture, no delivery."""
from datetime import datetime, timedelta, timezone
import json
import time

from awne import energy
from awne.collector import feed_items, get
from awne.test_v2 import Trial
from awne.verified import original

FEED = energy.ORIGIN + "/rss/todayinenergy.xml"
CASES = ("68604", "68605")


def replay(download=get, fetch=original, pause=time.sleep):
    body, url = download(FEED)
    if url != FEED:
        raise ValueError("unexpected_feed")
    rows = feed_items(body, dict(name=energy.NAME, category="経済・金融・生活"), url,
                      datetime.now(timezone.utc))
    trial = Trial()
    try:
        trial.setUp()
        for index, key in enumerate(CASES):
            target = energy.ORIGIN + "/todayinenergy/detail.php?id=" + key
            matches = [r for r in rows if r["url"] == target]
            if len(matches) != 1 or not matches[0]["published_at"]:
                raise ValueError("rss_case_unavailable")
            if index:
                pause(62)
            now = datetime.fromisoformat(matches[0]["published_at"]) + timedelta(minutes=30)
            trial.snapshot.update(checked_at=now.isoformat(), candidates=matches,
                                  sources=[dict(source=energy.NAME, feed="ok")])
            item = trial.bot.cycle(lambda: trial.inputs, trial.engine.config,
                                   energy.brief, lambda: now, fetch)
            if item is None:
                raise RuntimeError("energy_hold")
            draft, (manifest, html) = item
            if draft["source_url"] != target or target not in html:
                raise RuntimeError("wrong_source")
            trial.engine.buffer.send.assert_not_called()
            yield dict(id=key, jst=manifest["date"], html_bytes=len(html.encode()))
    finally:
        trial.doCleanups()


if __name__ == "__main__":
    for result in replay():
        print(json.dumps(result), flush=True)
