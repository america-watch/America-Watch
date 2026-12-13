"""Expand a single editorial transfer file into an isolated AWPE draft pair."""
import json
from pathlib import Path
import sys

from awne.render import render
from awpe.articles import SLUG
from awpe.engine import write_json

MAX_BYTES = 200_000


def unpack(inbox, drafts, *, processed=(), packets=None, config=None, now=None):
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
            if isinstance(item, dict) and "packet_id" in item:
                if packets is None:
                    raise ValueError("packet_intake_disabled")
                article, html = render(item, packets, config, now, path.stem)
            elif (isinstance(item, dict) and set(item) == {"article", "html"}
                  and isinstance(item["article"], dict) and isinstance(item["html"], str)):
                article, html = item["article"], item["html"]
            else:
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
        write_json(folder / "article.json", article)
        (folder / "article.html").write_text(html, encoding="utf-8")
    return held


if __name__ == "__main__":
    print(json.dumps(unpack(*map(Path, sys.argv[1:])), ensure_ascii=False))
