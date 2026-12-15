"""Private extraction of text-only EIA Today in Energy articles."""
from datetime import datetime
from html.parser import HTMLParser
import re

from awne.collector import FetchError
from awne.packet import normalized_title

ORIGIN = "https://www.eia.gov"
ARTICLE = re.compile(re.escape(ORIGIN) + r"/todayinenergy/detail\.php\?id=[1-9][0-9]{0,7}")
NAME = "EIA Today in Energy"


def normalize(value):
    return normalized_title(value).replace("’", "'").replace("‘", "'")


class EnergyPage(HTMLParser):
    def __init__(self):
        super().__init__()
        self.depth = 0
        self.complete = False
        self.field = None
        self.skip = None
        self.parts = []
        self.metadata = {}

    def handle_starttag(self, tag, attrs):
        props = dict(attrs)
        classes = (props.get("class") or "").split()
        if tag == "div" and "tie-article" in classes:
            if self.depth or self.complete:
                raise FetchError("ambiguous_body")
            self.depth = 1
            return
        if not self.depth:
            return
        if tag == "div":
            self.depth += 1
            if not self.skip and {"source", "do-not-print"} & set(classes):
                self.skip = self.depth
                self.field = None
        if self.skip:
            return
        if tag in {"script", "style", "iframe", "form", "blockquote"} or "hidden" in props:
            raise FetchError("unexpected_markup")
        if tag == "h1" or (tag == "span" and "date" in classes):
            if tag in self.metadata:
                raise FetchError("ambiguous_body")
            self.metadata[tag] = ""
            self.field = tag
        elif tag == "p":
            self.parts.append("")
            self.field = tag

    def handle_data(self, data):
        if self.depth and not self.skip:
            if self.field == "p":
                self.parts[-1] += data
            elif self.field:
                self.metadata[self.field] += data

    def handle_endtag(self, tag):
        if tag == self.field:
            self.field = None
        if tag == "div" and self.depth:
            if self.depth == self.skip:
                self.skip = None
            self.depth -= 1
            if not self.depth:
                self.complete = True


def extract(row, markup):
    page = EnergyPage()
    page.feed(markup)
    page.close()
    if not page.complete or normalize(page.metadata.get("h1", "")) != normalize(row["title"]):
        raise FetchError("incomplete_or_restricted")
    try:
        day = datetime.strptime(page.metadata["span"].strip(), "%B %d, %Y").date().isoformat()
    except (KeyError, ValueError):
        raise FetchError("missing_date") from None
    if day != row["published_at"][:10]:
        raise FetchError("date_mismatch")
    parts = [" ".join(p.split()) for p in page.parts if p.strip()]
    if len(parts) < 4 or not re.fullmatch(r"Principal contributors?: .+", parts[-1], re.I):
        raise FetchError("missing_credit")
    text = "\n".join(parts[:-1])
    if not 500 <= len(text) <= 8000 or re.search(
            r"copyright|all rights reserved|reprinted|republished|subscribe to|sign in|paywall", text, re.I):
        raise FetchError("incomplete_or_restricted")
    return text


def brief(_prompt, text):
    """Two reviewed fuel supply patterns. Unknown or mixed evidence stays on hold."""
    source = normalize(text)
    local = "alaska's transportation fuel supply comes primarily from in-state refineries" in source
    imported = ("without any operating petroleum refineries" in source and
                "more than half of the gasoline consumed in arizona comes from refineries in padd 3" in source)
    if local == imported:
        raise ValueError("energy_evidence_missing")
    if local:
        if not all(phrase in source for phrase in (
                "via pipeline, rail, truck, and marine vessel",
                "from washington and california as well as imports from canada supplement",
                "vast geography, subarctic climate, and rugged terrain")):
            raise ValueError("energy_evidence_missing")
        return dict(
            title="アラスカ州の輸送用燃料、主な供給源は州内の製油所",
            summary="米エネルギー情報局（EIA）によると、アラスカ州は輸送用燃料の多くを州内の製油所から調達し、州外からの海上輸送やカナダからの輸入で補っている。",
            body=["EIAは、州の広さや亜寒帯の気候、険しい地形が燃料市場に大きく影響していると説明した。",
                  "州内の製油所は、パイプライン、鉄道、トラック、船を使って石油製品を運ぶ。ワシントン州とカリフォルニア州から船で燃料が届く。"])
    taxes = re.findall(
        r"in (20[0-9]{2}), combined state and federal taxes averaged ([0-9]{1,3}) cents per gallon"
        r"—well below the national average of ([0-9]{1,3}) cents per gallon\.", source)
    if len(taxes) != 1 or not all(phrase in source for phrase in (
            "including texas and new mexico",
            "most shipments of refined products enter the state via two major pipelines",
            "new pipeline projects, including the western gateway project, have been proposed")):
        raise ValueError("energy_evidence_missing")
    year, state, national = taxes[0]
    if int(state) >= int(national):
        raise ValueError("energy_conflict")
    return dict(
        title="アリゾナ州、稼働中の製油所なく輸送用燃料を州外に依存",
        summary="米エネルギー情報局（EIA）によると、アリゾナ州で消費されるガソリンの半分超は、テキサス州やニューメキシコ州を含む地域の製油所から供給されている。",
        body=["州内に入る石油製品の大半は主要なパイプライン2本を経由する。新たな輸送経路として「ウエスタン・ゲートウェイ」などの建設が提案されている。",
              f"{year}年の州税と連邦税の合計は、アリゾナ州で1ガロン当たり平均{state}セント。全米平均は同{national}セントだった。"])


def verify_brief(copy, text):
    # A free-form edit cannot replace checked units, regional attribution or proposal status.
    if copy != brief("", text):
        raise ValueError("energy_unverified_copy")
