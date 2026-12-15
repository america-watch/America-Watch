"""Development-only text acquisition. Never persist the returned text."""
from datetime import datetime
from html.parser import HTMLParser
import re
from urllib.error import HTTPError
from urllib.request import build_opener, HTTPRedirectHandler, Request
from urllib.robotparser import RobotFileParser

from awne import energy, nasa
from awne.facts import prison_months
from awne.collector import AGENT, MAX_BYTES, FetchError
from awne.packet import excluded, normalized_title

ORIGIN = "https://www.federalreserve.gov"
JUSTICE = "https://www.justice.gov"
OPA = re.compile(re.escape(JUSTICE) + r"/opa/pr/[a-z0-9]+(?:-[a-z0-9]+)*")
RELEASE = re.compile(re.escape(ORIGIN) + r"/newsevents/pressreleases/monetary([0-9]{8})a\.htm")


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args):
        raise FetchError("redirect_hold")


def read(url):
    with build_opener(NoRedirect()).open(Request(url, headers={"User-Agent": AGENT}), timeout=9) as response:
        expected = "text/plain" if url.endswith("/robots.txt") else "text/html"
        if response.status != 200 or response.headers.get_content_type() != expected:
            raise FetchError("unexpected_response")
        data = response.read(MAX_BYTES + 1)
        if len(data) > MAX_BYTES:
            raise FetchError("too_large")
        return data.decode("utf-8-sig")


class Release(HTMLParser):
    def __init__(self, justice=False):
        self.justice = justice
        super().__init__()
        self.article = self.depth = 0
        self.complete = self.paragraph = self.heading = False
        self.title = self.date = ""
        self.in_date = False
        self.parts = []

    def handle_starttag(self, tag, attrs):
        props = dict(attrs)
        if tag == "title" and not self.title:
            self.heading = True
        if self.justice and self.article and tag == "time" and not self.date:
            self.date = props.get("datetime", "")[:10]
        if tag == "p" and props.get("class") == "article__time":
            self.in_date = True
        if tag == "div":
            if (props.get("class") == "node-content node-press-release" if self.justice
                    else props.get("id") == "article"):
                self.article = 1
            elif self.article:
                self.article += 1
                if (("field_body" in props.get("class", "").split()) if self.justice
                        else props.get("class") == "col-xs-12 col-sm-8 col-md-8"):
                    if self.complete or self.depth:
                        raise FetchError("ambiguous_body")
                    self.depth = self.article
        if self.depth:
            if tag in {"script", "style", "iframe", "form"} or "hidden" in props:
                raise FetchError("unexpected_markup")
            if tag == "p":
                self.paragraph = True
                self.parts.append("")

    def handle_endtag(self, tag):
        if tag == "title":
            self.heading = False
        if tag == "p":
            self.in_date = False
            self.paragraph = False
        if tag == "div" and self.article:
            if self.depth == self.article:
                self.complete = True
                self.depth = 0
                self.paragraph = False
            self.article -= 1

    def handle_data(self, data):
        if self.in_date:
            self.date += data
        if self.heading:
            self.title += data
        if self.paragraph:
            self.parts[-1] += data


def approved_origin(row):
    url = row["url"]
    if row["source"] == nasa.NAME and nasa.URL.fullmatch(url):
        return nasa.ORIGIN
    match = RELEASE.fullmatch(url)
    justice = (row["source"] == "Department of Justice" and bool(OPA.fullmatch(url))
               and re.search(r"\b(?:indictment|indicted|charged)\b", row["title"], re.I)
               and not re.search(r"\b(?:sentenced|convicted|acquitted|dismissed|pleads?|pleaded)\b", row["title"], re.I))
    if (row["source"] == "Department of Justice" and OPA.fullmatch(url)
            and " sentenced for " in row["title"].casefold()):
        justice = True
    fed = (row["source"] == "Federal Reserve" and match
           and match[1] == row["published_at"][:10].replace("-", "")
           and row["title"] == "Federal Reserve issues FOMC statement")
    eia = row["source"] == energy.NAME and energy.ARTICLE.fullmatch(url)
    if excluded(row["source"], url) or not (justice or fed or eia):
        raise FetchError("policy_hold")
    return energy.ORIGIN if eia else JUSTICE if justice else ORIGIN


def original(row, request=read):
    origin = approved_origin(row)
    url = row["url"]
    justice = origin == JUSTICE
    robots = RobotFileParser()
    try:
        rules = request(origin + "/robots.txt")
    except HTTPError as error:
        if error.code not in (404, 410):
            raise FetchError("robots_unavailable") from None
        rules = ""
    robots.parse(rules.splitlines())
    if not robots.can_fetch(AGENT, url) or robots.crawl_delay(AGENT) or robots.request_rate(AGENT):
        raise FetchError("robots_hold")
    if origin == nasa.ORIGIN:
        return nasa.extract(row, request(url))
    if origin == energy.ORIGIN:
        return energy.extract(row, request(url))
    page = Release(justice)
    page.feed(request(url))
    page.close()
    body = "\n".join(" ".join(p.split()) for p in page.parts if p.strip())
    if justice:
        title = "Office of Public Affairs | " + row["title"] + " | United States Department of Justice"
        day = page.date
        sentencing = " sentenced for " in row["title"].casefold()
        if sentencing and not prison_months(body):
            raise FetchError("unsupported_release")
        if not sentencing and prison_months(body):
            raise FetchError("unsupported_release")
        if len(page.parts) < 3 or (not sentencing and not re.search(r"indictment|charged", body, re.I)):
            raise FetchError("unsupported_release")
    else:
        title = "Federal Reserve Board - " + row["title"]
        try:
            day = datetime.strptime(page.date.strip(), "%B %d, %Y").date().isoformat()
        except ValueError:
            raise FetchError("missing_date") from None
        if "Voting for" not in body:
            raise FetchError("incomplete_or_restricted")
    if (day != row["published_at"][:10] or not page.complete
            or normalized_title(page.title) != normalized_title(title)
            or not 500 <= len(body) <= 8000
            or re.search("copyright|subscribe to|sign in|paywall", body, re.I)):
        raise FetchError("incomplete_or_restricted")
    return body


def fetch_reason(error):
    """Only publish known failure labels, never remote messages or response bodies."""
    allowed = {"redirect_hold", "unexpected_response", "too_large", "ambiguous_body",
               "unexpected_markup", "policy_hold", "robots_unavailable", "robots_hold",
               "unsupported_release", "missing_date", "date_mismatch", "missing_credit", "incomplete_or_restricted", "empty_body"}
    if isinstance(error, FetchError) and str(error) in allowed:
        return str(error)
    if isinstance(error, HTTPError):
        return f"http_{error.code}" if isinstance(error.code, int) else "http_error"
    return type(error).__name__
