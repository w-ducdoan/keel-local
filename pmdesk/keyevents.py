"""Key events: which headlines matter. Rule-based tags with a weight each; the highest weight is the story's score.

    5  deal-breaking:  M&A, bankruptcy or default, fraud / restatement / short-seller report, delisting
    4  thesis-moving:  guidance changes, CEO / CFO changes, regulatory or legal action, FDA decisions, activist stakes,
                       central-bank rate decisions, tariffs and sanctions, wars and ceasefires
    3  material:       earnings results, offerings / buybacks / dividend changes, index adds and drops, recalls,
                       rating up- and downgrades, big macro prints (CPI, jobs, GDP)
    2  notable:        price-target changes, new coverage, contracts and partnerships, layoffs
A story scoring 3 or more is a key event. Headlines are matched in lower case; nothing calls an AI model.
"""
from __future__ import annotations

import re
from typing import Any

RULES: list[tuple[str, int, str]] = [
    # (tag, weight, pattern)
    ("M&A", 5, r"\b(acquir(e|es|ed|ing|ition)|merger|merge with|takeover|to buy .{0,40}\bfor \$|buyout|bid for|tender offer|agrees? to sell|"
               r"divest(s|iture)?|spin[- ]?off|go(ing)? private|strategic alternatives)\b"),
    ("Distress", 5, r"\b(bankrupt(cy)?|chapter 11|insolven|default(s|ed)? on|going concern|delist(ed|ing)?|restat(e|es|ed|ement)|"
                    r"accounting (irregularit|probe)|fraud|short[- ]seller|hindenburg|muddy waters|wolfpack)\b"),
    ("Guidance", 4, r"\b(raises?|lifts?|boosts?|cuts?|lowers?|slashes?|trims?|reaffirms?|withdraws?|suspends?) .{0,30}(guidance|outlook|forecast|"
                    r"full[- ]year|annual (target|view))|(guidance|outlook) (raise|cut)|profit warning|warns on\b|"
                    r"\b(higher|lower|raised|reduced|weaker|stronger|soft|disappointing|upbeat|downbeat) .{0,30}(guidance|outlook|forecast)\b"),
    ("Big move", 3, r"\b(shares?|stock)\b.{0,40}\b(plung|soar|surg|tumbl|sink|sank|jump|crater|spik|slump|rall(y|ies)|tank|skyrocket|nosediv)\w*|"
                    r"\b(plung|soar|surg|tumbl|sink|sank|crater|slump|tank)\w*\b.{0,30}\b(after|on|as)\b"),
    ("Management", 4, r"\b(ceo|cfo|chief executive|chief financial|chairman|president)\b.{0,40}\b(resign|steps? down|depart|exit|ousted|fired|"
                      r"retire|replac|succeed|appoint|named|hire)|\b(appoints?|names?|hires?) .{0,30}\b(ceo|cfo|chief executive|chief financial)\b"),
    ("Legal / regulatory", 4, r"\b(lawsuit|sues|sued|class action|subpoena|probe|investigation|indict|charged|settle(s|d|ment)|antitrust|"
                              r"ftc|doj|department of justice|sec (charges|probe|investigat)|fined|penalty|ban(s|ned)?)\b"),
    ("FDA / approval", 4, r"\b(fda|ema)\b.{0,40}\b(approv|clear|reject|warning letter|complete response|breakthrough|label)|"
                          r"\b(approval|cleared) (of|for)\b"),
    ("Activist", 4, r"\b(activist|proxy fight|board seats?|takes? (a )?stake|builds? stake|13d)\b"),
    ("Earnings", 3, r"\b(earnings|quarterly results|q[1-4] (results|earnings|revenue|sales)|first[- ]quarter|second[- ]quarter|"
                    r"third[- ]quarter|fourth[- ]quarter|fiscal (year|q[1-4])|beats? (estimates|expectations)|miss(es)? (estimates|expectations)|"
                    r"tops? (estimates|expectations)|eps\b|revenue (rose|fell|grew|jumped|declined)|same[- ]store sales)\b"),
    ("Capital", 3, r"\b(offering|share sale|raises? \$|notes due|convertible|debt (deal|sale)|buyback|repurchase|dividend (increase|hike|cut|raise)|"
                   r"(raises?|cuts?|suspends?) (its |the )?dividend|stock split|reverse split)\b"),
    ("Index", 3, r"\b(added to|join(s|ing)?|removed from|drop(ped)? from|replace[sd]? .{0,20}in) (the )?(s&p 500|s&p midcap|s&p smallcap|nasdaq[- ]100|"
                 r"dow jones industrial|russell)\b"),
    ("Recall", 3, r"\b(recall(s|ed)?|safety alert|field action)\b"),
    ("Rating", 3, r"\b(upgrade[sd]?|downgrade[sd]?) .{0,40}\b(to|at)\b|\b(upgrade[sd]?|downgrade[sd]?)\b"),
    ("Analyst", 2, r"\b(price target|initiat(es|ed) coverage|coverage initiated|overweight|underweight|outperform|underperform)\b"),
    ("Contract", 2, r"\b(wins?|awarded|lands?|secures?) .{0,30}\b(contract|order|deal)\b|\bpartnership with\b"),
    ("Layoffs", 2, r"\b(layoffs?|job cuts|cuts? \d[\d,]* jobs|restructuring)\b"),
    # market-wide
    ("Central bank", 4, r"\b(fed|federal reserve|fomc|ecb|bank of england|boj|bank of japan|pboc)\b.{0,40}\b(raises?|cuts?|hikes?|holds?|keeps?|leaves?) "
                        r".{0,20}\brates?\b|\brate (decision|cut|hike)\b"),
    ("Trade / sanctions", 4, r"\b(tariffs?|sanctions?|export (ban|controls?)|trade war|trade deal)\b"),
    ("Conflict", 4, r"\b(invasion|invades|missile strike|airstrikes?|ceasefire|declares war|military escalation|attack on)\b"),
    ("Macro data", 3, r"\b(cpi|consumer prices|inflation (rate|data|report)|jobs report|payrolls|unemployment rate|gdp|pce|retail sales|ism)\b"),
]
_COMPILED = [(tag, w, re.compile(p, re.I)) for tag, w, p in RULES]
KEY_MIN = 3


def tag(title: str, summary: str = "") -> dict[str, Any]:
    """{"score": highest weight (0 if nothing matched), "tags": matched tags, strongest first}. The title counts fully;
    the summary only adds tags of weight 4+ (summaries mention earnings and analysts constantly)."""
    found: dict[str, int] = {}
    for t, w, rx in _COMPILED:
        if rx.search(title or ""):
            found[t] = w
        elif w >= 4 and summary and rx.search(summary):
            found[t] = w - 1  # seen only in the summary: a notch weaker
    tags = sorted(found, key=lambda k: -found[k])
    return {"score": max(found.values()) if found else 0, "tags": tags}


def annotate(items: list[dict[str, Any]], title_key: str = "title", summary_key: str = "summary") -> list[dict[str, Any]]:
    for it in items:
        k = tag(it.get(title_key) or "", it.get(summary_key) or "")
        it["key"] = k["score"] >= KEY_MIN
        it["key_score"] = k["score"]
        it["key_tags"] = k["tags"]
    return items
