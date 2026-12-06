"""Expand a single editorial transfer file into an isolated AWPE draft pair."""
import json
from pathlib import Path
import sys

from awpe.articles import SLUG
from awpe.engine import write_json

MAX_BYTES = 200_000


def unpack(inbox, drafts, *, processed=()):
    if inbox.is_symlink() or drafts.is_symlink():
        raise ValueError("invalid_inbox")
    drafts.mkdir(exist_ok=True)
    held = {}
    for path in sorted(inbox.glob("*.json")):
        if path.stem in processed:
            continue
        if path.is_symlink() or not path.is_file() or not SLUG.fullmatch(path.stem):
            held[path.name] = "invalid_transfer_path"
            continue
        try:
            with path.open("rb") as file:
                content = file.read(MAX_BYTES + 1)
            if len(content) > MAX_BYTES:
                raise ValueError("transfer_too_large")
            item = json.loads(content)
            if (not isinstance(item, dict) or set(item) != {"article", "html"}
                    or not isinstance(item["article"], dict) or not isinstance(item["html"], str)):
                raise ValueError("invalid_transfer_format")
        except (json.JSONDecodeError, UnicodeDecodeError):
            held[path.name] = "invalid_transfer_json"
            continue
        except (ValueError, OSError) as error:
            held[path.name] = str(error) if type(error) is ValueError else type(error).__name__
            continue
        folder = drafts / path.stem
        if folder.exists() or folder.is_symlink():
            held[path.name] = "duplicate_draft_path"
            continue
        folder.mkdir()
        write_json(folder / "article.json", item["article"])
        (folder / "article.html").write_text(item["html"], encoding="utf-8")
    return held


if __name__ == "__main__":
    print(json.dumps(unpack(*map(Path, sys.argv[1:])), ensure_ascii=False))
