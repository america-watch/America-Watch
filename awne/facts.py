"""Conservative checks for two supported release formats. No article storage."""
from fractions import Fraction
import re
from unicodedata import normalize

DECISION = re.compile(
    r"\b(?:the committee decided to )?(lower|raise) the target range for the "
    r"[^.\n]{1,60}? rate by (\d+/\d+|[¼½¾]|\d+(?:\.\d+)?) percentage points?"
    r"(?: to (\d+(?:[- ]\d+/\d+)?) to (\d+(?:[- ]\d+/\d+)?) percent)?", re.I)
CHARGE = re.compile(r"\bindictment\b|\bcharged with\b", re.I)
NOTICE = re.compile(r"presumed innocent", re.I)
AMOUNT = re.compile(r"(?<![.\d])(\d+(?:\.\d+)?)\s*(ポイント|%ポイント|パーセントポイント|bp|ベーシスポイント)", re.I)


def number(raw):
    values = normalize("NFKC", raw).replace("⁄", "/").replace("-", " ").split()
    return sum(Fraction(s) for s in values)


def decision(text):
    # A dissent can repeat the same phrase with a different amount.
    section = re.split(r"Voting for|Voting against", text, flags=re.I)[0]
    found = list(DECISION.finditer(section))
    if len(found) != 1:
        if found or re.search(r"(?:lower|raise) the target range", section, re.I):
            raise ValueError("ambiguous_decision")
        return None
    direction, amount, low, high = found[0].groups()
    try:
        bounds = (number(low), number(high)) if low else None
        return ("利下げ" if direction.lower() == "lower" else "利上げ", number(amount), bounds)
    except (ValueError, ZeroDivisionError):
        raise ValueError("ambiguous_decision") from None


def prison_months(text):
    """Only a single explicit custodial sentence in the opening paragraph."""
    first = text.split("\n", 1)[0]
    matches = re.findall(r"\bwas sentenced(?: today)? to ([1-9]\d{0,2}) (months?|years?) in prison\b", first, re.I)
    if len(matches) != 1 or NOTICE.search(text):
        return None
    count, unit = matches[0]
    return int(count) * (12 if unit.lower().startswith("year") else 1)


def guidance(text):
    term = prison_months(text)
    if term:
        return f"\n判決の発表。見出しまたは要約に禁錮{term}カ月と明記。判決の確定や新たな起訴を推測しない。"
    rate = decision(text)
    if rate:
        action, amount, bounds = rate
        change = f"{float(amount):g}ポイントの{action}"
        target = f"、変更後は{float(bounds[0]):g}〜{float(bounds[1]):g}%" if bounds else ""
        return f"\n見出しと要約で決定を明示する。{change}{target}。反対意見と混同しない。"
    if CHARGE.search(text):
        caveat = "本文で無罪推定を明示する。" if NOTICE.search(text) else ""
        return "\n見出しに「起訴」と明記し、容疑は司法省側の主張として記述する。" + caveat
    return ""


def check_facts(parts, text):
    lead = normalize("NFKC", " ".join(parts[:2]))
    full = normalize("NFKC", " ".join(parts))
    rate = decision(text)
    if rate:
        action, amount, bounds = rate
        down = bool(re.search("利下げ|引き下げ", lead))
        up = bool(re.search("利上げ|引き上げ", lead))
        amounts = [Fraction(n) / (100 if unit.lower() in {"bp", "ベーシスポイント"} else 1)
                   for n, unit in AMOUNT.findall(lead)]
        if (down, up) != (action == "利下げ", action == "利上げ") or set(amounts) != {amount}:
            raise ValueError("missing_rate_cut" if action == "利下げ" else "missing_rate_hike")
        if bounds:
            ranges = re.findall(r"(\d+(?:\.\d+)?)\s*%?\s*(?:〜|~|から|[-–])\s*(\d+(?:\.\d+)?)\s*%", lead)
            if {(Fraction(lo), Fraction(hi)) for lo, hi in ranges} != {bounds}:
                raise ValueError("missing_target_range")
    term = prison_months(text)
    if term:
        stated = re.findall(r"(?:禁錮|拘禁刑|懲役)(\d+)カ月", full)
        if (f"禁錮{term}カ月" not in lead or set(stated) != {str(term)}
                or re.search("確定|起訴|無罪|執行猶予|求刑", lead)):
            raise ValueError("sentence_mismatch")
    elif CHARGE.search(text):
        if "起訴" not in lead or re.search("不起訴|起訴せず|起訴しなかった|起訴を見送", full):
            raise ValueError("missing_charge_status")
        if re.search("有罪判決|有罪が確定|有罪と認定|実刑判決|刑を宣告", full):
            raise ValueError("unsupported_conviction")
        if NOTICE.search(text) and not re.search("無罪推定|無罪と推定|無罪の推定|無罪が推定", full):
            raise ValueError("missing_presumption")
