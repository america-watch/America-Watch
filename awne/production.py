"""AWNE production jobs, opt-in through the reviewed main-branch configuration."""
from datetime import datetime, timezone
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import sys

from awpe.engine import checkout_ref, git, remote_ref
from awne.collector import collect
from awne.editorial import unpack
from awne.submission import stage, push_staged

PRODUCTION_FLAGS = {"collect": "collect_enabled", "intake": "intake_enabled"}
CANDIDATE_REF = "refs/heads/data/awne"
EDITOR_REF = "refs/heads/awne/editorial-inbox"


def enabled(mode, flags, branch):
    return branch == "refs/heads/main" and flags.get(PRODUCTION_FLAGS[mode]) is True


def collect_and_save(root, workspace):
    data = workspace / "data"
    if remote_ref(root, CANDIDATE_REF):
        checkout_ref(root, data, CANDIDATE_REF)
    else:
        tree = git(root, "mktree", stdin="")
        commit = git(root, "commit-tree", tree, stdin="AWNE: initialize candidate store\n")
        git(root, "worktree", "add", "--detach", str(data), commit)
    collect("collect", data / "candidates.json", root)
    git(data, "add", "candidates.json")
    git(data, "commit", "-m", "AWNE: update editorial candidates")
    git(data, "push", "origin", f"HEAD:{CANDIDATE_REF}")


def receive_drafts(root, workspace):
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
    unpacked_holds = unpack(editor / "editorial", drafts, processed=processed)
    admitted, held = stage(root, queue, drafts, records, config, datetime.now(timezone.utc), production=True)
    print(json.dumps({"staged": admitted, "held": unpacked_holds | held}, ensure_ascii=False))
    if admitted:
        push_staged(queue, config["queue_ref"])
        print(json.dumps({"admitted": admitted}, ensure_ascii=False))


def main():
    mode, branch = sys.argv[1:]
    root = Path.cwd()
    flags = json.loads((root / "awne/production.json").read_text(encoding="utf-8"))
    if not enabled(mode, flags, branch):
        print(f"HOLD: AWNE {mode} is disabled")
        return
    git(root, "config", "user.name", "github-actions[bot]")
    git(root, "config", "user.email", "41898282+github-actions[bot]@users.noreply.github.com")
    task = collect_and_save if mode == "collect" else receive_drafts
    with TemporaryDirectory(prefix="awne-production-") as folder:
        task(root, Path(folder))


if __name__ == "__main__":
    main()
