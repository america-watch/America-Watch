"""Convert a packet-bound plain-text draft into the existing AWPE format."""
from datetime import datetime
from html import escape

from awne.packet import excluded
from awpe.articles import JST

REQUIRED = ("packet_id", "candidate_id", "category", "title", "summary",
            "source_name", "source_published_at", "source_url", "verified_at")


def slug_for(packet, candidate):
    return f"{packet['date']}-{candidate['story_id']}"


def render(item, packets, config, now, slug):
    if any(not isinstance(item.get(key), str) or not item[key].strip() for key in REQUIRED):
        raise ValueError("invalid_draft_fields")
    body = item.get("body")
    if not isinstance(body, list) or not body or any(
        not isinstance(paragraph, str) or not paragraph.strip() for paragraph in body
    ):
        raise ValueError("invalid_draft_body")
    packet = packets.get(item["packet_id"])
    if not packet or not packet["can_edit"] or packet["max_submissions"] < 1:
        raise ValueError("packet_unavailable")
    expiry = datetime.fromisoformat(packet["expires_at"])
    if now >= expiry or packet["date"] != now.astimezone(JST).date().isoformat():
        raise ValueError("packet_expired")
    candidate = next((row for row in packet["candidates"]
                      if row["candidate_id"] == item["candidate_id"]), None)
    if not candidate or slug != slug_for(packet, candidate):
        raise ValueError("candidate_mismatch")
    mapping = {"category": "category", "source_name": "source",
               "source_published_at": "published_at", "source_url": "url"}
    if any(item[key] != candidate[value] for key, value in mapping.items()):
        raise ValueError("candidate_source_mismatch")
    if excluded(candidate["source"], candidate["url"]):
        raise ValueError("source_excluded")
    verified = datetime.fromisoformat(item["verified_at"])
    if verified.tzinfo is None or not datetime.fromisoformat(packet["generated_at"]) <= verified <= now:
        raise ValueError("invalid_verification_time")

    row = {
        "date": packet["date"], "category": item["category"], "path": f"news/{slug}.html",
        "title": item["title"].strip(), "summary": item["summary"].strip(),
        "story_id": candidate["story_id"], "candidate_id": candidate["candidate_id"],
        "packet_id": packet["packet_id"], "verified_at": item["verified_at"],
        "verified_sources": [candidate["url"]],
    }
    title, summary, category = (escape(row[key]) for key in ("title", "summary", "category"))
    url = escape(config["base_url"] + row["path"])
    source, link = escape(candidate["source"]), escape(candidate["url"])
    paragraphs = "".join(f"<p>{escape(paragraph)}</p>" for paragraph in body)
    published = datetime.fromisoformat(candidate["published_at"]).date().isoformat()
    return row, f"""<!doctype html>
<html lang="ja"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{title}</title><meta name="description" content="{summary}">
<link rel="canonical" href="{url}">
<meta property="og:url" content="{url}"><meta property="og:type" content="article">
<meta property="og:site_name" content="{escape(config['site_name'])}">
<meta property="og:title" content="{title}"><meta property="og:description" content="{summary}">
<meta name="twitter:card" content="summary">
<meta name="twitter:site" content="{escape(config['twitter_site'])}">
<meta name="twitter:title" content="{title}"><meta name="twitter:description" content="{summary}">
</head><body><header><a href="../index.html">America Watch</a></header>
<main><article><p>{row['date']} | {category}</p><h1>{title}</h1><p>{summary}</p>
{paragraphs}
<p>出典：<a href="{link}">{source}（{published}）</a></p>
<p>本記事は出典記事の主要な内容を日本語で要約・再構成したものです。全文翻訳ではありません。</p>
</article></main></body></html>
"""
