"""Collect metadata from public feeds. A sample HTML check never verifies a story."""
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, time, timedelta, timezone
from email.utils import parsedate_to_datetime
from html.parser import HTMLParser
from http.client import HTTPException
import json
from pathlib import Path
import re
import sys
from urllib.error import HTTPError, URLError
from urllib.parse import parse_qsl, urlencode, urljoin, urlsplit, urlunsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener
from urllib.robotparser import RobotFileParser
from zoneinfo import ZoneInfo
import xml.etree.ElementTree as ET

AGENT = "AmericaWatchNewsEngine"
MAX_BYTES = 2_000_000
MAX_AGE = timedelta(days=3)


class FetchError(Exception):
    pass


class SameScheme(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        target = urlsplit(newurl)
        if target.scheme != "https" or target.netloc != urlsplit(req.full_url).netloc:
            raise FetchError("redirect_requires_review")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def request(url):
    with build_opener(SameScheme()).open(Request(url, headers={"User-Agent": AGENT}), timeout=9) as response:
        body = response.read(MAX_BYTES + 1)
        if len(body) > MAX_BYTES:
            raise FetchError("response_too_large")
        return body, response.geturl()


def safe_url(url):
    parts = urlsplit(url)
    if parts.scheme != "https" or not parts.hostname or parts.username or parts.password:
        raise FetchError("invalid_https_url")
    return parts


def normalized(url):
    parts = safe_url(url)
    pairs = [
        (key, value) for key, value in parse_qsl(parts.query, keep_blank_values=True)
        if not key.casefold().startswith("utm_") and key.casefold() not in {"fbclid", "gclid"}
    ]
    return urlunsplit(("https", parts.netloc.lower(), parts.path or "/", urlencode(pairs), ""))


def get(url):
    parts = safe_url(url)
    robots = RobotFileParser()
    try:
        body, _ = request(f"https://{parts.netloc}/robots.txt")
        robots.parse(body.decode("utf-8", errors="replace").splitlines())
    except HTTPError as error:
        if error.code not in {404, 410}:
            raise FetchError(f"robots_http_{error.code}") from None
        robots.parse([])
    if not robots.can_fetch(AGENT, url):
        raise FetchError("robots_disallow")
    return request(url)


def timestamp(value):
    if not value:
        return None
    try:
        result = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        try:
            result = parsedate_to_datetime(value)
        except (ValueError, TypeError, OverflowError):
            return None
    return result.astimezone(timezone.utc) if result and result.tzinfo else None


def feed_items(body, source, base, now):
    root = ET.fromstring(body)
    kind = root.tag.rsplit("}", 1)[-1].lower()
    if kind not in {"rss", "rdf", "feed"}:
        raise FetchError("not_a_feed")
    found = []
    for item in list(root.findall(".//{*}item")) + list(root.findall(".//{*}entry")):
        link = next((n.get("href") or n.text for n in item.findall("{*}link")
                     if n.get("rel", "alternate") == "alternate"), None)
        title = " ".join("".join(n.itertext()) for n in item.findall("{*}title")).strip()
        when = timestamp(item.findtext("{*}pubDate") or item.findtext("{*}published")
                         or item.findtext("{*}updated") or item.findtext("{*}date"))
        if not link or not title:
            continue
        try:
            url = normalized(urljoin(base, link.strip()))
        except FetchError:
            continue
        if not urlsplit(url).path.startswith(source.get("path_prefix", "/")):
            continue
        found.append({
            "url": url, "source": source["name"], "title": title,
            "published_at": when.isoformat() if when else None, "fetched_at": now.isoformat(),
            "category": source.get("category"), "status": "unverified",
        })
    return found


def federal_register_items(body, source, now):
    result = json.loads(body)
    if not isinstance(result, dict) or not isinstance(result.get("results"), list):
        raise FetchError("invalid_federal_register_response")
    items = []
    for entry in result["results"]:
        if not isinstance(entry, dict) or entry.get("type") != "Rule" or not entry.get("title"):
            continue
        try:
            url = normalized(entry["html_url"])
            day = date.fromisoformat(entry["publication_date"])
        except (ValueError, KeyError, TypeError, FetchError):
            continue
        if urlsplit(url).hostname != "www.federalregister.gov":
            continue
        when = datetime.combine(day, time.min, ZoneInfo("America/New_York")).astimezone(timezone.utc)
        items.append({
            "url": url, "source": source["name"], "title": entry["title"].strip(),
            "published_at": when.isoformat(), "publication_date": day.isoformat(),
            "publication_precision": "date", "fetched_at": now.isoformat(),
            "category": None, "status": "unverified", "requires_document_hunter_check": True,
        })
    return items


class Paragraphs(HTMLParser):
    def __init__(self):
        super().__init__()
        self.inside = False
        self.current = []
        self.long = 0

    def handle_starttag(self, tag, attrs):
        if tag == "p":
            self.inside = True

    def handle_data(self, data):
        if self.inside:
            self.current.append(data)

    def handle_endtag(self, tag):
        if tag == "p" and self.inside:
            self.long += len("".join(self.current).strip()) >= 100
            self.current.clear()
            self.inside = False


class BeaReleasePage(HTMLParser):
    def __init__(self):
        super().__init__()
        self.links = {}
        self.title = []
        self.date_parts = []
        self.in_title = False
        self.in_date = False

    def handle_starttag(self, tag, attrs):
        attributes = dict(attrs)
        if tag == "a" and attributes.get("href"):
            self.links[attributes["href"]] = None
        if tag == "title":
            self.in_title = True
        if tag == "div" and "field--name-field-release-date" in (attributes.get("class") or "").split():
            self.in_date = True

    def handle_endtag(self, tag):
        if tag == "title":
            self.in_title = False
        if tag == "div":
            self.in_date = False

    def handle_data(self, data):
        if self.in_title:
            self.title.append(data)
        if self.in_date:
            self.date_parts.append(data)


def bea_items(body, source, base, now, status):
    index = BeaReleasePage()
    index.feed(body.decode("utf-8", errors="replace"))
    urls = {}
    for href in index.links:
        target = urlsplit(urljoin(base, href))
        if (target.scheme == "https" and target.netloc == urlsplit(base).netloc
                and re.fullmatch(r"/news/20\d{2}/[a-z0-9-]+", target.path)):
            urls[target._replace(query="", fragment="").geturl()] = None
    if not urls:
        raise FetchError("bea_release_links_missing")
    items = []
    errors = []
    for url in list(urls)[:4]:
        try:
            raw, _ = get(url)
            page = BeaReleasePage()
            page.feed(raw.decode("utf-8", errors="replace"))
            match = re.search(r"[A-Z][a-z]+ \d{1,2}, 20\d{2}", "".join(page.date_parts))
            title = "".join(page.title).partition(" | ")[0].strip()
            if not match or not title:
                raise FetchError("bea_release_metadata_missing")
            published = datetime.strptime(match[0], "%B %d, %Y").replace(tzinfo=ZoneInfo("America/New_York"))
            items.append({"url": url, "source": source["name"], "title": title,
                          "published_at": published.astimezone(timezone.utc).isoformat(),
                          "publication_precision": "date", "fetched_at": now.isoformat(),
                          "category": source["category"], "status": "unverified"})
        except (FetchError, OSError, ValueError, HTTPException) as error:
            errors.append(reason(error))
    status.update(index_links=len(urls), article_errors=errors)
    if not items:
        raise FetchError("bea_no_dated_releases")
    return items


def sample(url):
    body, _ = get(url)
    page = Paragraphs()
    page.feed(body.decode("utf-8", errors="replace"))
    return "paragraphs_seen_unverified" if page.long >= 2 else "body_not_established"


def reason(error):
    if isinstance(error, HTTPError):
        return f"http_{error.code}"
    if isinstance(error, FetchError):
        return str(error)
    if isinstance(error, ET.ParseError):
        return "invalid_xml"
    return type(error).__name__


def inspect(source, now, probe):
    mode = source["mode"]
    status = {"source": source["name"], "mode": mode, "feed_url": source["feed"]}
    if mode not in {"collect", "probe"}:
        status.update(feed=mode, article="not_requested")
        if source.get("hold_reason"):
            status["hold_reason"] = source["hold_reason"]
        return status, []
    if mode == "probe" and not probe:
        return status | {"feed": "policy_review_pending", "article": "not_requested"}, []
    attempts = 2 if mode == "collect" else 1
    for attempt in range(attempts):
        try:
            body, url = get(source["feed"])
            if source.get("format") == "federal-register":
                items = federal_register_items(body, source, now)
            elif source.get("format") == "bea-html":
                items = bea_items(body, source, url, now, status)
            else:
                items = feed_items(body, source, url, now)
            break
        except (FetchError, HTTPError, URLError, TimeoutError, ET.ParseError, json.JSONDecodeError, OSError, HTTPException) as error:
            status["feed"] = reason(error)
            if attempt + 1 == attempts or isinstance(error, (FetchError, ET.ParseError)) or (
                isinstance(error, HTTPError) and error.code < 500
            ):
                return status | {"article": "not_requested"}, []
    dated = sorted(item["published_at"] for item in items if item["published_at"])
    status |= {"feed": "ok", "entries": len(items), "dated_entries": len(dated),
               "oldest": dated[0] if dated else None, "newest": dated[-1] if dated else None}
    if probe and items:
        status["sample_url"] = items[0]["url"]
        try:
            status["article"] = sample(items[0]["url"])
        except (FetchError, HTTPError, URLError, TimeoutError, OSError, HTTPException) as error:
            status["article"] = reason(error)
    return status, items if mode == "collect" else []


def source_identity(url):
    normalized_url = normalized(url)
    parts = urlsplit(normalized_url)
    host = parts.hostname
    if host in {"www.federalregister.gov", "federalregister.gov", "public-inspection.federalregister.gov",
                "www.govinfo.gov", "govinfo.gov"}:
        match = re.search(r"/(20\d{2}-\d{5})(?:/|\.pdf$|\.html?$|$)", parts.path)
        if match:
            return "federal-register:" + match.group(1)
    return normalized_url


def published_sources(site):
    from awpe.articles import ArticleHTML

    result = set()
    for path in sorted((site / "news").glob("*.html")):
        article = ArticleHTML(path.read_bytes())
        for url in article.links:
            if not url:
                continue
            try:
                result.add(source_identity(url))
            except (FetchError, ValueError):
                continue
    return result


def consolidate(items, now):
    earliest = (now - MAX_AGE).isoformat()
    latest = (now + timedelta(minutes=10)).isoformat()
    unique = {}
    for item in reversed(items):
        when = item["published_at"]
        if when and earliest <= when <= latest:
            unique[item["url"]] = item
    return sorted(unique.values(), key=lambda item: (item["published_at"], item["url"]), reverse=True)


def collect(action, path, site=None):
    if action not in {"probe", "collect"}:
        raise SystemExit("expected probe or collect")
    now = datetime.now(timezone.utc)
    sources = json.loads(Path("awne/sources.json").read_text())
    with ThreadPoolExecutor(max_workers=5) as pool:
        results = list(pool.map(lambda source: inspect(source, now, action == "probe"), sources))
    all_items = [item for _, items in results for item in items]
    prior = json.loads(path.read_text()) if action == "collect" and path.exists() else {}
    candidates = consolidate(all_items + prior.get("candidates", []), now)
    excluded = 0
    if site:
        used = published_sources(site)
        fresh = [item for item in candidates if source_identity(item["url"]) not in used]
        excluded = len(candidates) - len(fresh)
        candidates = fresh
    report = {"checked_at": now.isoformat(), "sources": [status for status, _ in results],
              "excluded_published_source": excluded, "candidates": candidates}
    path.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n")
    print(json.dumps({"sources": report["sources"], "current_candidates": len(candidates), "excluded_published_source": excluded}, ensure_ascii=False))


if __name__ == "__main__":
    action, output, *inputs = sys.argv[1:]
    collect(action, Path(output), Path(inputs[0]) if inputs else None)
