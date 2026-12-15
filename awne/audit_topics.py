"""Read-only audit against local snapshots. Print aggregate counts only."""
import argparse
from datetime import datetime
from itertools import combinations
import json
from pathlib import Path

from awne.packet import build, load
from awne.topics import related
from awne.v2 import reviewed_inputs
from awpe.engine import index_rows


def audit(site, snapshot, inbox, queue, ledger):
    history = []
    inputs = reviewed_inputs((site, snapshot, inbox, queue, ledger))
    packet = build(*inputs, datetime.fromisoformat(snapshot["checked_at"]), history=history)
    if not history:
        raise ValueError(packet["hold_reason"] or "empty_history")
    published = index_rows(site)
    totals = dict(history_rows=len(history), distinct_paths=len({r["path"] for r in history}),
                  published=len(published), published_pairs=0, flagged_pairs=0,
                  repeated_path_pairs=0, repeated_path_matches=0,
                  candidates=len(packet["candidates"]), candidate_holds=0)
    for a, b in combinations(published, 2):
        totals["published_pairs"] += 1
        totals["flagged_pairs"] += related(a["title"], a["date"], [b])
    for a, b in combinations(history, 2):
        if a["path"] == b["path"]:
            totals["repeated_path_pairs"] += 1
            totals["repeated_path_matches"] += related(a["title"], a["date"], [b])
    for row in packet["candidates"]:
        totals["candidate_holds"] += related(row["title"], packet["date"], history)
    return totals


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for arg in ("site", "candidates_json", "editorial", "queue_checkout", "ledger_json"):
        parser.add_argument(arg, type=Path)
    args = parser.parse_args()
    print(json.dumps(audit(args.site, load(args.candidates_json), args.editorial,
                           args.queue_checkout, load(args.ledger_json))))
