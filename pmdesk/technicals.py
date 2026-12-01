"""GPC technical chart: OHLCV bars at any bar size (1m to weekly) plus standard indicators.

Indicator math is plain pandas, no lookahead: each value uses only bars up to and including its own.
"""
from __future__ import annotations

import threading
import time
from typing import Any

import numpy as np
import pandas as pd
import yfinance as yf

from . import market

# bar size -> (Yahoo lookback, cache seconds, intraday). Yahoo's limits: 1m about 7 days, 5m-30m 60 days, 1h 730 days.
INTERVALS: dict[str, tuple[str, int, bool]] = {
    "1m": ("7d", 30, True),
    "5m": ("60d", 60, True),
    "15m": ("60d", 120, True),
    "30m": ("60d", 300, True),
    "1h": ("730d", 600, True),
    "1d": ("10y", 3600, False),
    "1wk": ("max", 6 * 3600, False),
}

_cache: dict[tuple[str, str, bool], tuple[float, dict[str, Any]]] = {}
_lock = threading.Lock()


# ---- indicators (pure) -------------------------------------------------------------

def sma(s: pd.Series, n: int) -> pd.Series:
    return s.rolling(n, min_periods=n).mean()


def ema(s: pd.Series, n: int) -> pd.Series:
    """Seeded so the first value appears at bar n (like most charting packages), not from bar 1."""
    return s.ewm(span=n, adjust=False, min_periods=n).mean()


def rsi(close: pd.Series, n: int = 14) -> pd.Series:
    """Wilder's RSI."""
    d = close.diff()
    up = d.clip(lower=0).ewm(alpha=1 / n, adjust=False, min_periods=n).mean()
    dn = (-d.clip(upper=0)).ewm(alpha=1 / n, adjust=False, min_periods=n).mean()
    rs = up / dn
    out = 100 - 100 / (1 + rs)
    out[(dn == 0) & (up > 0)] = 100.0
    out[(dn == 0) & (up == 0)] = 50.0
    return out.where(up.notna())


def macd(close: pd.Series, fast: int = 12, slow: int = 26, signal: int = 9) -> pd.DataFrame:
    line = ema(close, fast) - ema(close, slow)
    sig = line.ewm(span=signal, adjust=False, min_periods=signal).mean()
    return pd.DataFrame({"macd": line, "signal": sig, "hist": line - sig})


def bollinger(close: pd.Series, n: int = 20, k: float = 2.0) -> pd.DataFrame:
    mid = sma(close, n)
    sd = close.rolling(n, min_periods=n).std(ddof=0)
    return pd.DataFrame({"mid": mid, "upper": mid + k * sd, "lower": mid - k * sd})


def vwap(df: pd.DataFrame) -> pd.Series:
    """Session VWAP on typical price, reset at the start of each trading day (index in exchange time)."""
    tp = (df["high"] + df["low"] + df["close"]) / 3
    pv = tp * df["volume"]
    day = pd.Index(pd.to_datetime(df.index).date)
    cum_pv = pv.groupby(day).cumsum()
    cum_v = df["volume"].groupby(day).cumsum()
    return (cum_pv / cum_v.replace(0, np.nan)).where(cum_v > 0)


def indicators(df: pd.DataFrame, intraday: bool) -> dict[str, pd.Series]:
    c = df["close"]
    out: dict[str, pd.Series] = {
        "sma20": sma(c, 20), "sma50": sma(c, 50), "sma200": sma(c, 200),
        "ema9": ema(c, 9), "ema21": ema(c, 21),
        "vol_ma20": sma(df["volume"], 20),
        "rsi14": rsi(c, 14),
    }
    bb = bollinger(c)
    out.update({"bb_upper": bb["upper"], "bb_mid": bb["mid"], "bb_lower": bb["lower"]})
    m = macd(c)
    out.update({"macd": m["macd"], "macd_signal": m["signal"], "macd_hist": m["hist"]})
    if intraday:
        out["vwap"] = vwap(df)
    return out


