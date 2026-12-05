"""Read-only Trend First rehearsal against the existing AWNE candidate collector."""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import re
import sys
import unicodedata
import xml.etree.ElementTree as ET

from awne.collector import FetchError, collect, get, normalized, reason, timestamp

FEEDS = {geo: f"https://trends.google.com/trending/rss?geo={geo}" for geo in ("JP", "US")}
WEIGHTS = Path(__file__).with_name("trend-first.json")


def words(value):
    return frozenset(re.findall(r"[a-z0-9]{2,}", unicodedata.normalize("NFKC", value).casefold()))


def read_region(geo, now):
    try:
        body, _ = get(FEEDS[geo])
        rows = []
        for item in ET.fromstring(body).findall("./channel/item"):
            name = item.findtext("title", "").strip()
            published = timestamp(item.findtext("pubDate"))
            if not name or not published or not now - timedelta(days=2) <= published <= now:
                continue
            traffic = re.sub(r"[^0-9]", "", item.findtext("{*}approx_traffic", "")) or "0"
            related = []
            for news in item.findall("{*}news_item"):
                try:
                    url = normalized(news.findtext("{*}news_item_url", ""))
                except FetchError:
                    continue
                related.append((url, news.findtext("{*}news_item_title", "")))
            rows.append({"name": name, "geo": geo, "traffic": int(traffic), "related": related})
        return {"url": FEEDS[geo], "status": "ok" if rows else "no_current_items", "items": len(rows)}, rows
    except (FetchError, OSError, ET.ParseError) as error:
        return {"url": FEEDS[geo], "status": reason(error), "items": 0}, []


def subjects(rows, config):
    selected = []
    ranked = sorted(rows, key=lambda row: row["traffic"], reverse=True)
    japan = [row for row in ranked if row["geo"] == "JP"]
    united_states = [row for row in ranked if row["geo"] == "US"]
    priority = japan[:3] + united_states[:2] + japan[3:] + united_states[2:]
    for row in priority:
        terms = words(row["name"])
        urls = {url for url, _ in row["related"]}
        aliases = set(terms)
        if not terms:
            for _, title in row["related"]:
                aliases.update(term for term in words(title)
                               if term.isalpha() and len(term) >= 4
                               and term not in {"with", "from", "that", "news"})
        if not aliases:
            continue
        duplicates = [
            subject for subject in selected
            if subject["urls"] & urls or subject["terms"] == aliases
            or len(subject["terms"] & aliases) >= max(3, min(len(subject["terms"]), len(aliases)) / 2)
        ]
        if duplicates:
            subject = duplicates[0]
            subject["urls"].update(urls)
            subject["terms"].update(aliases)
            if row["geo"] not in subject["regions"]:
                subject["regions"].append(row["geo"])
            continue
        if len(selected) < config["max_subjects"]:
            selected.append({"name": row["name"], "regions": [row["geo"]], "terms": aliases,
                             "urls": urls, "traffic": row["traffic"],
                             "reason": "JP priority" if row["geo"] == "JP" else "US search traffic"})
    return selected


def rank(candidates, selected, config, now):
    weights = config["weights"]
    ranked = []
    for item in candidates:
        title = words(item["title"])
        matched = [s["name"] for s in selected
                   if item["url"] in s["urls"] or len(title & s["terms"]) >= 2]
        published = timestamp(item.get("published_at"))
        fresh = max(0, 1 - (now - published).total_seconds() / 259200) if published else 0
        score = weights["trend"] * bool(matched) + weights["freshness"] * min(1, fresh)
        ranked.append(item | {"trend_subjects": matched, "metadata_score": round(score, 2)})
    return sorted(ranked, key=lambda row: row["metadata_score"], reverse=True)


def run(path):
    now = datetime.now(timezone.utc)
    config = json.loads(WEIGHTS.read_text())
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(lambda geo: read_region(geo, now), FEEDS))
    selected = subjects([row for _, rows in results for row in rows], config)
    collect("collect", path, Path.cwd())
    report = json.loads(path.read_text())
    report.update({
        "mode": "trend_first" if selected else "existing_collection_fallback",
        "trend_sources": [status for status, _ in results],
        "subjects": [{**s, "terms": sorted(s["terms"]), "urls": sorted(s["urls"])} for s in selected],
        "candidates": rank(report["candidates"], selected, config, now) if selected else report["candidates"],
    })
    path.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n")
    return report


if __name__ == "__main__":
    result = run(Path(sys.argv[1]))
    print(json.dumps({key: result[key] for key in ("mode", "trend_sources", "subjects")}, ensure_ascii=False))
    print("matched_candidates", sum(bool(row.get("trend_subjects")) for row in result["candidates"]))
