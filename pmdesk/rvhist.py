"""RV history: any valuation multiple over time for a stock and the median of its peers, from SEC filings.

Each name's multiples at every quarter end come from sec.valuation (the FA window's numbers): price on that date
against trailing-twelve-month earnings, EBITDA, revenue or free cash flow, and book value. Peers sit on different
fiscal calendars, so each peer's value is placed on the calendar quarter its period ends in, and the median is
taken across the peers that have that quarter. Change the peer list and the median line changes with it."""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from typing import Any

import pandas as pd

from . import equity, market, sec

MULTIPLES = {"pe": "P/E", "ev_ebitda": "EV / EBITDA", "ev_rev": "EV / revenue", "ps": "P / sales", "pb": "P / book",
             "p_fcf": "P / FCF", "fcf_yield": "FCF yield"}


def prices_for(t: str, st: dict[str, Any]) -> tuple[pd.Series, float, dict[str, str]]:
    """Daily closes in the statements' currency, the share-count scale for dual-class filers, and notes on both."""
    import yfinance as yf
    notes: dict[str, str] = {}
    tk = yf.Ticker(market.yahoo_symbol(t))
    h = tk.history(period="max", interval="1d", auto_adjust=False)
    closes = h["Close"]
    closes.index = [i.date().isoformat() for i in closes.index]
    cur = st.get("currency") or "USD"
    pcur = (getattr(tk, "history_metadata", {}) or {}).get("currency") or "USD"
    if pcur in ("GBp", "GBX", "ZAc", "ILA"):  # quoted in pence / cents
        closes, pcur = closes / 100, {"GBp": "GBP", "GBX": "GBP", "ZAc": "ZAR", "ILA": "ILS"}[pcur]

    def usd_rate(c: str):  # dollars per unit of c, by date
        if c == "USD":
            return None
        s = yf.Ticker(f"{c}USD=X").history(period="max", interval="1d")["Close"]
        s.index = [i.date().isoformat() for i in s.index]
        return s.reindex(sorted(set(s.index) | set(closes.index))).ffill().reindex(closes.index)
    if cur != pcur:  # price and statements in different currencies: put the price in the statements' currency
        p_usd, s_usd = usd_rate(pcur), usd_rate(cur)
        closes = (closes * (p_usd if p_usd is not None else 1) / (s_usd if s_usd is not None else 1)).dropna()
        notes["valuation_note"] = f"Price converted from {pcur} to {cur} at each date's exchange rate so multiples match the statements."
    # Dual-class filers tag one class on the cover page; scale to Yahoo's all-class count when it is clearly larger
    scale = 1.0
    shout = next((r for r in st["statements"].get("balance", []) if r["key"] == "shout"), None)
    last_sec = shout["A"].get(st["periods"]["A"][-1]) if shout and st["periods"]["A"] else None
    try:
        implied = (equity.info(t) or {}).get("impliedSharesOutstanding")
    except Exception:
        implied = None
    if last_sec and implied and 1.05 <= implied / last_sec <= 3:
        scale = implied / last_sec
        notes["shares_note"] = (f"SEC's share count ({last_sec / 1e6:,.0f}M) covers one share class; multiples use Yahoo's "
                                f"all-class count ({implied / 1e6:,.0f}M), scaling history by {scale:.3f}.")
    return closes, scale, notes


def valuation_rows(t: str) -> list[dict[str, Any]]:
    """sec.valuation for one name (cached 12 hours; empty when it has no usable filings)."""
    def build() -> list[dict[str, Any]]:
        st = sec.statements(t)
        if not st.get("ok"):
            return []
        closes, scale, _ = prices_for(t, st)
        return sec.valuation(st, closes, scale)
    try:
        return equity.cached(f"valhist:{t}", 12 * 3600, build)
    except Exception:
        return []


def series(t: str, key: str) -> pd.Series:
    """One multiple over time: quarter ends where there are enough, otherwise fiscal year ends."""
    label = MULTIPLES[key]
    row = next((r for r in valuation_rows(t) if r["label"] == label), None)
    if not row:
        return pd.Series(dtype=float)
    pts = {**row["A"], **row["Q"]}  # quarter ends where tagged, fiscal year ends fill the gaps
    s = pd.Series({pd.Timestamp(e): v for e, v in pts.items() if v is not None}, dtype=float).sort_index()
    if key != "fcf_yield":
        s = s[(s > 0) & (s < 500)]  # negative or absurd multiples (loss years) would wreck a median
    return s


def to_calendar_quarters(s: pd.Series) -> pd.Series:
    """Put each value on the calendar quarter its period ends in (fiscal calendars differ across peers)."""
    if s.empty:
        return s
    q = s.copy()
    q.index = [pd.Timestamp(d).to_period("Q").end_time.normalize() for d in s.index]
    return q[~q.index.duplicated(keep="last")]


def history(t: str, peers: list[str], key: str) -> dict[str, Any]:
    if key not in MULTIPLES:
        return {"ok": False, "error": "Unknown multiple"}
    names = [t] + [p for p in peers if p != t]
    with ThreadPoolExecutor(max_workers=6) as ex:
        got = dict(zip(names, ex.map(lambda x: series(x, key), names)))
    own = got[t]
    if own.empty:
        return {"ok": False, "error": f"No {MULTIPLES[key]} history for {t} from its filings."}
    peer_q = {p: to_calendar_quarters(got[p]) for p in peers if not got.get(p, pd.Series(dtype=float)).empty}
    own_q = to_calendar_quarters(own)
    med = pd.Series(dtype=float)
    if peer_q:
        df = pd.DataFrame(peer_q)
        grid = pd.date_range(min(df.index.min(), own_q.index.min()), max(df.index.max(), own_q.index.max()), freq="QE")
        # A peer that only files year-end figures keeps its last value for up to three quarters
        df = df.reindex(grid).ffill(limit=3)
        med = df.median(axis=1, skipna=True).dropna()
        med = med[med.index >= own_q.index.min()]
    return {"ok": True, "multiple": key, "label": MULTIPLES[key], "pct": key == "fcf_yield",
            "own": [[d.date().isoformat(), round(float(v), 4)] for d, v in own_q.items()],
            "peer_median": [[d.date().isoformat(), round(float(v), 4)] for d, v in med.dropna().items()],
            "peers_used": sorted(peer_q), "peers_missing": [p for p in peers if p not in peer_q],
            "note": f"{MULTIPLES[key]} at each quarter end from SEC filings (trailing twelve months; GAAP figures, so one-off charges "
                    "show up). Peer line = median of the peers with that quarter; peers with losses drop out of P/E quarters."}
