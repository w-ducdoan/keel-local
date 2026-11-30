"""INS: who is trading the stock. Company insiders from SEC Form 4, members of Congress from STOCK Act disclosures.

Form 4 (officers, directors, 10% owners) must be filed within two business days of the trade, so it is the fastest
public read on management's own buying and selling. Each filing's raw XML is read from SEC EDGAR (the filing list
from data.sec.gov/submissions, the document from sec.gov/Archives) and saved locally by accession number, since a
filed Form 4 never changes. Codes that matter: P = open-market purchase, S = open-market sale. The rest (awards,
option exercises, tax withholding, gifts) are compensation mechanics and are shown but not counted as signals.
10b5-1 marks a sale under a pre-arranged trading plan, which says less than a discretionary sale.

Congressional trades come from Robinhood's read-only MCP tool (Tip Ranks data). They are disclosed up to 45 days
after the trade and the amounts are ranges, never exact figures.
"""
from __future__ import annotations

import json
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor
import xml.etree.ElementTree as ET
from datetime import date, timedelta
from typing import Any

import requests

from . import equity, rh_mcp, sec, sec_events
from .config import DATA_DIR

F4_DIR = DATA_DIR / "sec" / "form4_v2"  # v2 rows carry the issuer CIK
_pace = threading.Lock()
_last = [0.0]
CODES = {"P": "buy", "S": "sell", "A": "award", "M": "option", "X": "option", "C": "option", "F": "tax",
         "G": "gift", "D": "disposed", "J": "other", "I": "other", "W": "other", "Z": "other"}
CODE_TEXT = {"P": "Open-market purchase", "S": "Open-market sale", "A": "Grant or award", "M": "Option exercise",
             "X": "Option exercise", "C": "Conversion of a derivative", "F": "Shares withheld for tax",
             "G": "Gift", "D": "Sold back to the company", "J": "Other", "I": "Discretionary (plan)", "W": "Will or inheritance"}


def _v(el: ET.Element | None, path: str) -> str | None:
    """Text of <path><value> (Form 4 wraps most fields in <value>), or of <path> itself."""
    if el is None:
        return None
    x = el.find(path + "/value")
    if x is None:
        x = el.find(path)
    if x is None:
        return None
    return (x.text or "").strip() or None


def _num(s: str | None) -> float | None:
    try:
        return float(s) if s not in (None, "") else None
    except ValueError:
        return None


# ---------- pure parser (tested) ----------
def parse_form4(xml: str, url: str | None = None, filed: str | None = None) -> list[dict[str, Any]]:
    """Non-derivative transactions in one Form 4, one row each. Empty list when the XML can't be read."""
    try:
        root = ET.fromstring(xml.encode("utf-8") if isinstance(xml, str) else xml)
    except ET.ParseError:
        return []
    owners, roles = [], []
    for o in root.findall("reportingOwner"):
        owners.append(_v(o, "reportingOwnerId/rptOwnerName") or "Unknown")
        rel = o.find("reportingOwnerRelationship")
        title = _v(rel, "officerTitle")
        role = title or ("Director" if _v(rel, "isDirector") in ("1", "true") else
                         "10% owner" if _v(rel, "isTenPercentOwner") in ("1", "true") else _v(rel, "otherText") or "")
        if role and role not in roles:
            roles.append(role)
    issuer = _v(root, "issuer/issuerCik")
    notes = " ".join((f.text or "") for f in root.findall("footnotes/footnote"))
    plan = _v(root, "aff10b5One") in ("1", "true") or bool(re.search(r"10b5-1", notes, re.I))
    out = []
    for tx in root.findall("nonDerivativeTable/nonDerivativeTransaction"):
        code = _v(tx, "transactionCoding/transactionCode") or ""
        sh, px = _num(_v(tx, "transactionAmounts/transactionShares")), _num(_v(tx, "transactionAmounts/transactionPricePerShare"))
        d = _v(tx, "transactionDate") or ""
        out.append({
            "date": d[:10], "filed": filed, "insider": " / ".join(owners), "position": ", ".join(roles), "code": code,
            "kind": CODES.get(code, "other"), "text": CODE_TEXT.get(code, code), "shares": sh, "price": px or None,
            "value": sh * px if sh and px else None,
            "acq": _v(tx, "transactionAmounts/transactionAcquiredDisposedCode"),
            "owned_after": _num(_v(tx, "postTransactionAmounts/sharesOwnedFollowingTransaction")),
            "security": _v(tx, "securityTitle"), "plan": plan and code == "S",
            "lag": (date.fromisoformat(filed) - date.fromisoformat(d[:10])).days if filed and len(d) >= 10 else None,
            "url": url, "issuer_cik": int(issuer) if issuer and issuer.isdigit() else None,
            "issuer": _v(root, "issuer/issuerTradingSymbol"),
        })
    return out


