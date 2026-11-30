"""Your calls: the thesis **Action Flag:** line as a sized action (added 2026-11-27, per you).

Every holding's thesis carries its current call on one line, e.g.
  **Action Flag:** **Trim 0.25 sh (2026-11-26; recommended, not yet executed).** Price about $246 vs ...
A call that needs a trade (Trim, Exit, Sell, Add, Buy, Starter) and is not marked executed becomes an ACT card in
DO TODAY and the brief, with its size. Hold / Pass / Watch calls make no card. Once Robinhood shows a matching fill
after the call date, the card turns into a short REVIEW asking for the thesis line to be updated. Rule-based; no AI.
"""
from __future__ import annotations

import re
from pathlib import Path
from typing import Any

LINE = re.compile(r"^\*\*Action Flag:\*\*\s*(.+)$", re.M)
SELL = {"trim", "exit", "sell"}
BUY = {"add", "buy", "starter"}
VERB = re.compile(r"^(trim|exit|sell|add|buy|starter|hold|pass|watch)\b", re.I)


def _clean(s: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"[*_`]|\[\[[^\]|]*\|([^\]]*)\]\]|\[\[([^\]]*)\]\]", r"\1\2", s)).strip()


def parse(raw: str) -> dict[str, Any] | None:
    """One Action Flag line -> call. The head is the first bold segment (the call itself); the rest is the reason."""
    m = re.match(r"\*\*(.+?)\*\*(.*)$", raw.strip())
    head, rest = (m.group(1), m.group(2)) if m else (raw, "")
    head, rest = _clean(head).rstrip("."), _clean(rest)
    v = VERB.match(head)
    if not v:
        return None
    verb = v.group(1).lower()
    side = "sell" if verb in SELL else "buy" if verb in BUY else None
    low = head.lower()
    executed = bool(re.search(r"(?<!not yet )(?<!not )\bexecuted\b|\bfilled\b|\bdone\b", low))
    sh = re.search(r"(\d+(?:\.\d+)?)\s*(?:sh\b|shares?\b)", head, re.I)
    to_pct = re.search(r"\bto\s*~?(\d+(?:\.\d+)?)\s*%", head, re.I)
    dollars = re.search(r"\$\s?([\d,]+(?:\.\d+)?)", head) if side == "buy" else None
    d = re.search(r"\d{4}-\d{2}-\d{2}", head)
    return {"verb": verb, "side": side, "head": head, "reason": rest[:300], "date": d.group(0) if d else None,
            "shares": float(sh.group(1)) if sh else None, "to_pct": float(to_pct.group(1)) / 100 if to_pct else None,
            "dollars": float(dollars.group(1).replace(",", "")) if dollars else None,
            "open": bool(side) and not executed}


def read(thesis_path: str | Path | None) -> dict[str, Any] | None:
    if not thesis_path:
        return None
    p = Path(thesis_path)
    if p.is_dir():
        p = p / "thesis.md"
    if not p.exists():
        return None
    m = LINE.search(p.read_text(encoding="utf-8"))
    return parse(m.group(1)) if m else None


def size(call: dict[str, Any], price: float | None, weight: float | None, nav: float) -> dict[str, Any] | None:
    """Order suggestion: shares (and dollars) from the call; a 'to X%' call is sized from the live weight."""
    if not call.get("side") or not price:
        return None
    sh = call.get("shares")
    if sh is None and call.get("to_pct") is not None and weight is not None and nav:
        sh = abs(weight - call["to_pct"]) * nav / price
    if sh is None and call.get("dollars"):
        sh = call["dollars"] / price
    if sh is None:
        return {"side": call["side"]}
    return {"side": call["side"], "shares": sh, "dollars": sh * price, "basis": "thesis Action Flag"}


def filled(call: dict[str, Any], ticker: str, changes: list[dict[str, Any]]) -> dict[str, Any] | None:
    """A position change on or after the call date in the call's direction (Robinhood refresh)."""
    kinds = {"sell": ("trim", "exit"), "buy": ("new", "add")}.get(call.get("side") or "", ())
    for c in changes:
        if c.get("ticker") == ticker and c.get("kind") in kinds and (not call.get("date") or str(c.get("date")) >= call["date"]):
            return c
    return None
