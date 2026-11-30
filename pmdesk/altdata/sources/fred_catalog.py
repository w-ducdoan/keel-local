"""FRED catalog search (key already set up): about 800,000 US series, including the Census retail sales, BLS prices
and jobs, and BEA consumer spending that FRED republishes. Words in a company's industry and business description
become search terms ("footwear", "food services and drinking places", "used car"...); national monthly series
whose titles contain the term become candidates. Rule-based: the term table below grows as coverage does."""
from __future__ import annotations

import re
from datetime import date, timedelta
from typing import Any

import pandas as pd

from . import get

API = "https://api.stlouisfed.org/fred/series/search"
# (words that trigger it in the industry / description) -> FRED search terms
TERMS: list[tuple[tuple[str, ...], list[str]]] = [
    (("footwear", "shoe", "sneaker", "running shoes"), ["shoe stores", "footwear"]),
    (("apparel", "clothing", "athleisure", "athletic wear"), ["clothing stores", "apparel"]),
    (("restaurant",), ["food services and drinking places"]),
    (("vehicle auction", "salvage", "used vehicle", "total loss"), ["used car", "motor vehicle insurance"]),
    (("auto dealer", "car dealer", "automotive retail"), ["new car", "used car"]),
    (("commercial real estate",), ["commercial real estate", "office"]),
    (("residential real estate", "home buyers", "rental listings", "apartment"), ["existing home sales", "rental vacancy"]),
    (("small business", "tax preparation", "accounting software", "bookkeeping"), ["business applications", "self-employed"]),
    (("home improvement", "homebuilder", "residential construction"), ["housing starts", "building materials"]),
    (("airline", "air travel"), ["revenue passenger", "airline fares"]),
    (("hotel", "lodging"), ["lodging away from home"]),
    (("cruise",), ["cruise"]),
    (("semiconductor", "chips"), ["semiconductor"]),
    (("advertising",), ["advertising"]),
    (("defense", "military", "aerospace and defense"), ["national defense"]),
    (("pharmaceutical", "biopharma"), ["pharmaceutical"]),
    (("water utility", "water infrastructure", "water meter", "waterworks"), ["water supply"]),
    (("industry:trucking", "industry:freight", "industry:railroads", "industry:marine shipping"), ["truck tonnage", "freight transportation"]),
    (("grocery", "supermarket"), ["grocery stores"]),
    (("jewelry", "pawn"), ["jewelry"]),
]
STATES = ("Alabama|Alaska|Arizona|Arkansas|California|Colorado|Connecticut|Delaware|Florida|Georgia|Hawaii|Idaho|Illinois|Indiana|Iowa|"
          "Kansas|Kentucky|Louisiana|Maine|Maryland|Massachusetts|Michigan|Minnesota|Mississippi|Missouri|Montana|Nebraska|Nevada|"
          "New Hampshire|New Jersey|New Mexico|New York|North Carolina|North Dakota|Ohio|Oklahoma|Oregon|Pennsylvania|Rhode Island|"
          "South Carolina|South Dakota|Tennessee|Texas|Utah|Vermont|Virginia|Washington|West Virginia|Wisconsin|Wyoming|Puerto Rico")
GEO = re.compile(r"\b(State|County|Metropolitan|MSA|Census Region|Northeast|Midwest|Euro|Japan|China|Canada|United Kingdom|" + STATES + r")\b")
REGIONAL_IDS = ("SMU", "MSRS", "LAU", "SMS", "CUUR0100", "CUUR0200", "CUUR0300", "CUUR0400")


def terms_for(p: dict[str, Any]) -> list[str]:
    """A trigger word matches the industry or the description; 'industry:x' matches the industry only (broad words
    like 'freight' appear in many descriptions without being the business)."""
    ind = (p.get("industry") or "").lower()
    text = " ".join([ind, p.get("summary", "")[:1500]]).lower()
    out: list[str] = []
    for words, terms in TERMS:
        if any((w[9:] in ind) if w.startswith("industry:") else (w in text) for w in words):
            out += terms
    return list(dict.fromkeys(out))


def search(term: str, key: str, n: int = 3) -> list[dict[str, Any]]:
    """National monthly series whose title contains the term; seasonally adjusted kept over unadjusted twins."""
    r = get(API, {"search_text": term, "api_key": key, "file_type": "json", "limit": 40, "order_by": "popularity",
                  "filter_variable": "frequency", "filter_value": "Monthly"}, timeout=30)
    recent = (date.today() - timedelta(days=270)).isoformat()
    words = term.lower().split()
    seen: dict[str, dict[str, Any]] = {}
    for s in (r.json().get("seriess") or []) if r.status_code == 200 else []:
        t = s["title"]
        if not all(w in t.lower() for w in words) or GEO.search(t) or s["id"].startswith(REGIONAL_IDS) or "Discontinued" in t or "Percent Change" in t \
                or s.get("observation_end", "") < recent or s.get("observation_start", "9999") > "2018-12-31":
            continue
        base = t.lower()
        if base in seen and seen[base]["seasonal_adjustment_short"] == "SA":
            continue
        seen[base] = s
    return list(seen.values())[:n]


def candidates(p: dict[str, Any]) -> list[dict[str, Any]]:
    from ...market import fred_key
    k = fred_key()
    if not k or p.get("quote_type") not in (None, "EQUITY"):
        return []
    out = []
    for term in terms_for(p):
        try:
            hits = search(term, k)
        except Exception:
            continue
        for s in hits:
            out.append({"id": f"fred:{s['id']}", "source": "FRED", "title": s["title"], "unit": s.get("units_short", ""), "freq": "M",
                        "agg": "mean", "growth": "pct", "kind": "industry", "fred_id": s["id"],
                        "reason": f"Found by searching '{term}' (from the company's description): it tracks spending or prices in the company's market."})
    # The same data under two names ("Advance Retail Sales: X" and "Retail Sales: X"): keep one
    by: dict[str, dict[str, Any]] = {}
    for c in out:
        base = re.sub(r"^(advance|monthly)\s+", "", c["title"].lower())
        by.setdefault(base, c)
    return list({c["id"]: c for c in by.values()}.values())


def fetch(spec: dict[str, Any]) -> pd.Series:
    from ...terminal import fred_obs
    return fred_obs(spec["fred_id"], date.today() - timedelta(days=12 * 365))
