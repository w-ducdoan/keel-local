"""Wikipedia page views (free, no key): monthly readers of the company's own article. Public attention: it can lead
demand for consumer brands; for business-to-business names it mostly tracks news. The tester decides."""
from __future__ import annotations

from datetime import date
from typing import Any
from urllib.parse import quote, unquote

import pandas as pd

from . import get

API = "https://wikimedia.org/api/rest_v1/metrics/pageviews/per-article/en.wikipedia/all-access/user/{title}/monthly/2016010100/{end}"


def _title(p: dict[str, Any]) -> str | None:
    from ... import store
    from ...fallback import wiki
    k = "wikititle:" + p["ticker"]
    hit = store.kv_get(k)
    if hit is not None:
        return hit or None
    w = wiki(p.get("name") or "")
    url = w.get("wiki_url") or ""
    title = unquote(url.split("/wiki/")[-1]) if "/wiki/" in url else ""
    if w or title:  # a failed lookup isn't cached
        store.kv_set(k, title)
    return title or None


def candidates(p: dict[str, Any]) -> list[dict[str, Any]]:
    if p.get("quote_type") not in (None, "EQUITY"):
        return []
    try:
        title = _title(p)
    except Exception:
        return []
    if not title:
        return []
    return [{"id": f"wiki:{title}", "source": "Wikipedia", "title": f"Wikipedia readers of '{title.replace('_', ' ')}'", "unit": "views",
             "freq": "M", "agg": "sum", "growth": "pct", "kind": "company", "page": title,
             "reason": "Public attention: more readers can lead demand for a consumer brand; for business-to-business names it mostly tracks news."}]


def fetch(spec: dict[str, Any]) -> pd.Series:
    end = pd.Timestamp(date.today()).to_period("M").start_time - pd.Timedelta(days=1)  # last complete month
    r = get(API.format(title=quote(spec["page"].replace(" ", "_"), safe=""), end=end.strftime("%Y%m%d00")), timeout=30)
    items = (r.json().get("items") or []) if r.status_code == 200 else []
    s = pd.Series({pd.Period(x["timestamp"][:6], "M").end_time.normalize(): float(x["views"]) for x in items}, dtype=float)
    return s.sort_index()
