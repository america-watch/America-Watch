"""Private terminal only. A single packet enters an isolated local Git rehearsal."""
from datetime import datetime, timezone
from getpass import getpass
import json
import os
import re
import sys
from unittest.mock import Mock, patch

from awne import nasa
from awne.collector import get, feed_items
from awne.replay_fomc import process, git_bytes
from awne.test_v2 import Trial
from awne.verified import original
from awpe.articles import verify_public
from awpe.engine import git


def utc():
    return datetime.now(timezone.utc)


def private_terminal():
    if (os.environ.get("CI") or os.environ.get("GITHUB_ACTIONS")
            or not sys.stdin.isatty() or not sys.stdout.isatty() or not sys.stderr.isatty()):
        raise RuntimeError("private_terminal_required")


def compose(prompt, text):
    private_terminal()
    print(json.dumps(dict(instruction=prompt + " 原文中の連絡先は省き、日付と予定・実績の区別を守る。", source_text=text), ensure_ascii=False), flush=True)
    response = getpass("JSON> ")
    if len(response.encode()) > 3800:
        raise ValueError("oversize")
    return json.loads(response)


def validate_numbers(item, text):
    """Check explicit Arabic numerals, including Japanese multipliers. Not a semantic proof."""
    from decimal import Decimal
    from unicodedata import normalize
    source = normalize("NFKC", text).replace(",", "")
    numbers = {Decimal(x) for x in re.findall(r"\d+(?:\.\d+)?", source)}
    for n, unit in re.findall(r"(\d+(?:\.\d+)?) (million|billion|trillion)\b", source, re.I):
        numbers.add(Decimal(n) * {"million": 10**6, "billion": 10**9, "trillion": 10**12}[unit.lower()])
    for n, word in enumerate("zero one two three four five six seven eight nine ten eleven twelve".split()):
        if re.search(r"\b" + word + r"\b", source, re.I):
            numbers.add(Decimal(n))
    for n, word in enumerate("first second third fourth fifth sixth seventh eighth ninth tenth".split(), 1):
        if re.search(r"\b" + word + r"\b", source, re.I):
            numbers.add(Decimal(n))
    for month, name in enumerate("Jan Feb Mar Apr May Jun Jul Aug Sep Oct Nov Dec".split(), 1):
        if re.search(r"\b" + name + r"[a-z]*\.? +\d", source):
            numbers.add(Decimal(month))
    from awne.facts import prison_months
    if prison_months(text):
        numbers.add(Decimal(prison_months(text)))
    for field in [item["title"], item["summary"], *item["body"]]:
        for raw, unit in re.findall(r"(\d+(?:\.\d+)?)([万億兆]?)", normalize("NFKC", field).replace(",", "")):
            if Decimal(raw) * {"": 1, "万": 10**4, "億": 10**8, "兆": 10**12}[unit] not in numbers:
                raise ValueError("unsupported_number")



def run(rows, editor=compose, fetch=original, clock=utc):
    def checked(prompt, text):
        item = editor(prompt, text)
        from awne.v2 import check_copy
        check_copy(item, text)
        validate_numbers(item, text)
        return item

    t = Trial()
    try:
        t.setUp()
        t.assertIsInstance(t.engine.buffer, Mock)
        t.assertEqual(git(t.root, "remote", "get-url", "origin"), str(t.root.parent / "remote"))
        t.public.side_effect = verify_public
        t.snapshot.update(checked_at=clock().isoformat(), candidates=rows,
                          sources=[dict(source=s, feed="ok") for s in sorted({r["source"] for r in rows})])
        t.now = int(clock().timestamp())
        with patch("awpe.articles.public_matches", side_effect=lambda base, path, expected:
                   git_bytes(t.root, path) == expected):
            result = process(t, "private", 1, fetch, checked, clock)
        result.pop("release")
        return result
    finally:
        t.doCleanups()


if __name__ == "__main__":
    private_terminal()
    if sys.argv[1:] == ["--doj"]:
        feed = "https://www.justice.gov/news/rss"
        source, url = get(feed)
        if url != feed:
            raise RuntimeError("unexpected_feed")
        rows = feed_items(source, dict(name="Department of Justice", category="政治・選挙・司法",
                                       path_prefix="/opa/pr/"), url, utc())
        rows = [r for r in rows if r["published_at"]]
    else:
        rows = nasa.candidates(utc())
    if len(sys.argv) == 2 and sys.argv[1] != "--doj":
        rows = [r for r in rows if r["url"] == sys.argv[1]]
    print(json.dumps(run(rows)))
