"""Conservative V2 event matching. A match is a hold, never a deletion."""
from datetime import date
from difflib import SequenceMatcher
from functools import lru_cache
import re

from awne.packet import normalized_title

PHASES = {
    "additional": r"追加起訴|追起訴|superseding indictment|additional charges",
    "outlook": r"見通し|予想|観測|検討|示唆|可能性|expected|preview|could",
    "minutes": r"議事|minutes",
    "charge": r"\b(?:indicted|charged|indictment)\b|起訴",
    "dismiss": r"\bdismiss(?:ed|es)\b|棄却|取り下げ|不起訴",
    "conviction": r"\bconvicted\b|有罪",
    "sentence": r"\bsentenced\b|量刑|禁錮|懲役",
    "appeal": r"\bappeal[s]?\b|控訴|上訴",
    "proposal": r"\bpropos(?:al|ed|es)\b|提案|計画",
    "approval": r"\bapprove[sd]\b|承認|可決",
    "block": r"\bblock(?:s|ed)?\b|差し止め",
    "reversal": r"\b(?:reverse[sd]|overturns?|lifted)\b|撤回|解除|破棄",
    "negative": r"\b(?:no|not|denies|rejects|fails)\b|否定|拒否|見送り|せず",
}


@lru_cache(maxsize=2048)
def features(title):
    value = normalized_title(title)
    phases = frozenset(k for k, pattern in PHASES.items() if re.search(pattern, value))
    numbers = tuple(sorted(re.findall(r"\d+(?:\.\d+)?", value)))
    words = re.findall(r"\w+", value)
    compact = "".join(words)
    japanese = bool(re.search("[ぁ-んァ-ヶ一-龯]", compact))
    return phases, numbers, tuple(sorted(words)), compact, japanese


def similar(a, b):
    pa, na, wa, ca, ja = features(a)
    pb, nb, wb, cb, jb = features(b)
    if not ca or pa != pb or na != nb:
        return False
    if ca == cb:
        return True
    if ja and jb:
        if min(len(ca), len(cb)) < 14:
            return False
        left = {ca[i:i+3] for i in range(len(ca)-2)}
        right = {cb[i:i+3] for i in range(len(cb)-2)}
        return (2 * len(left & right) / (len(left) + len(right)) >= .72
                and SequenceMatcher(None, ca, cb, autojunk=False).ratio() >= .85)
    return (min(len(wa), len(wb)) >= 6
            and SequenceMatcher(None, wa, wb, autojunk=False).ratio() >= .85)


def rate_event(title):
    value = normalized_title(title)
    if not re.search(r"\b(?:fed|federal reserve|fomc)\b|frb|米連邦準備", value):
        return None
    if re.search(r"見通し|予想|観測|検討|示唆|議事|据え置|反対|可能性|見送り|\?|\b(?:may|could|expected|minutes|likely|preview|not)\b", value):
        return None
    down = bool(re.search(r"利下げ|引き下げ|\b(?:cuts?|lowered|lowers)\b", value))
    up = bool(re.search(r"利上げ|引き上げ|\b(?:hikes?|raised|raises)\b", value))
    if not re.search(r"rate|利下げ|利上げ|金利", value):
        return None
    if down == up:
        return None
    amounts = re.findall(r"(?<![\d.])(\d+(?:\.\d+)?)\s*(bp[s]?|basis points?|ベーシスポイント|ポイント|percentage points?)", value)
    if len(amounts) != 1:
        return None
    n, unit = amounts[0]
    return down, float(n) * (1 if unit.startswith(("b", "ベ")) else 100)


def related(title, day, rows):
    """Exact Japanese matches persist. Approximate matches require a recent event."""
    event = rate_event(title)
    for prior in rows:
        previous = prior["title"]
        if normalized_title(title) == normalized_title(previous):
            return True
        when = prior.get("date")
        try:
            gap = abs((date.fromisoformat(day) - date.fromisoformat(when)).days)
        except (ValueError, TypeError):
            continue
        if gap > 3:
            continue
        if similar(title, previous) or (event and event == rate_event(previous)):
            return True
    return False
