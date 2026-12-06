"""Read-only checks for two official HTML news indexes."""
from datetime import date, datetime
import json
import re
from urllib.parse import urljoin, urlsplit

from awne.collector import FetchError, Paragraphs, get, reason

INDEXES = (
    ("BEA", "https://www.bea.gov/news/current-releases", r"/news/20\d{2}/[a-z0-9-]+"),
    ("HHS", "https://www.hhs.gov/press-room/index.html", r"/press-room/(?!index\.html)[a-z0-9-]+\.html"),
)


class NewsPage(Paragraphs):
    def __init__(self):
        super().__init__()
        self.links = []
        self.publication_days = []
        self.release_date = False

    def handle_starttag(self, tag, attrs):
        super().handle_starttag(tag, attrs)
        attributes = dict(attrs)
        if tag == "a" and attributes.get("href"):
            self.links.append(attributes["href"])
        if tag == "meta" and attributes.get("name") == "article:published_time":
            try:
                self.publication_days.append(date.fromisoformat(attributes.get("content", "")[:10]))
            except ValueError:
                pass
        if tag == "div" and "field--name-field-release-date" in (attributes.get("class") or "").split():
            self.release_date = True

    def handle_endtag(self, tag):
        super().handle_endtag(tag)
        if tag == "div":
            self.release_date = False

    def handle_data(self, data):
        super().handle_data(data)
        if self.release_date:
            day = re.search(r"[A-Z][a-z]+ \d{1,2}, 20\d{2}", data)
            if day:
                try:
                    self.publication_days.append(datetime.strptime(day[0], "%B %d, %Y").date())
                except ValueError:
                    pass


def page_at(url):
    body, final = get(url)
    page = NewsPage()
    page.feed(body.decode("utf-8", errors="replace"))
    page.close()
    return page, final


def probe(name, index_url, article_path):
    report = {"source": name, "index": index_url, "samples": []}
    try:
        index, final = page_at(index_url)
    except (FetchError, OSError, ValueError) as error:
        return report | {"index_status": reason(error)}
    urls = {}
    for href in index.links:
        url = urlsplit(urljoin(final, href))
        if url.scheme == "https" and url.netloc == urlsplit(final).netloc and re.fullmatch(article_path, url.path):
            urls[url._replace(query="", fragment="").geturl()] = None
    for url in list(urls)[:2]:
        try:
            article, final_url = page_at(url)
            report["samples"].append({
                "url": final_url, "dates": sorted({day.isoformat() for day in article.publication_days}),
                "body_paragraphs_seen": article.long >= 2,
            })
        except (FetchError, OSError, ValueError) as error:
            report["samples"].append({"url": url, "error": reason(error)})
    return report | {"index_status": "ok", "article_links": len(urls)}


if __name__ == "__main__":
    for source in INDEXES:
        print(json.dumps(probe(*source), ensure_ascii=False))
