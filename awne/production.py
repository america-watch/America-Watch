"""AWNE production jobs, opt-in through the reviewed main-branch configuration."""
from datetime import datetime, timedelta, timezone
import json
import os
import re
from pathlib import Path
from tempfile import TemporaryDirectory
import sys

from awpe.articles import JST
from awpe.engine import GitFailure, checkout_ref, git, remote_ref, write_json
from awne.collector import collect
from awne.editorial import unpack
from awne.packet import build, finalize, load
from awne.submission import stage, push_staged

PRODUCTION_FLAGS = {"collect": "collect_enabled", "intake": "intake_enabled"}
CANDIDATE_REF = "refs/heads/data/awne"
REQUEST_REF = "refs/heads/awne/packet-requests"
REQUEST_PATH = "packet-requests/request.json"
EDITOR_REF = "refs/heads/awne/editorial-inbox"


def enabled(mode, flags, branch):
    if mode == "packet-request":
        return (enabled("collect", flags, branch)
                and flags.get("packet_request_enabled", True) is True)
    return branch == "refs/heads/main" and flags.get(PRODUCTION_FLAGS[mode]) is True


def candidate_content(snapshot):
    content = {key: value for key, value in snapshot.items() if key != "checked_at"}
    content["candidates"] = [
        {key: value for key, value in candidate.items() if key != "fetched_at"}
        for candidate in snapshot["candidates"]
    ]
    return content


def unchanged_recent_snapshot(previous, current):
    if not previous or not previous.get("checked_at") or not current.get("checked_at"):
        return False
    age = datetime.fromisoformat(current["checked_at"]) - datetime.fromisoformat(previous["checked_at"])
    return timedelta(0) <= age < timedelta(hours=3) and candidate_content(previous) == candidate_content(current)


def collect_and_save(root, workspace, *, editor_packet=False, request_id=None):
    data = workspace / "data"
    if remote_ref(root, CANDIDATE_REF):
        checkout_ref(root, data, CANDIDATE_REF)
    else:
        tree = git(root, "mktree", stdin="")
        commit = git(root, "commit-tree", tree, stdin="AWNE: initialize candidate store\n")
        git(root, "worktree", "add", "--detach", str(data), commit)
    message = "AWNE: update editorial candidates"
    if request_id:
        message = f"AWNE: prepare editorial packet {request_id}"
        matches = git(data, "log", "--format=%H %s", "--fixed-strings", f"--grep={message}",
                      "--", "editorial_packet.json")
        for line in matches.splitlines():
            commit, subject = line.split(" ", 1)
            if subject == message:
                print(json.dumps({"request_id": request_id, "status": "already_processed",
                                  "packet_commit": commit}))
                return
    path = data / "candidates.json"
    previous = path.read_bytes() if path.is_file() else None
    collect("collect", path, root)
    if previous and unchanged_recent_snapshot(json.loads(previous), json.loads(path.read_bytes())):
        path.write_bytes(previous)
    if editor_packet:
        packet_path = data / "editorial_packet.json"
        packet = build_editor_packet(root, workspace, path)
        if request_id:
            packet["request_id"] = request_id
        write_json(packet_path, packet)
        print(json.dumps({"packet": packet["packet_id"], "eligible": len(packet["candidates"]),
                          "hold_reason": packet["hold_reason"]}, ensure_ascii=False))
        git(data, "add", "editorial_packet.json")
    git(data, "add", "candidates.json")
    if not git(data, "status", "--porcelain"):
        print("AWNE: candidate snapshot unchanged; no Git update")
        return
    git(data, "commit", "-m", message)
    git(data, "push", "origin", f"HEAD:{CANDIDATE_REF}")
    if request_id:
        print(json.dumps({"request_id": request_id, "packet_commit": git(data, "rev-parse", "HEAD")}))


def build_editor_packet(root, workspace, snapshot):
    now = datetime.now(timezone.utc)
    config = load(root / "awpe/config.json")
    branches = {"editor": EDITOR_REF, "queue": config["queue_ref"], "ledger": config["ledger_ref"]}
    try:
        for name, ref in branches.items():
            checkout_ref(root, workspace / name, ref)
        return build(root, load(snapshot), workspace / "editor/editorial", workspace / "queue",
                     load(workspace / "ledger/ledger.json"), now)
    except (OSError, ValueError, RuntimeError, KeyError, TypeError) as error:
        print(json.dumps({"stage": "editorial_packet", "error_type": type(error).__name__}))
        return finalize({
            "generated_at": now.isoformat(), "date": now.astimezone(JST).date().isoformat(),
            "expires_at": now.isoformat(), "can_edit": False, "hold_reason": "INPUT_UNAVAILABLE",
            "max_submissions": 0, "candidates": [],
        })


