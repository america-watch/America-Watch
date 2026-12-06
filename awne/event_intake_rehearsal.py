"""Push-driven integration check in a runner-local Git remote."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from awne.production import EDITOR_REF, receive_drafts
from awpe.engine import git, write_json
from awpe.test_engine import CONFIG, EngineTest

transfer = Path("editorial/2026-12-07-event-intake-check.json")
raw = transfer.read_bytes()
envelope = json.loads(raw)
helper = EngineTest()
helper.setUp()
try:
    site = helper.root
    queue_ref = CONFIG["queue_ref"]
    git(site, "push", "origin", f"HEAD:{queue_ref}")
    (site / "awpe").mkdir()
    write_json(site / "awpe/config.json", CONFIG)
    editor = site.parent / "editor"
    git(site, "worktree", "add", "--detach", str(editor), "HEAD")
    (editor / "editorial").mkdir()
    (editor / transfer).write_bytes(raw)
    git(editor, "add", transfer.as_posix())
    git(editor, "commit", "-m", "Import exact GitHub event payload file")
    git(editor, "push", "origin", f"HEAD:{EDITOR_REF}")
    slug = transfer.stem
    with TemporaryDirectory() as work:
        receive_drafts(site, Path(work))
    git(site, "fetch", "origin", queue_ref)
    accepted = git(site, "rev-parse", "FETCH_HEAD")
    assert json.loads(git(site, "show", f"{accepted}:queue/{slug}/article.json")) == envelope["article"]
    assert git(site, "show", f"{accepted}:queue/{slug}/article.html") == envelope["html"].strip()
    with TemporaryDirectory() as work:
        receive_drafts(site, Path(work))
    git(site, "fetch", "origin", queue_ref)
    assert git(site, "rev-parse", "FETCH_HEAD") == accepted
    print(f"Verified event file {transfer}: one acceptance; recovery replay made no commit")
finally:
    helper.doCleanups()
