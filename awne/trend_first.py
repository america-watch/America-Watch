"""Read-only Trend First rehearsal against the existing AWNE candidate collector."""
import argparse
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, time, timedelta, timezone
from html import unescape
import json
from pathlib import Path
import re
import unicodedata
import xml.etree.ElementTree as ET
from zoneinfo import ZoneInfo

from awne.collector import FetchError, collect, get, normalized, reason, timestamp

FEEDS = {geo: f"https://trends.google.com/trending/rss?geo={geo}" for geo in ("JP", "US")}
TRENDS24 = {"JP": "https://trends24.in/japan/", "US": "https://trends24.in/united-states/"}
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


def read_trends24(geo, now):
    url = TRENDS24[geo]
    status = {"url": url, "items": 0}
    try:
        body, _ = get(url)
        page = body.decode("utf-8")
        card = re.search(
            r'<h3\b[^>]*\bdata-timestamp=["\']?([0-9.]+)[^>]*>[^<]*</h3>'
            r'(?:(?!<h3\b).)*?<ol\s+class=["\']?trend-card__list["\']?[^>]*>(.*?)</ol>',
            page, re.S,
        )
        if not card:
            raise FetchError("missing_trend_card")
        observed = datetime.fromtimestamp(float(card[1]), timezone.utc)
        if not now - timedelta(hours=3) <= observed <= now:
            raise FetchError("stale_or_future_trend_card")
        names = re.findall(r'<a\b[^>]*\bclass=["\']?trend-link["\']?[^>]*>([^<]+)</a>', card[2])
        rows = [{"name": unescape(name).strip(), "geo": geo, "traffic": None,
                 "position": index, "related": []}
                for index, name in enumerate(names, 1) if name.strip()]
        if not rows:
            raise FetchError("empty_trend_card")
        return status | {"status": "ok", "items": len(rows), "observed_at": observed.isoformat()}, rows
    except (FetchError, OSError, ValueError, OverflowError) as error:
        return status | {"status": reason(error)}, []


def survey_region(geo, now, provider):
    if provider == "trends24":
        lookup, rows = read_trends24(geo, now)
        if rows:
            return [lookup], rows
        fallback, rows = read_region(geo, now)
        return [lookup, fallback], rows
    status, rows = read_region(geo, now)
    return [status], rows


def survey_slot(now, config):
    zone = ZoneInfo(config["survey_timezone"])
    local = now.astimezone(zone)
    hours = config["survey_hours"]
    day = local.date() if local.hour >= hours[0] else local.date() - timedelta(days=1)
    hour = max((hour for hour in hours if hour <= local.hour), default=hours[-1])
    return datetime.combine(day, time(hour), zone)


def subject_metadata(row):
    terms = words(row["name"]) - {"de", "vs", "the", "and", "for", "with", "from"}
    urls = {url for url, _ in row["related"]}
    if not terms:
        terms = frozenset(
            term for _, title in row["related"] for term in words(title)
            if term.isalpha() and len(term) >= 4 and term not in {"with", "from", "that", "news"}
        )
    return {"name": row["name"], "regions": [row["geo"]], "terms": set(terms),
            "urls": urls, "traffic": row["traffic"], "position": row.get("position")}


def same_event(left, right):
    common = left["terms"] & right["terms"]
    return bool(left["urls"] & right["urls"] or common and (
        len(common) >= 2 and (common == left["terms"] or common == right["terms"])
        or left["terms"] == right["terms"]
        or len(common) >= max(3, min(len(left["terms"]), len(right["terms"])) / 2)
    ))


def subjects(rows, config):
    ranked = sorted(rows, key=lambda row: -row["position"] if "position" in row else row["traffic"], reverse=True)
    japan = [subject_metadata(row) for row in ranked if row["geo"] == "JP"][:config["jp_limit"]]
    united_states = [subject_metadata(row) for row in ranked if row["geo"] == "US"][:config["us_limit"]]
    unique = []
    for subject in united_states:
        duplicate = next((prior for prior in unique if same_event(prior, subject)), None)
        if duplicate is None:
            unique.append(subject)
        else:
            duplicate["terms"].update(subject["terms"])
            duplicate["urls"].update(subject["urls"])
    for subject in unique:
        match = next((row for row in japan if same_event(subject, row)), None)
        subject["reason"] = "US source ranking"
        if match:
            subject["regions"].append("JP")
            subject["terms"].update(match["terms"])
            subject["urls"].update(match["urls"])
            subject["reason"] = "US trend with JP overlap"
    return sorted(unique, key=lambda subject: "JP" not in subject["regions"])[:config["max_subjects"]]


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


def snapshot(now, config):
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(lambda geo: survey_region(geo, now, config["trend_provider"]), FEEDS))
    selected = subjects([row for _, rows in results for row in rows], config)
    return {
        "survey_slot": survey_slot(now, config).isoformat(),
        "surveyed_at": now.isoformat(),
        "trend_sources": [status for statuses, _ in results for status in statuses],
        "subjects": [{**subject, "terms": sorted(subject["terms"]), "urls": sorted(subject["urls"])}
                     for subject in selected],
    }


def run(path, survey, config, now):
    selected = survey["subjects"]
    collect("collect", path, Path.cwd(), additional_sources=config["additional_sources"])
    report = json.loads(path.read_text())
    report.update(survey)
    report["mode"] = "trend_first" if selected else "existing_collection_fallback"
    if selected:
        subjects_for_ranking = [{**subject, "terms": set(subject["terms"])} for subject in selected]
        report["candidates"] = rank(report["candidates"], subjects_for_ranking, config, now)
    path.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n")
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("output", type=Path)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--survey-only", action="store_true")
    mode.add_argument("--from-survey", type=Path)
    args = parser.parse_args()
    config = json.loads(WEIGHTS.read_text())
    now = datetime.now(timezone.utc)
    survey = json.loads(args.from_survey.read_text()) if args.from_survey else snapshot(now, config)
    if args.survey_only:
        args.output.write_text(json.dumps(survey, ensure_ascii=False, indent=2) + "\n")
    else:
        result = run(args.output, survey, config, now)
        print("matched_candidates", sum(bool(row.get("trend_subjects")) for row in result["candidates"]))
    print(json.dumps(survey, ensure_ascii=False))