def recent_packets(root, folder):
    checkout_ref(root, folder, CANDIDATE_REF)
    path = "editorial_packet.json"
    packets = {}
    for revision in git(folder, "log", "-8", "--format=%H", "--", path).splitlines():
        packet = json.loads(git(folder, "show", f"{revision}:{path}"))
        packets[packet["packet_id"]] = packet
    return packets


def receive_drafts(root, workspace, *, editor_packet=False):
    if not remote_ref(root, EDITOR_REF):
        print("HOLD: production editor inbox is missing")
        return
    config = json.loads((root / "awpe/config.json").read_text(encoding="utf-8"))
    queue = workspace / "queue"
    editor = workspace / "editor"
    ledger = workspace / "ledger"
    drafts = workspace / "drafts"
    checkout_ref(root, editor, EDITOR_REF)
    checkout_ref(root, queue, config["queue_ref"])
    checkout_ref(root, ledger, config["ledger_ref"])
    records = json.loads((ledger / "ledger.json").read_text(encoding="utf-8"))
    processed = {Path(path).stem for path in records["articles"]}
    # The queue entries use the article's directory as the transfer slug.
    processed.update(path.parent.name for path in (queue / "queue").glob("*/article.json")
                     if path.is_file() and not path.is_symlink())
    now = datetime.now(timezone.utc)
    packets = None
    if editor_packet:
        try:
            packets = recent_packets(root, workspace / "packets")
        except (GitFailure, ValueError, KeyError, TypeError) as error:
            reason = str(error) if isinstance(error, GitFailure) else type(error).__name__
            print(json.dumps({"stage": "editorial_packet_lookup", "reason": reason}))
            packets = {}
    unpacked_holds = unpack(editor / "editorial", drafts, processed=processed,
                            packets=packets, config=config, now=now)
    admitted, held = stage(root, queue, drafts, records, config, now, production=True)
    print(json.dumps({"staged": admitted, "held": unpacked_holds | held}, ensure_ascii=False))
    if admitted:
        push_staged(queue, config["queue_ref"])
        print(json.dumps({"admitted": admitted}, ensure_ascii=False))


def read_packet_request(root, sha):
    if not re.fullmatch(r"[a-f0-9]{40}", sha):
        raise ValueError("invalid_request_commit")
    git(root, "fetch", "--no-tags", "origin", REQUEST_REF)
    if git(root, "rev-parse", "FETCH_HEAD") != sha:
        raise ValueError("request_commit_superseded")
    changed = git(root, "diff-tree", "--no-commit-id", "--name-only", "-r", sha).splitlines()
    if changed != [REQUEST_PATH]:
        raise ValueError("invalid_request_change")
    request = json.loads(git(root, "show", f"{sha}:{REQUEST_PATH}"))
    key = request.get("request_id", "")
    if (set(request) != {"purpose", "request_id"} or request["purpose"] != "editorial-packet"
            or not isinstance(key, str) or not re.fullmatch(r"[a-z0-9-]{12,64}", key)):
        raise ValueError("invalid_packet_request")
    return key


def main():
    mode, branch, *args = sys.argv[1:]
    root = Path.cwd()
    flags = json.loads((root / "awne/production.json").read_text(encoding="utf-8"))
    if not enabled(mode, flags, branch):
        print(f"HOLD: AWNE {mode} is disabled")
        return
    git(root, "config", "user.name", "github-actions[bot]")
    git(root, "config", "user.email", "41898282+github-actions[bot]@users.noreply.github.com")
    with TemporaryDirectory(prefix="awne-production-") as folder:
        if mode == "packet-request":
            request_id = read_packet_request(root, *args)
            collect_and_save(root, Path(folder), editor_packet=True, request_id=request_id)
        elif mode == "collect":
            collect_and_save(root, Path(folder), editor_packet=flags.get("editor_packet_enabled") is True)
        else:
            receive_drafts(
                root, Path(folder),
                editor_packet=os.environ.get("AWNE_PACKET_INTAKE_ENABLED") == "true",
            )


if __name__ == "__main__":
    main()
