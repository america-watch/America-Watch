"""V2 rehearsal only. Production still constructs awpe.engine.Engine."""
from pathlib import Path
from tempfile import TemporaryDirectory

from awne.collector import published_sources, source_identity
from awne.packet import load
from awne.topics import related
from awpe.articles import ArticleError, read_submission
from awpe.engine import (DAILY_LIMIT, Engine, GitFailure, alert, checkout_ref, git,
                         index_rows, jst_date, remote_ref)

MAIN = "refs/heads/main"


class GuardedEngine(Engine):
    """Recheck a staged batch against a clean remote snapshot before publication."""

    def _screen(self, paths):
        index = index_rows(self.root)
        known = {row["path"] for row in index}
        today = jst_date(self.now()).isoformat()
        used = {row["path"] for row in index if row["date"] == today}
        sources = published_sources(self.root)
        records = self.data["articles"]
        history = index + [r["row"] for r in records.values()
                           if r["status"] not in {"staged", "held"}]
        allowed = []
        for path in paths:
            record = records[path]
            if record["status"] != "staged":
                continue
            if path in known or (self.root / path).exists():
                # The parent verifies content, index and commit before recovering.
                allowed.append(path)
                continue
            row = record["row"]
            if row["date"] != today:
                self.record(record, "held", "publication_day_changed")
                continue
            if len(used) >= DAILY_LIMIT:
                self.record(record, "held", "publication_daily_limit")
                continue
            if related(row["title"], today, history):
                self.record(record, "held", "publication_possible_duplicate")
                continue
            folder = self.queue / "queue" / Path(path).stem
            try:
                read_submission(folder, self.config, jst_date(self.now()))
                urls = {source_identity(u) for u in load(folder / "article.json")["verified_sources"]}
            except (ArticleError, OSError, ValueError, TypeError):
                self.record(record, "staged", "staged_submission_unavailable", 3600)
                continue
            if urls and urls <= sources:
                self.record(record, "held", "publication_duplicate_source")
                continue
            if git(self.root, "log", "-1", "--format=%H", "--", path):
                self.record(record, "held", "previously_published_path")
                continue
            allowed.append(path)
            used.add(path)
            sources.update(urls)
            history.append(row)
        return allowed

    def publish(self, paths):
        records = self.data["articles"]
        if not any(records[p]["status"] == "staged" for p in paths):
            return
        root = self.root
        for attempt in range(2):
            # A rejected push must never become the next run's recovery evidence.
            with TemporaryDirectory(prefix="awne-publish-") as tmp:
                work = Path(tmp) / "site"
                checkout_ref(root, work, MAIN)
                try:
                    self.root = work
                    base = git(work, "rev-parse", "HEAD")
                    allowed = self._screen(paths)
                    if not allowed:
                        return
                    if remote_ref(work, self.ledger.ref) != git(self.ledger.root, "rev-parse", "HEAD"):
                        raise RuntimeError("ledger_advanced")
                    now = self.now()
                    today = jst_date(now).isoformat()
                    for path in allowed.copy():
                        if records[path]["row"]["date"] != today and not (work / path).exists():
                            self.record(records[path], "held", "publication_day_changed")
                            allowed.remove(path)
                    if not allowed:
                        return
                    if jst_date(now) != jst_date(now + 90):
                        for path in allowed:
                            self.record(records[path], "staged", "jst_boundary", 120)
                        return
                    try:
                        super().publish(allowed)
                    except GitFailure as error:
                        if (attempt or error.category != "conflict"
                                or any(records[p]["status"] != "staged" for p in allowed)
                                or remote_ref(work, MAIN) == base):
                            raise
                        alert("V2 main advanced, rechecking publication once")
                        continue
                    git(root, "merge", "--ff-only", git(work, "rev-parse", "HEAD"))
                    return
                finally:
                    self.root = root
                    git(root, "worktree", "remove", str(work))
