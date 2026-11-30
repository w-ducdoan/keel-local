"""Census international trade (free key: .secrets/census_api_key): US imports by product (HS code) from the countries
where a category is made, monthly. Footwear from Vietnam and China tracks what shoe brands (ONON, LULU) are landing
ahead of selling it; apparel likewise. FRED doesn't carry this by product and country."""
from __future__ import annotations

from datetime import date
from typing import Any

import pandas as pd

from ...config import SECRETS_DIR
from . import get

API = "https://api.census.gov/data/timeseries/intltrade/imports/hs"
COUNTRIES = {"5520": "Vietnam", "5700": "China", "5600": "Indonesia"}
PRODUCTS: list[tuple[tuple[str, ...], str, str, list[str]]] = [
    (("footwear", "shoe", "sneaker"), "64", "footwear", ["5520", "5700", "5600"]),
    (("apparel", "clothing", "athleisure", "athletic wear"), "61", "knit apparel", ["5520", "5700"]),
]


def key() -> str | None:
    f = SECRETS_DIR / "census_api_key"
    return f.read_text(encoding="utf-8").strip() if f.exists() else None


def candidates(p: dict[str, Any]) -> list[dict[str, Any]]:
    text = " ".join([p.get("industry", ""), p.get("summary", "")[:1500]]).lower()
    out = []
    for words, hs, label, ctys in PRODUCTS:
        if not any(w in text for w in words):
            continue
        for c in ctys:
            out.append({"id": f"census:imports:{hs}:{c}", "source": "Census trade", "title": f"US {label} imports from {COUNTRIES[c]} (value)",
                        "unit": "$", "freq": "M", "agg": "sum", "growth": "pct", "kind": "industry", "hs": hs, "cty": c,
                        "needs": None if key() else "Census API key",
                        "reason": f"Brands ship {label} into the US months before selling it; imports from {COUNTRIES[c]} lead sell-through."})
    return out


def fetch(spec: dict[str, Any]) -> pd.Series:
    k = key()
    if not k:
        raise RuntimeError("needs a Census API key (.secrets/census_api_key)")
    r = get(API, {"get": "GEN_VAL_MO", "I_COMMODITY": spec["hs"], "CTY_CODE": spec["cty"], "time": f"from {date.today().year - 9}-01", "key": k}, timeout=60)
    rows = r.json() if r.status_code == 200 else []
    if not rows:
        return pd.Series(dtype=float)
    hdr = rows[0]
    iv, it = hdr.index("GEN_VAL_MO"), hdr.index("time")
    s = pd.Series({pd.Period(x[it], "M").end_time.normalize(): float(x[iv]) for x in rows[1:] if x[iv] not in (None, "")}, dtype=float)
    return s.sort_index()
