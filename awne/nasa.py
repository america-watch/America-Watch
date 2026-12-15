"""NASA press text only. Exclude photos, captions, contacts and syndicated pages."""
from datetime import datetime
from html.parser import HTMLParser
import re

from awne.collector import FetchError, feed_items, get
from awne.packet import normalized_title

ORIGIN = "https://www.nasa.gov"
FEED = ORIGIN + "/news-release/feed/"
NAME = "NASA"
URL = re.compile(re.escape(ORIGIN) + r"/news-release/[a-z0-9]+(?:-[a-z0-9]+)*/")


def candidates(now, download=get):
    raw, url = download(FEED)
    if url != FEED:
        raise FetchError("unexpected_feed")
    source = dict(name=NAME, category="AI・技術", path_prefix="/news-release/")
    return [r for r in feed_items(raw, source, url, now) if r["published_at"] and URL.fullmatch(r["url"])]


class Release(HTMLParser):
    def __init__(self):
        super().__init__()
        self.title = ""
        self.date = None
        self.article = self.closed = self.heading = False
        self.depth = 0
        self.paragraph = False
        self.parts = []
        self.listing = False

    def handle_starttag(self, tag, attrs):
        props = dict(attrs)
        classes = (props.get("class") or "").split()
        if tag == "title" and not self.title:
            self.heading = True
        if tag == "meta" and props.get("name") == "parsely-pub-date":
            if self.date is not None:
                raise FetchError("ambiguous_body")
            self.date = props.get("content")
        if tag == "article" and "type-press-release" in classes:
            if self.article or self.closed:
                raise FetchError("ambiguous_body")
            self.article = True
        if not self.article:
            return
        if tag == "div":
            if "entry-content" in classes:
                if self.depth or self.parts:
                    raise FetchError("ambiguous_body")
                self.depth = 1
            elif self.depth:
                self.depth += 1
        if self.depth == 1:
            if tag in {"ul", "ol"}:
                if "wp-block-list" not in classes or self.listing:
                    raise FetchError("unexpected_markup")
                self.listing = True
            if tag == "li" and self.listing:
                self.paragraph = True
                self.parts.append("")
            if tag in {"blockquote", "iframe", "script", "table"} or "hidden" in props:
                raise FetchError("unexpected_markup")
            if tag == "p":
                if self.paragraph or "wp-block-paragraph" not in classes:
                    raise FetchError("unexpected_markup")
                self.paragraph = True
                self.parts.append("")

    def handle_data(self, data):
        if self.heading:
            self.title += data
        if self.paragraph:
            self.parts[-1] += data

    def handle_endtag(self, tag):
        if tag == "title":
            self.heading = False
        if tag in {"p", "li"}:
            self.paragraph = False
        if tag in {"ul", "ol"}:
            self.listing = False
        if tag == "div" and self.depth:
            self.depth -= 1
        if tag == "article" and self.article:
            self.closed = not self.depth and not self.paragraph
            self.article = False


def extract(row, markup):
    page = Release()
    page.feed(markup)
    page.close()
    if not page.closed or normalized_title(page.title) != normalized_title(row["title"] + " - NASA"):
        raise FetchError("incomplete_or_restricted")
    if not page.date or datetime.fromisoformat(page.date) != datetime.fromisoformat(row["published_at"]):
        raise FetchError("date_mismatch")
    parts = []
    for raw in page.parts:
        value = " ".join(raw.split())
        if value.casefold().strip(" -–—") in {"end", "end of release"}:
            break
        if value and not value.startswith("https://"):
            value = re.sub(r"[\w.+-]+@[\w.-]+\.[a-zA-Z]+", "[contact]", value)
            value = re.sub(r"\b\d{3}-\d{3}-\d{4}\b", "[phone]", value)
            parts.append(value)
    text = "\n".join(parts)
    if len(parts) < 3 or not 500 <= len(text) <= 8000 or re.search(
            r"copyright|all rights reserved|republished|paywall|[\w.+-]@[\w.-]+\.[a-z]+|\d{3}-\d{3}-\d{4}", text, re.I):
        raise FetchError("incomplete_or_restricted")
    return text
