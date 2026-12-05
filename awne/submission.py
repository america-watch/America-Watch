"""Validate editorial drafts and stage an atomic AWPE-compatible queue commit."""
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import sys

from awpe.articles import ArticleError, JST, read_submission, stock_expiry
from awpe.engine import DAILY_LIMIT, RUN_LIMIT, git, index_rows, write_json

from awne.collector import published_sources, source_identity

JOURNAL = "awne-intake.json"


def manifest(folder):
    return json.loads((folder / "article.json").read_text(encoding="utf-8"))


def source_urls(row):
    return {source_identity(source) for source in row.get("verified_sources", [])}


def stage(site, queue, draft_root, ledger, config, now, *, production=False):
    today = now.astimezone(JST).date()
    datestr = today.isoformat()
    queue_dir = queue / "queue"
    if queue_dir.is_symlink() or draft_root.is_symlink():
        raise ArticleError("invalid_queue_or_draft_root")
    queue_dir.mkdir(exist_ok=True)
    published = index_rows(site)
    existing = [manifest(folder) for folder in sorted(queue_dir.iterdir())]
    delivered = list(ledger["articles"].values())
    paths = {r["path"] for r in published + existing} | set(ledger["articles"])
    titles = {r["title"].strip() for r in published + existing} | {
        r["row"]["title"].strip() for r in delivered
    }
    stories = {r["story_id"] for r in existing} | {r["story"] for r in delivered}
    sources = published_sources(site) | set().union(*(source_urls(r) for r in existing))
    journal = queue / JOURNAL
    admitted = json.loads(journal.read_text()) if journal.exists() else {}
    seen_today = {r["path"] for r in published + existing if r["date"] == datestr}
    seen_today.update(admitted.get(datestr, []))
    selected, held = [], {}
    for folder in sorted(draft_root.iterdir()):
        if len(selected) >= RUN_LIMIT or len(seen_today) >= DAILY_LIMIT:
            break
        try:
            row, html, story = read_submission(folder, config, today)
            if production and (
                "rehearsal" in story or any(marker in html for marker in (
                    "隔離試験".encode(), "検証用・掲載禁止".encode(), "公開禁止".encode(),
                ))
            ):
                raise ArticleError("rehearsal_draft")
            draft = manifest(folder)
            expires = stock_expiry(draft)
            if expires is not None:
                if now.timestamp() < expires - 8 * 3600:
                    raise ArticleError("stock_timestamp_in_future")
                if now.timestamp() >= expires:
                    raise ArticleError("stock_expired")
            verified = datetime.fromisoformat(draft["verified_at"])
            if verified > now or verified < now - timedelta(days=3):
                raise ArticleError("verification_outside_recent_window")
            if row["date"] < (today - timedelta(days=2)).isoformat():
                raise ArticleError("stale_story")
            if row["path"] in paths or (site / row["path"]).exists() or git(
                site, "log", "-1", "--format=%H", "--", row["path"]
            ) or row["title"].strip() in titles or story in stories:
                raise ArticleError("duplicate_story")
            urls = source_urls(draft)
            if urls and urls <= sources:
                raise ArticleError("duplicate_source_set")
        except (ArticleError, ValueError, TypeError, OSError) as exc:
            held[folder.name] = str(exc) if isinstance(exc, ArticleError) else type(exc).__name__
            continue
        selected.append((folder.name, row, draft, html))
        seen_today.add(row["path"])
        titles.add(row["title"].strip())
        paths.add(row["path"])
        stories.add(story)
        sources.update(urls)

    if not selected:
        return [], held
    files = []
    for slug, row, draft, html in selected:
        destination = queue_dir / slug
        destination.mkdir()
        write_json(destination / "article.json", draft)
        (destination / "article.html").write_bytes(html)
        files.extend((f"queue/{slug}/article.json", f"queue/{slug}/article.html"))
    admitted[datestr] = sorted(seen_today)
    cutoff = (today - timedelta(days=7)).isoformat()
    write_json(journal, {day: paths for day, paths in admitted.items() if day >= cutoff})
    git(queue, "add", JOURNAL, *files)
    git(queue, "commit", "-m", "AWNE: submit verified editorial drafts")
    return [row["path"] for _, row, _, _ in selected], held


def push_staged(queue, ref):
    if ref not in {"refs/heads/awpe/queue", "refs/heads/awne/rehearsal"}:
        raise ValueError("invalid_destination_ref")
    git(queue, "push", "origin", f"HEAD:{ref}")


def main():
    """Prepare a local commit for review. Publishing is a separate operation."""
    site, queue, drafts, ledger_path = map(Path, sys.argv[1:])
    if git(queue, "status", "--porcelain"):
        raise SystemExit("Rehearsal checkout must be clean")
    ledger = json.loads(ledger_path.read_text(encoding="utf-8"))
    config = json.loads((site / "awpe/config.json").read_text(encoding="utf-8"))
    admitted, held = stage(site, queue, drafts, ledger, config, datetime.now(timezone.utc))
    print(json.dumps({"admitted": admitted, "held": held}, ensure_ascii=False))


if __name__ == "__main__":
    main()