def summarize(tx: list[dict[str, Any]], days: int = 365, today: date | None = None) -> dict[str, Any]:
    """Open-market buys and sells over the window, plus a cluster flag: 2+ different insiders buying within 30 days."""
    cut = ((today or date.today()) - timedelta(days=days)).isoformat()
    yr = [x for x in tx if x["date"] >= cut]
    buys = [x for x in yr if x["kind"] == "buy"]
    sells = [x for x in yr if x["kind"] == "sell"]
    cluster = None
    for b in sorted(buys, key=lambda x: x["date"]):
        end = (date.fromisoformat(b["date"]) + timedelta(days=30)).isoformat()
        who = {x["insider"] for x in buys if b["date"] <= x["date"] <= end}
        if len(who) >= 2:
            cluster = {"start": b["date"], "insiders": sorted(who)}
    return {"buys": len(buys), "sells": len(sells), "buy_value": sum(x["value"] or 0 for x in buys),
            "sell_value": sum(x["value"] or 0 for x in sells),
            "plan_sells": sum(1 for x in sells if x["plan"]), "cluster": cluster}


def roster(tx: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Each insider's latest filed holding (shares owned after their newest transaction)."""
    seen: dict[str, dict[str, Any]] = {}
    for x in sorted(tx, key=lambda x: (x["date"], x["filed"] or "")):
        seen[x["insider"]] = {"name": x["insider"], "position": x["position"], "latest": x["text"], "date": x["date"],
                              "shares": x["owned_after"] if x["owned_after"] is not None else seen.get(x["insider"], {}).get("shares")}
    return sorted(seen.values(), key=lambda r: r["date"], reverse=True)


def parse_congress(d: Any) -> list[dict[str, Any]]:
    """Robinhood's get_politician_trades answer -> rows, newest disclosure first."""
    d = d.get("data", d) if isinstance(d, dict) else {}
    out = []
    for r in (d.get("trades") or []) if isinstance(d, dict) else []:
        rng = r.get("amount_range") or {}
        td, dd = r.get("transaction_date"), r.get("disclosure_date")
        try:
            lag = (date.fromisoformat(dd) - date.fromisoformat(td)).days
        except (TypeError, ValueError):
            lag = None
        out.append({"name": r.get("politician_name"), "party": (r.get("party") or "")[:1], "chamber": r.get("position"),
                    "kind": (r.get("transaction_type") or "").lower(), "date": td, "disclosed": dd, "lag": lag,
                    "min": _num(rng.get("min")), "max": _num(rng.get("max")), "asset": r.get("asset_type")})
    out.sort(key=lambda x: (x["disclosed"] or "", x["date"] or ""), reverse=True)
    return out


# ---------- fetchers ----------
def _f4_doc(cik: int, acc: str, primary: str, filed: str) -> list[dict[str, Any]]:
    F4_DIR.mkdir(parents=True, exist_ok=True)
    p = F4_DIR / f"{acc}.json"
    if p.exists():
        return json.loads(p.read_text(encoding="utf-8"))
    url = sec_events._url(cik, acc, primary.split("/")[-1])  # raw XML, not the xslF345 rendering
    with _pace:  # requests start at most ~8 a second (SEC allows 10); several can be in flight at once
        time.sleep(max(0.0, 0.125 - (time.time() - _last[0])))
        _last[0] = time.time()
    r = requests.get(url, headers=sec._ua(), timeout=30)
    if r.status_code != 200:
        return []
    rows = parse_form4(r.text, sec_events._url(cik, acc, primary), filed)
    p.write_text(json.dumps(rows), encoding="utf-8")
    return rows


def form4(t: str, days: int = 400, max_filings: int = 80) -> dict[str, Any]:
    """Form 4 transactions for a ticker over `days` (by filing date). 30-minute cache on the list."""
    t = t.upper()

    def build() -> dict[str, Any]:
        c = sec.cik(t)
        if not c:
            return {"ok": False, "error": f"No SEC filer found for {t}."}
        rec = sec_events._submissions(c)["filings"]["recent"]
        cut = (date.today() - timedelta(days=days)).isoformat()
        idx = [i for i, f in enumerate(rec["form"]) if f in ("4", "4/A") and rec["filingDate"][i] >= cut][:max_filings]
        with ThreadPoolExecutor(6) as ex:
            docs = ex.map(lambda i: _f4_doc(c, rec["accessionNumber"][i], rec["primaryDocument"][i], rec["filingDate"][i]), idx)
            # A company's filing list also holds Form 4s it filed as an OWNER of another company's stock
            # (Berkshire buying a stake): keep only filings where this company is the issuer.
            tx = [x for d in docs for x in d if x.get("issuer_cik") in (None, c)]
        tx.sort(key=lambda x: (x["date"], x["filed"] or ""), reverse=True)
        return {"ok": True, "transactions": tx, "filings": len(idx), "cik": c}

    return equity.cached(f"form4:{t}:{days}", 30 * 60, build)


def congress(t: str) -> dict[str, Any]:
    """Congressional trades in a ticker (6-hour cache). Needs the Robinhood sign-in."""
    t = t.upper()

    def build() -> dict[str, Any]:
        if not rh_mcp.has_session():
            return {"ok": False, "error": "Robinhood is not signed in (congressional trades come through it)."}
        with rh_mcp._lock:
            d = rh_mcp.call("get_politician_trades", {"equity_symbol": t})
        return {"ok": True, "trades": parse_congress(d)}

    try:
        return equity.cached(f"congress:{t}", 6 * 3600, build)
    except Exception as e:
        return {"ok": False, "error": f"Congressional trades failed: {str(e)[:150]}"}


def congress_many(tickers: list[str]) -> dict[str, dict[str, Any]]:
    """Congressional trades for many tickers over one Robinhood session (one sign-in round trip, not one per name).
    Results land in the same 6-hour cache that congress() reads."""
    out, need = {}, []
    for t in tickers:
        hit = equity._cache.get(f"congress:{t}")
        if hit and time.time() - hit[0] < 6 * 3600:
            out[t] = hit[1]
        else:
            need.append(t)
    if need:
        if not rh_mcp.has_session():
            return {**out, **{t: {"ok": False, "error": "Robinhood is not signed in."} for t in need}}
        try:
            with rh_mcp._lock:
                res = rh_mcp.call_many([("get_politician_trades", {"equity_symbol": t}) for t in need])
        except Exception as e:
            return {**out, **{t: {"ok": False, "error": f"Congressional trades failed: {str(e)[:120]}"} for t in need}}
        for t, d in zip(need, res):
            v = {"ok": True, "trades": parse_congress(d)}
            with equity._lock:
                equity._cache[f"congress:{t}"] = (time.time(), v)
            out[t] = v
    return out


def load(t: str) -> dict[str, Any]:
    """The INS section: SEC Form 4 first (Yahoo's insider table if SEC fails), plus congressional trades."""
    try:
        f = form4(t)
    except sec.NoContact as e:
        f = {"ok": False, "error": str(e)}
    except Exception as e:
        f = {"ok": False, "error": f"SEC Form 4 read failed: {str(e)[:150]}"}
    if f.get("ok"):
        tx = f["transactions"]
        out = {"ok": True, "source": "SEC Form 4", "transactions": tx[:150], "roster": roster(tx), "year": summarize(tx),
               "filings": f["filings"]}
    else:
        out = {**equity.sec_ins(t), "source": "Yahoo", "sec_error": f.get("error")}
    out["congress"] = congress(t)
    if not out.get("ok") and out["congress"].get("ok"):
        out["ok"] = True  # no insider data, but there are congressional trades to show
    return out


def book(tickers: list[str], held: set[str], days: int = 30) -> dict[str, Any]:
    """Open-market insider trades and congressional trades across your names over the last `days` (by filing or
    disclosure date), newest first. Grants, exercises and tax withholding are left out here."""
    cut = (date.today() - timedelta(days=days)).isoformat()
    rows, errors = [], []

    def one(t: str) -> tuple[str, dict[str, Any] | None, str | None]:
        try:
            return t, form4(t, days=days + 5, max_filings=40), None
        except Exception as e:
            return t, None, f"{t}: {str(e)[:80]}"

    with ThreadPoolExecutor(4) as ex:  # SEC pacing is shared, so four names at once stays under its limit
        got = list(ex.map(one, tickers))
    cgs = congress_many(tickers)
    for t, f, err in got:
        if err:
            errors.append(err)
        for x in (f or {}).get("transactions") or []:
            if x["kind"] in ("buy", "sell") and (x["filed"] or x["date"]) >= cut:
                rows.append({**x, "ticker": t, "who": "insider", "held": t in held, "when": x["filed"] or x["date"]})
        for x in cgs.get(t, {}).get("trades") or []:
            if (x["disclosed"] or "") >= cut and x["kind"] in ("buy", "sell"):
                rows.append({**x, "ticker": t, "who": "congress", "held": t in held, "when": x["disclosed"],
                             "insider": x["name"], "position": f"{x['chamber'] or ''} ({x['party']})"})
    rows.sort(key=lambda x: (x["when"], x["date"] or ""), reverse=True)
    names = {}
    for x in rows:
        if x["who"] == "insider":
            s = names.setdefault(x["ticker"], {"ticker": x["ticker"], "held": x["held"], "buy": 0.0, "sell": 0.0, "n_buy": 0, "n_sell": 0})
            s["buy" if x["kind"] == "buy" else "sell"] += x["value"] or 0
            s["n_buy" if x["kind"] == "buy" else "n_sell"] += 1
    return {"ok": True, "days": days, "rows": rows[:300], "names": sorted(names.values(), key=lambda s: -(s["buy"] + s["sell"])),
            "scanned": len(tickers), "errors": errors}
