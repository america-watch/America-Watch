"""Opt-in, local-only quality replay. Emits metrics, never drafts or source text."""
import argparse
from hashlib import sha256
import json
from time import monotonic

from awne.collector import FetchError
from awne.facts import guidance
from awne.local_editor import local_editor
from awne.v2 import PROMPT, check_copy, edit_reason
from awne.verified import original, fetch_reason, ORIGIN, JUSTICE

CASES = [
    dict(source="Federal Reserve", title="Federal Reserve issues FOMC statement",
         url=ORIGIN + "/newsevents/pressreleases/monetary20240918a.htm", published_at="2024-09-18"),
    dict(source="Department of Justice", published_at="2026-12-14",
         title="Dual U.S. and Russian Citizen Indicted for Conspiring to Violate Sanctions",
         url=JUSTICE + "/opa/pr/dual-us-and-russian-citizen-indicted-conspiring-violate-sanctions"),
]


def compare(editors, fetch=original):
    for row in CASES:
        try:
            text = fetch(row)
        except (FetchError, OSError, UnicodeError) as exc:
            yield dict(source=row["source"], status=fetch_reason(exc))
            continue
        fingerprint = sha256(text.encode()).hexdigest()[:12]
        for index, editor in enumerate(editors, 1):
            start = monotonic()
            try:
                copy = editor(PROMPT + guidance(text), text)
                check_copy(copy, text)
                status = "checks_passed_needs_review"
            except (ValueError, OSError) as exc:
                status = edit_reason(exc)
            yield dict(source=row["source"], model=index, fingerprint=fingerprint,
                       seconds=round(monotonic() - start, 1), status=status)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("models", nargs="+")
    args = parser.parse_args()
    for metric in compare([local_editor(path) for path in args.models]):
        print(json.dumps(metric), flush=True)
