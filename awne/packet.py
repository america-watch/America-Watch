"""Build the bounded, read-only input to an editorial run."""
from datetime import datetime, timedelta
from hashlib import sha256
import json
import unicodedata
from urllib.parse import urlsplit

from awne.collector import FetchError, MAX_AGE, published_sources, safe_url, source_identity
from awpe.articles import JST
from awpe.engine import DAILY_LIMIT, index_rows

EXCLUDED = {"breitbart", "new york post", "the daily wire", "newsmax",
            "the federalist", "theblaze", "washington examiner"}
EXCLUDED_DOMAINS = {"breitbart.com", "nypost.com", "dailywire.com", "newsmax.com",
                    "thefederalist.com", "theblaze.com", "washingtonexaminer.com"}


def normalized_title(value):
    return " ".join(unicodedata.normalize("NFKC", value).casefold().split())


def excluded(source, url):
    host = urlsplit(url).hostname or ""
    return normalized_title(source) in EXCLUDED or any(
        host == domain or host.endswith("." + domain) for domain in EXCLUDED_DOMAINS
    )


MAX_PER_SOURCE = 2


def candidate_fields(row):
    """Match the mandatory metadata requirements of the packet-bound intake."""
    if not isinstance(row, dict) or any(
        not isinstance(row.get(key), str) or not row[key].strip()
        for key in ("url", "source", "title", "published_at", "category")
    ):
        return None
    try:
        host = safe_url(row["url"]).hostname
        published = datetime.fromisoformat(row["published_at"])
        if published.tzinfo is None:
            return None
    except (FetchError, ValueError, TypeError):
        return None
    return host, published


def document_hunter_candidate(row, host):
    return (row.get("requires_document_hunter_check") is True
            or normalized_title(row["source"]) == "federal register"
            or any(host == domain or host.endswith("." + domain)
                   for domain in ("federalregister.gov", "govinfo.gov")))


def load(path):
    if path.is_symlink():
        raise ValueError("unexpected_symlink")
    return json.loads(path.read_text(encoding="utf-8"))


def identity(url):
    return sha256(source_identity(url).encode()).hexdigest()[:24]


def build(site, snapshot, inbox, queue, ledger, now):
    """Return an editorial packet, failing closed if a required snapshot is unavailable."""
    day = now.astimezone(JST).date()
    expires = min(now + timedelta(hours=2),
                  datetime.combine(day + timedelta(days=1), datetime.min.time(), JST))
    packet = {
        "generated_at": now.isoformat(), "date": day.isoformat(),
        "candidate_store_updated_at": snapshot.get("checked_at"),
        "expires_at": expires.isoformat(), "can_edit": False,
        "hold_reason": None, "candidates": [], "max_submissions": 0,
    }
    if not all(path.is_dir() and not path.is_symlink() for path in (inbox, queue / "queue")):
        packet["hold_reason"] = "INPUT_UNAVAILABLE"
        return finalize(packet)
    updated = datetime.fromisoformat(snapshot["checked_at"])
    if not timedelta(0) <= now - updated < timedelta(hours=3):
        packet["hold_reason"] = "STALE_CANDIDATE_STORE"
        return finalize(packet)

    published = index_rows(site)
    queued = [load(path) for path in (queue / "queue").glob("*/article.json")]
    received = []
    for path in inbox.glob("*.json"):
        item = load(path)
        if "article" in item:
            received.append(item["article"])
        elif "candidate_id" in item:
            received.append(dict(item, date=path.stem[:10], path=f"news/{path.stem}.html"))
    delivered = [dict(record["row"], story_id=record["story"])
                 for record in ledger["articles"].values()]
    rows = published + queued + received + delivered
    sources = published_sources(site)
    for row in rows:
        urls = row.get("verified_sources") or ([row["source_url"]] if row.get("source_url") else [])
        sources.update(source_identity(url) for url in urls)
    titles = {normalized_title(row["title"]) for row in rows}
    seen_ids = {row.get("candidate_id") for row in rows}
    stories = {row.get("story_id") for row in rows}

    today = day.isoformat()
    counts = [{row.get("path") or row["candidate_id"] for row in group if row.get("date") == today}
              for group in (published, received, queued, delivered)]
    used = len(set().union(*counts))
    packet.update(published_today=len(counts[0]), inbox_today=len(counts[1]),
                  queued_today=len(counts[2]), unique_today=used,
                  remaining_today=max(0, DAILY_LIMIT - used))
    if used >= DAILY_LIMIT:
        packet["hold_reason"] = "DAILY_LIMIT"
        return finalize(packet)

    allowed = {state["source"] for state in snapshot["sources"] if state["feed"] == "ok"}
    seen_titles = set()
    seen_candidates = set()
    exclusions = {}
    def skip(reason):
        exclusions[reason] = exclusions.get(reason, 0) + 1

    candidates = []
    for row in snapshot["candidates"]:
        fields = candidate_fields(row)
        if fields is None:
            skip("invalid_metadata")
            continue
        host, published_at = fields
        url, source = row["url"], row["source"]
        if document_hunter_candidate(row, host):
            skip("document_hunter_review")
            continue
        if excluded(source, url):
            skip("source_excluded")
            continue
        if source not in allowed:
            skip("source_not_ready")
            continue
        if not timedelta(0) <= now - published_at <= MAX_AGE:
            skip("outside_freshness_window")
            continue
        candidates.append((published_at, row))

    source_counts = {}
    for _, row in sorted(candidates, key=lambda value: value[0], reverse=True):
        url, source = row["url"], row["source"]
        source_group = normalized_title(source)
        source_key = source_identity(url)
        candidate = identity(url)
        story = "source-" + candidate
        title = normalized_title(row["title"])
        if (source_key in sources or candidate in seen_ids or story in stories or title in titles
                or title in seen_titles or candidate in seen_candidates):
            skip("duplicate")
            continue
        if source_counts.get(source_group, 0) >= MAX_PER_SOURCE:
            skip("source_limit")
            continue
        source_counts[source_group] = source_counts.get(source_group, 0) + 1
        seen_candidates.add(candidate)
        seen_titles.add(title)
        packet["candidates"].append({
            "candidate_id": candidate, "story_id": story, "title": row["title"],
            "source": source, "published_at": row["published_at"], "url": url,
            "category": row["category"], "summary": row.get("summary", ""),
            "source_status": "eligible", "duplicate_check": "no_exact_match",
            "priority_reason": "newest_first", "priority": len(packet["candidates"]) + 1,
        })
        if len(packet["candidates"]) == 8:
            break
    packet["candidate_exclusions"] = exclusions
    packet["can_edit"] = bool(packet["candidates"])
    packet["max_submissions"] = int(packet["can_edit"])
    if not packet["can_edit"]:
        packet["hold_reason"] = "NO_ELIGIBLE_CANDIDATE"
    return finalize(packet)


def finalize(packet):
    payload = json.dumps(packet, sort_keys=True, ensure_ascii=False)
    packet["packet_id"] = sha256(payload.encode()).hexdigest()[:24]
    return packet
