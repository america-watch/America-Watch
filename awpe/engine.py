"""AWPE scheduled runner. Git pushes are the durable transaction boundaries."""
from datetime import date, datetime, timedelta
from http.client import HTTPException
import json
import os
from pathlib import Path
import re
import subprocess
from tempfile import TemporaryDirectory
import time
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from awpe.articles import ArticleError, JST, digest, read_submission, stock_expiry, verify_public
from awpe.buffer import Buffer, BufferError


DAY = 86400
RUN_LIMIT = 2
PAGES_RETRY_DELAYS = (15, 30, 45, 60)
DAILY_LIMIT = 12
DELIVERY_HOURS_JST = {7, 10, 12, 17, 20, 22}
DELIVERY_GRACE_MINUTES = 20
STOCK_TARGET = 4
DELIVERY_CRON = "0 1,3,8,11,13,22 * * *"
VERSION = 1
TRACKED = {"in_flight", "unknown", "accepted"}
TERMINAL = {"sent", "held"}
URL_PROMPT = "詳細・出典はこちら👇"


def git(root, *args, env=None, stdin=None):
    result = subprocess.run(
        ["git", *args], cwd=root, env=env, input=stdin,
        text=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE, check=False
    )
    if result.returncode:
        raise RuntimeError(f"git_{args[0]}_failed")
    return result.stdout.strip()


