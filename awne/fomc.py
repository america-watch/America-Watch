"""Experimental Japanese brief for an explicit FOMC rate vote. No free-form inference."""
import re
from fractions import Fraction
from awne.facts import DECISION, decision

VOTE = "Voting for the monetary policy action"
SUBJECT = "the federal funds rate"
ASSETS = re.compile(
    r"the Committee will continue reducing its holdings of Treasury securities(?: and|,) agency debt,? and agency mortgage[-‐‑]backed securities\.",
    re.I)


def decimal(value):
    # FOMC amounts in this trial must be exact quarter-point increments.
    if value < 0 or value > 25 or (value * 4).denominator != 1:
        raise ValueError("unsupported_rate")
    return f"{float(value):g}"


def brief(_prompt, text):
    """Accept only the supported release language. Never infer a previous rate or motives."""
    prose = " ".join(text.split())
    if prose.count(VOTE) != 1:
        raise ValueError("unsupported_vote")
    main, vote = prose.split(VOTE)
    result = decision(main)
    match = DECISION.search(main)
    if (not result or not match or not result[2] or SUBJECT not in match.group()
            or not match.group().lower().startswith("the committee decided to ")
            or main[match.end():match.end()+1] != "."):
        raise ValueError("unsupported_decision")
    action, move, (lo, hi) = result
    if hi - lo != Fraction(1, 4) or move <= 0 or move > 1:
        raise ValueError("unsupported_rate")
    amount = decimal(move)
    target = f"{decimal(lo)}〜{decimal(hi)}％"
    verb = "引き下げる" if action == "利下げ" else "引き上げる"
    body = []
    if re.search(r"In light of the progress on inflation and the balance of risks, the Committee decided to", main):
        body.append("委員会は、インフレ抑制の進展と、リスクのバランスを踏まえて判断したと説明した。")
    if ASSETS.search(main):
        body.append("米国債や政府機関債、政府機関系の住宅ローン担保証券の保有残高は引き続き減らす方針だ。")
    if ("Voting against" in vote and vote.count("Voting against") == 1
            and "preferred to maintain the target range for the federal funds rate" in vote
            and not DECISION.search(vote)):
        body.append("採決では、政策金利の据え置きを求める反対票もあった。")
    elif "Voting against" in vote:
        alternative = DECISION.search(vote)
        if (not alternative or vote.count("Voting against") != 1
                or not vote[:alternative.start()].endswith("preferred to ") or len(DECISION.findall(vote)) != 1
                or SUBJECT not in alternative.group() or alternative.group(1) != match.group(1)):
            raise ValueError("unsupported_dissent")
        other = decision(alternative.group())[1]
        if other == move or other <= 0 or other > 1:
            raise ValueError("unsupported_dissent")
        body.append(f"採決では反対票もあった。反対した委員は、{action}幅を{decimal(other)}ポイントとする案を支持した。")
    if not body:
        raise ValueError("insufficient_context")
    return dict(title=f"FRBが{amount}ポイントの{action}、政策金利は{target}に",
                summary=("米連邦準備制度理事会（FRB）は連邦公開市場委員会（FOMC）で、"
                         f"フェデラルファンド（FF）金利の誘導目標を{target}に{verb}ことを決めた。"),
                body=body)