# ---- data ----------------------------------------------------------------------------

def _epoch(idx: pd.Index) -> list[int]:
    """Wall-clock seconds in the exchange's own time zone, written as if UTC, so the chart's axis
    shows 9:30 for the open whatever the viewer's zone."""
    ts = pd.to_datetime(idx)
    if ts.tz is not None:
        ts = ts.tz_localize(None)
    return [int(t.value // 10**9) for t in ts]


def frame_to_payload(symbol: str, interval: str, df: pd.DataFrame, prepost: bool = False) -> dict[str, Any]:
    intraday = INTERVALS[interval][2]
    df = df[["open", "high", "low", "close", "volume"]].dropna(subset=["open", "high", "low", "close"])
    df = df[~df.index.duplicated(keep="last")].sort_index()
    if df.empty:
        return {"symbol": symbol, "interval": interval, "bars": [], "note": "Yahoo returned no bars."}
    t = _epoch(df.index)
    # The autumn clock change repeats an hour of wall-clock time for round-the-clock instruments (FX,
    # futures); the chart needs strictly rising times, so keep the later bar of each repeat.
    keep = ~pd.Series(t).duplicated(keep="last").to_numpy()
    if not keep.all():
        df, t = df[keep], [ti for ti, k in zip(t, keep) if k]
    r = lambda v: None if v is None or not np.isfinite(v) else round(float(v), 6)  # noqa: E731
    bars = [[ti, r(o), r(h), r(lo), r(c), int(v) if np.isfinite(v) else 0]
            for ti, o, h, lo, c, v in zip(t, df["open"], df["high"], df["low"], df["close"], df["volume"].fillna(0))]
    ind = {k: [[ti, r(v)] for ti, v in zip(t, s) if np.isfinite(v)] for k, s in indicators(df, intraday).items()}
    note = None
    if intraday:
        note = (f"Yahoo bars, may lag a few minutes. History: {INTERVALS[interval][0]}."
                + (" Includes pre-market and after-hours." if prepost else ""))
    return {"symbol": symbol, "interval": interval, "intraday": intraday, "bars": bars, "ind": ind, "note": note}


def prior_close(daily_close: pd.Series, last_bar: pd.Timestamp) -> float | None:
    """Close of the last daily bar dated before the last intraday bar's session."""
    s = daily_close.dropna()
    day = pd.Timestamp(last_bar).date()
    s = s[[pd.Timestamp(i).date() < day for i in s.index]]
    return round(float(s.iloc[-1]), 6) if not s.empty else None


def load(symbol: str, interval: str = "1d", prepost: bool = False) -> dict[str, Any]:
    if interval not in INTERVALS:
        raise ValueError("interval must be one of " + ", ".join(INTERVALS))
    period, ttl, intraday = INTERVALS[interval]
    prepost = prepost and intraday
    key = (symbol, interval, prepost)
    with _lock:
        hit = _cache.get(key)
        if hit and time.time() - hit[0] < ttl:
            return hit[1]
    tk = yf.Ticker(market.yahoo_symbol(symbol))
    raw = tk.history(period=period, interval=interval, prepost=prepost, auto_adjust=True, actions=False)
    raw = raw.rename(columns=str.lower)
    out = frame_to_payload(symbol, interval, raw, prepost) if not raw.empty else \
        {"symbol": symbol, "interval": interval, "bars": [], "note": "Yahoo returned no bars."}
    if intraday and out["bars"]:
        # The official prior close (closing auction), not the last minute bar before it.
        try:
            daily = tk.history(period="10d", interval="1d", auto_adjust=True, actions=False)
            out["prev_close"] = prior_close(daily["Close"], raw.index[-1])
        except Exception:  # header falls back to the prior session's last bar
            pass
    if out["bars"]:
        with _lock:
            _cache[key] = (time.time(), out)
    return out