def write_json(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def remote_ref(root, ref):
    result = git(root, "ls-remote", "--refs", "origin", ref)
    return result.split()[0] if result else None


def checkout_ref(root, path, ref):
    git(root, "fetch", "--no-tags", "origin", ref)
    git(root, "worktree", "add", "--detach", str(path), "FETCH_HEAD")


def initial_ledger():
    return {"version": VERSION, "articles": {}, "requests": [], "attempts": [], "queue_errors": {}}


class Ledger:
    def __init__(self, root, ref):
        self.root = root
        self.ref = ref
        self.path = root / "ledger.json"
        self.data = json.loads(self.path.read_text(encoding="utf-8"))
        if self.data["version"] != VERSION:
            raise RuntimeError("unsupported_ledger_version")

    def save(self):
        write_json(self.path, self.data)
        git(self.root, "add", "ledger.json")
        if git(self.root, "status", "--porcelain", "--", "ledger.json"):
            git(self.root, "commit", "-m", "AWPE: update delivery ledger")
            git(self.root, "push", "origin", f"HEAD:{self.ref}")


def initialize(root, state, config):
    ref = config["ledger_ref"]
    if remote_ref(root, ref):
        raise RuntimeError("ledger_already_exists")
    tree = git(root, "mktree", stdin="")
    commit = git(root, "commit-tree", tree, stdin="AWPE: initialize delivery ledger\n")
    git(root, "worktree", "add", "--detach", str(state), commit)
    write_json(state / "ledger.json", initial_ledger())
    git(state, "add", "ledger.json")
    git(state, "commit", "-m", "AWPE: create delivery ledger")
    git(state, "push", "origin", f"HEAD:{ref}")


def jst_date(timestamp):
    return datetime.fromtimestamp(timestamp, JST).date()


def alert(message, level="warning"):
    print(f"::{level}::{message}", flush=True)
    summary = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary:
        with open(summary, "a", encoding="utf-8") as output:
            print(f"- {message}", file=output)


def post_text(title, url):
    # X treats a shortened URL as 23 characters. Counting non-Latin text as
    # two units is conservative and keeps the title plus fixed suffix below 280.
    if any(ord(character) < 32 for character in title) or "http" in title.lower():
        raise ArticleError("invalid_x_title")
    suffix = "\n\n" + URL_PROMPT + "\n"
    limit = 280 - 23 - sum(1 if ord(character) <= 0x7F else 2 for character in suffix) - 2
    shortened = ""
    for character in title:
        limit -= 1 if ord(character) <= 0x7F else 2
        if limit < 0:
            break
        shortened += character
    if shortened != title:
        shortened = shortened.rstrip() + "…"
    return shortened + suffix + url


def index_rows(root):
    return json.loads((root / "articles.json").read_text(encoding="utf-8"))


def stage_publication(root, entries):
    if not entries:
        return
    index = root / "articles.json"
    old_rows = index_rows(root)
    rows = [row for row, _ in entries] + old_rows
    rows.sort(key=lambda row: row["date"], reverse=True)
    # Keep legacy row order within each date and preserve all existing fields.
    write_json(index, rows)
    paths = []
    for row, content in entries:
        path = root / row["path"]
        path.parent.mkdir(exist_ok=True)
        with path.open("xb") as output:
            output.write(content)
        paths.append(row["path"])
    git(root, "add", "articles.json", *paths)
    git(root, "commit", "-m", "AWPE: publish queued articles")
    git(root, "push", "origin", "HEAD:refs/heads/main")


def request_pages_build():
    api = os.environ["GITHUB_API_URL"]
    repo = os.environ["GITHUB_REPOSITORY"]
    request = Request(f"{api}/repos/{repo}/pages/builds", method="POST", headers={
        "Authorization": "Bearer " + os.environ["AWPE_GITHUB_TOKEN"],
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
    })
    try:
        with urlopen(request, timeout=25) as response:
            if response.status != 201:
                raise ArticleError("pages_build_unexpected_status")
    except HTTPError as error:
        raise ArticleError(f"pages_build_http_{error.code}") from None
    except (URLError, OSError, HTTPException):
        raise ArticleError("pages_build_transport") from None


class Engine:
    def __init__(self, root, queue, ledger, config, key, clock=time.time, wait=time.sleep):
        self.root = root
        self.queue = queue
        self.ledger = ledger
        self.data = ledger.data
        self.config = config
        self.clock = clock
        self.wait = wait
        self.buffer = Buffer(config, key, self.reserve_request, self.observe_quota)

    def now(self):
        return int(self.clock())

    def reserve_request(self):
        now = self.now()
        if now < self.data.get("api_pause_until", 0):
            raise BufferError("buffer_cooldown", rejected=True)
        self.data["requests"] = [when for when in self.data["requests"] if when > now - 30 * DAY]
        if len(self.data["requests"]) >= self.config["api_budget_30d"]:
            raise BufferError("buffer_local_30d_limit", rejected=True)
        self.data["requests"].append(now)
        self.ledger.save()

    def observe_quota(self, policies):
        now = self.now()
        self.data["policies"] = {
            name: {"remaining": item["remaining"], "until": now + item["reset"], "30_day": item["30_day"]}
            for name, item in policies.items()
        }
        pauses = [
            item["until"] for item in self.data["policies"].values()
            if item["remaining"] <= (self.config["shared_quota_reserve"] if item["30_day"] else 2)
        ]
        if not any(item["30_day"] for item in self.data["policies"].values()):
            pauses.append(now + DAY)
            self.data["last_buffer_error"] = {"reason": "buffer_30d_header_missing", "at": now}
            alert("Buffer dispatch HOLD (30-day shared quota header unavailable)")
        if pauses:
            self.data["api_pause_until"] = max(pauses)
        self.ledger.save()

    def daily_remaining(self):
        today = jst_date(self.now())
        return DAILY_LIMIT - sum(jst_date(when) == today for when in self.data["attempts"])

    def delivery_slot_available(self, now):
        if self.config.get("scheduled_delivery_enabled") is not True:
            return True
        local = datetime.fromtimestamp(now, JST)
        if local.hour not in DELIVERY_HOURS_JST or local.minute >= DELIVERY_GRACE_MINUTES:
            return False
        start = int(local.replace(minute=0, second=0, microsecond=0).timestamp())
        return sum(start <= when <= now for when in self.data["attempts"]) < RUN_LIMIT

    def stock_report(self, now):
        local = datetime.fromtimestamp(now, JST)
        starts = [local.replace(hour=hour, minute=0, second=0, microsecond=0) + timedelta(days=day)
                  for day in (0, 1) for hour in sorted(DELIVERY_HOURS_JST)]
        slot = next(int(start.timestamp()) for start in starts
                    if start + timedelta(minutes=DELIVERY_GRACE_MINUTES) > local
                    and sum(int(start.timestamp()) <= when <= now for when in self.data["attempts"]) < RUN_LIMIT)
        eligible_at = max(now, slot)
        ready = sorted(path for path, record in self.data["articles"].items()
                       if record["status"] == "published" and record.get("public_verified_at") is not None
                       and record["next_check"] <= eligible_at
                       and record.get("stock_expires_at", 0) > eligible_at)
        return {"checked_at": now, "slot_starts_at": slot, "ready_paths": ready,
                "ready_count": len(ready), "shortfall": max(0, RUN_LIMIT - len(ready)),
                "target_gap": max(0, STOCK_TARGET - len(ready))}

    def save_stock_report(self):
        report = self.stock_report(self.now())
        self.data["stock"] = report
        self.ledger.save()
        alert(f"Next delivery window: {report['ready_count']} ready; {report['shortfall']} short of two", "notice")

    def expiry_ok(self):
        expiry = date.fromisoformat(self.config["key_expires"])
        days = (expiry - jst_date(self.now())).days
        if days <= 30:
            alert(f"Buffer API key expiry {expiry} ({days} JST days remaining)")
        return days > 0

    def record(self, record, status, reason=None, delay=0):
        record.update(status=status, reason=reason, updated=self.now(), next_check=self.now() + delay)
        self.ledger.save()
        if reason:
            alert(f"{record['row']['path']} {status} {reason}")

    def error(self, error):
        if error.retry:
            self.data["api_pause_until"] = max(self.data.get("api_pause_until", 0), self.now() + error.retry)
        self.data["last_buffer_error"] = {"reason": str(error), "at": self.now()}
        self.ledger.save()
        alert(str(error))

    def admissions(self, limit):
        selected = []
        rows = index_rows(self.root)
        ledger_rows = self.data["articles"]
        queued = self.queue / "queue"
        folders = sorted(queued.iterdir()) if queued.is_dir() and not queued.is_symlink() else []
        paths = {row["path"] for row in rows}
        titles = {row["title"].strip() for row in rows}
        stories = {record["story"] for record in ledger_rows.values()}
        titles.update(record["row"]["title"].strip() for record in ledger_rows.values())
        for folder in folders:
            if len(selected) >= limit:
                break
            path = f"news/{folder.name}.html"
            if path in ledger_rows:
                continue
            try:
                row, content, story = read_submission(folder, self.config, jst_date(self.now()))
                if row["path"] in paths or story in stories or row["title"].strip() in titles:
                    raise ArticleError("duplicate_article_or_story")
                if (self.root / row["path"]).exists() or git(
                    self.root, "log", "-1", "--format=%H", "--", row["path"]
                ):
                    raise ArticleError("previously_published_path")
                expires = stock_expiry(json.loads((folder / "article.json").read_text(encoding="utf-8")))
                if expires is not None and self.now() >= expires:
                    raise ArticleError("stock_expired")
                text = post_text(row["title"], self.config["base_url"] + row["path"])
            except (ArticleError, TypeError, ValueError, OSError) as error:
                reason = str(error) if isinstance(error, ArticleError) else "invalid_submission"
                if self.data["queue_errors"].get(folder.name) != reason:
                    self.data["queue_errors"][folder.name] = reason
                    alert(f"Queue submission HOLD ({reason})")
                continue
            ledger_rows[path] = {
                "row": row, "story": story, "sha256": digest(content), "text": text,
                "status": "staged", "updated": self.now(), "next_check": 0,
            }
            if expires is not None:
                ledger_rows[path]["stock_expires_at"] = expires
            self.data["queue_errors"].pop(folder.name, None)
            stories.add(story)
            titles.add(row["title"].strip())
            selected.append(path)
        self.ledger.save()
        return selected

    def publish(self, paths):
        index = index_rows(self.root)
        entries = []
        building = []
        for path in paths:
            record = self.data["articles"][path]
            if record["status"] != "staged":
                continue
            local = self.root / path
            indexed = [row for row in index if row["path"] == path]
            if indexed or local.exists():
                # Accept only the exact commit AWPE prepared before pushing main.
                if (indexed == [record["row"]] and local.is_file()
                        and digest(local.read_bytes()) == record["sha256"]
                        and git(self.root, "log", "-1", "--format=%s", "--", path) == "AWPE: publish queued articles"):
                    self.record(record, "published")
                else:
                    self.record(record, "held", "publication_conflict")
                continue
            try:
                folder = self.queue / "queue" / Path(path).stem
                row, content, story = read_submission(folder, self.config, jst_date(self.now()))
                if (row, digest(content), story) != (record["row"], record["sha256"], record["story"]):
                    raise ArticleError("staged_submission_changed")
            except (ArticleError, OSError, ValueError, TypeError):
                self.record(record, "staged", "staged_submission_unavailable", 3600)
                continue
            entries.append((row, content))
            building.append(record)
        stage_publication(self.root, entries)
        for record in building:
            self.record(record, "published")

    def verified(self, record, *, record_failure=True):
        try:
            if verify_public(self.root, self.config, record):
                if self.config.get("scheduled_delivery_enabled") is True and record["status"] == "published":
                    record["public_verified_at"] = self.now()
                return True
            reason = "public_bytes_differ"
        except ArticleError as error:
            self.record(record, "held", str(error))
            return False
        except HTTPError as error:
            reason = f"public_http_{error.code}"
        except (URLError, OSError, HTTPException):
            reason = "public_transport"
        record.pop("public_verified_at", None)
        if record_failure:
            self.record(record, record["status"], reason, 900)
        return False

    def accept(self, record, post):
        record["buffer_id"] = post["id"]
        status = post["status"]
        if status == "sent":
            self.record(record, "sent")
        elif status in {"scheduled", "sending"} or (
            status == "error" and record.get("created_by_awpe") is True and not record.get("retried_buffer_id")
        ):
            self.record(record, "accepted", delay=1800)
        else:
            safe_status = status if status in {"draft", "error", "needs_approval"} else "unrecognized"
            self.record(record, "held", "buffer_post_" + safe_status)

    def lookup(self, paths):
        tracking = [self.data["articles"][path] for path in paths]
        since = min((record.get("first_attempt", record.get("sent_attempt", self.now() - 2 * DAY)) for record in tracking), default=self.now())
        cursor = None
        nodes = []
        for _ in range(3):
            page = self.buffer.history(since - 600, cursor)
            nodes.extend(edge["node"] for edge in page["edges"])
            if not page["pageInfo"]["hasNextPage"]:
                return nodes, True
            cursor = page["pageInfo"]["endCursor"]
            if not cursor:
                break
        return nodes, False

    def reconcile(self, record, nodes):
        url = self.config["base_url"] + record["row"]["path"]
        matches = [
            post for post in nodes
            if (record.get("buffer_id") and post["id"] == record["buffer_id"])
            or (post.get("channelId") == self.config["channel"] and url in post.get("text", "").split())
        ]
        if len(matches) == 1:
            post = matches[0]
            if (post["status"] == "error" and record.get("created_by_awpe") is True
                    and record.get("buffer_id") == post["id"] and not record.get("retried_buffer_id")):
                if self.verified(record):
                    self.dispatch(record, retry_id=post["id"])
                return True
            self.accept(record, post)
            return True
        if len(matches) > 1:
            self.record(record, "held", "buffer_history_multiple_matches")
            return True
        if record["status"] in TRACKED:
            if self.now() - record["sent_attempt"] >= 2 * DAY:
                self.record(record, "held", "buffer_history_unresolved")
            else:
                self.record(record, "unknown", "buffer_history_no_match", 3600)
            return True
        return False

    def dispatch(self, record, retry_id=None):
        now = self.now()
        expires = record.get("stock_expires_at")
        if expires is not None and now >= expires:
            self.record(record, "held", "stock_expired")
            return
        if not self.delivery_slot_available(now):
            return
        policies = self.data.get("policies", {})
        long_window = [policy for policy in policies.values() if policy["30_day"]]
        if not long_window or min(item["remaining"] for item in long_window) <= self.config["shared_quota_reserve"]:
            alert("Buffer dispatch HOLD (shared quota unavailable or reserved)")
            return
        if (now < self.data.get("api_pause_until", 0) or self.daily_remaining() <= 0
                or jst_date(now) != jst_date(now + 90)):
            return
        self.data["attempts"] = [when for when in self.data["attempts"] if when > now - 2 * DAY]
        self.data["attempts"].append(now)
        record.setdefault("first_attempt", record.get("sent_attempt", now))
        record["sent_attempt"] = now
        if retry_id:
            record["retried_buffer_id"] = retry_id
        self.record(record, "in_flight")
        try:
            if retry_id:
                post = self.buffer.retry_post(retry_id)
            else:
                post = self.buffer.send(record["text"])
                record["created_by_awpe"] = True
        except BufferError as error:
            self.error(error)
            if error.rejected:
                # The provider explicitly rejected the mutation or it never started.
                if not retry_id and error.retry and not record.get("create_retry_used"):
                    record["create_retry_used"] = True
                    self.record(record, "published", str(error), error.retry)
                elif not retry_id and str(error) in {"buffer_cooldown", "buffer_local_30d_limit"}:
                    self.record(record, "published", str(error), 1800)
                else:
                    self.record(record, "held", str(error))
            else:
                self.record(record, "unknown", str(error), 1800)
            return
        self.accept(record, post)

    def run(self):
        if not self.expiry_ok():
            return
        try:
            self.process_queue()
        finally:
            if self.config.get("scheduled_delivery_enabled") is True:
                self.save_stock_report()

    def process_queue(self):
        now = self.now()
        records = self.data["articles"]
        for record in records.values():
            expires = record.get("stock_expires_at")
            if record["status"] in {"staged", "published"} and expires is not None and now >= expires:
                self.record(record, "held", "stock_expired")
        due = [path for path, record in records.items()
               if record["status"] not in TERMINAL and record["next_check"] <= now]
        # Recover interrupted sends and pending delivery in the same bounded batch.
        due.sort(key=lambda path: (records[path]["status"] not in TRACKED, records[path]["updated"], path))
        paths = due[:RUN_LIMIT]
        room = max(0, min(RUN_LIMIT - len(paths), self.daily_remaining()))
        if self.config.get("scheduled_delivery_enabled") is True:
            # Waiting-for-Pages records must not consume the whole preparation batch.
            tracked = [path for path in due if records[path]["status"] in TRACKED][:RUN_LIMIT]
            published = [path for path in due if records[path]["status"] == "published"][:STOCK_TARGET]
            staged = [path for path in due if records[path]["status"] == "staged"][:RUN_LIMIT]
            gap = self.stock_report(now)["target_gap"]
            staged.extend(self.admissions(max(0, min(RUN_LIMIT - len(staged), gap))))
            paths = tracked + published + staged
        else:
            paths.extend(self.admissions(room))
        self.publish(paths)
        ready = []
        waiting_on_pages = []
        for path in paths:
            record = records[path]
            if record["status"] in TRACKED:
                ready.append(path)
            if record["status"] == "published":
                if self.verified(record):
                    ready.append(path)
                elif record["status"] == "published":
                    waiting_on_pages.append(path)
        if waiting_on_pages:
            try:
                request_pages_build()
            except ArticleError as error:
                self.data["last_pages_error"] = {"reason": str(error), "at": self.now()}
                self.ledger.save()
                alert(str(error), "error")
            else:
                # Pages builds asynchronously. Recheck the exact public bytes
                # before falling back to a later scheduled run.
                for attempt, delay in enumerate(PAGES_RETRY_DELAYS, 1):
                    self.wait(delay)
                    pending = []
                    for path in waiting_on_pages:
                        record = records[path]
                        if self.verified(record, record_failure=attempt == len(PAGES_RETRY_DELAYS)):
                            ready.append(path)
                        elif record["status"] == "published":
                            pending.append(path)
                    waiting_on_pages = pending
                    if not waiting_on_pages:
                        break
        now = self.now()
        if not ready or now < self.data.get("api_pause_until", 0):
            return
        if not self.delivery_slot_available(now) and all(records[path]["status"] not in TRACKED for path in ready):
            return
        if all(records[path]["status"] == "published" for path in ready) and self.daily_remaining() <= 0:
            return
        try:
            nodes, complete = self.lookup(ready)
        except BufferError as error:
            self.error(error)
            return
        for path in ready:
            record = records[path]
            if complete and not self.reconcile(record, nodes):
                self.dispatch(record)
            elif not complete:
                status = "held" if record["status"] in TRACKED and now - record["sent_attempt"] >= 2 * DAY else record["status"]
                self.record(record, status, "buffer_history_incomplete", 3600)


def production_enabled(config, env):
    return (
        env.get("AWPE_MODE") == "run"
        and env.get("AWPE_ENABLED") != "false"
        and config.get("production_enabled") is True
        and config.get("legacy_publish_disabled") is True
    )


def main():
    root = Path.cwd()
    config = json.loads((root / "awpe/config.json").read_text(encoding="utf-8"))
    git(root, "config", "user.name", "github-actions[bot]")
    git(root, "config", "user.email", "41898282+github-actions[bot]@users.noreply.github.com")
    with TemporaryDirectory(prefix="awpe-") as temporary:
        state = Path(temporary) / "ledger"
        queue = Path(temporary) / "queue"
        try:
            if os.environ.get("AWPE_MODE") == "check-pages":
                request_pages_build()
                alert("Pages build request accepted; check the deployment result", "notice")
                return
            if os.environ.get("AWPE_MODE") == "initialize":
                initialize(root, state, config)
                return
            if not production_enabled(config, os.environ):
                alert("AWPE HOLD (production disabled)")
                return
            if os.environ.get("AWPE_SCHEDULE") == DELIVERY_CRON and config.get("scheduled_delivery_enabled") is not True:
                return
            checkout_ref(root, state, config["ledger_ref"])
            if remote_ref(root, config["queue_ref"]):
                checkout_ref(root, queue, config["queue_ref"])
            engine = Engine(root, queue, Ledger(state, config["ledger_ref"]), config, os.environ.get("BUFFER_API_KEY"))
            engine.run()
        finally:
            git(root, "worktree", "prune", "--expire=now")


if __name__ == "__main__":
    try:
        main()
    except (RuntimeError, KeyError, ValueError, TypeError, OSError) as exc:
        reason = str(exc) if isinstance(exc, (RuntimeError, ArticleError)) else type(exc).__name__
        if not re.fullmatch(r"[A-Za-z0-9_]+", reason):
            reason = type(exc).__name__
        alert(f"AWPE NO-GO ({reason})", "error")
        raise SystemExit(1) from None
