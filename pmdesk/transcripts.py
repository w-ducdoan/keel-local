"""TRAN: earnings call transcripts, read in the security window.

Two free sources:
- The Motley Fool's transcript pages (default, no key). A ticker's quote page (fool.com/quote/<exchange>/<ticker>/)
  embeds its recent calls; each call page holds the call as <p><strong>Speaker:</strong> text</p> turns under a
  "Full Conference Call Transcript" heading. Only the call is kept, not Fool's summary.
- Alpha Vantage's EARNINGS_CALL_TRANSCRIPT (fallback, free key in .secrets/alphavantage_key, 25 calls a day,
  1 a second). It fills quarters Fool doesn't list and adds each speaker's job title. Its quarters are fiscal
  ("2026Q2"), the same labels Fool uses ("Q2 2026").

The quarter list comes from Robinhood's earnings history (fiscal year and quarter of each report) when signed in,
else from Fool's list stepped back eight quarters. A parsed call never changes, so it is saved in the local store
and fetched once. An empty Alpha Vantage answer is remembered for 3 days so it doesn't spend the daily quota.
"""
from __future__ import annotations

import html
import re
import threading
import time
from datetime import datetime, timezone
from typing import Any

import requests

from . import equity, rh_mcp, store
from .config import SECRETS_DIR

BASE = "https://www.fool.com"
AV_URL = "https://www.alphavantage.co/query"
AV_KEY_FILE = SECRETS_DIR / "alphavantage_key"
UA = {"User-Agent": "Mozilla/5.0 (Keel; local transcript reader)"}
EXCHANGES = ("nasdaq", "nyse", "nysemkt", "otc")
N_QUARTERS = 8
AV_EMPTY_RETRY = 3 * 86400
PATH = re.compile(r"^/earnings/call-transcripts/\d{4}/\d{2}/\d{2}/[a-z0-9-]+/$")
AV_ID = re.compile(r"^av:([A-Z][A-Z0-9.\-]{0,9}):(\d{4})Q([1-4])$")
_LIST = re.compile(r'"path":"(/earnings/call-transcripts/\d{4}/\d{2}/\d{2}/[a-z0-9-]+/)"[^{}]*?"headline":"((?:[^"\\]|\\.)*)"')
_QTR = re.compile(r"\b(Q[1-4])\s+(?:Fiscal\s+)?(\d{4})\b", re.I)
_av_lock = threading.Lock()
_av_last = [0.0]


def _get(url: str, **kw: Any) -> requests.Response:
    return requests.get(url, headers=UA, timeout=15, **kw)


def _text(s: str) -> str:
    return html.unescape(re.sub(r"<[^>]+>", "", s)).replace("\xa0", " ").strip()


def _yq(label: str | None) -> tuple[int, int] | None:
    """'Q2 2026' -> (2026, 2)."""
    m = _QTR.search(label or "")
    return (int(m.group(2)), int(m.group(1)[1])) if m else None


def _label(y: int, q: int) -> str:
    return f"Q{q} {y}"


def _back(y: int, q: int, n: int) -> list[tuple[int, int]]:
    """(y, q) and the n-1 quarters before it, newest first."""
    out = []
    for _ in range(n):
        out.append((y, q))
        y, q = (y - 1, 4) if q == 1 else (y, q - 1)
    return out


def av_key() -> str | None:
    try:
        k = AV_KEY_FILE.read_text(encoding="utf-8").strip()
        return k or None
    except OSError:
        return None


# ---------- pure parsers (tested) ----------
def parse_list(page: str, t: str) -> list[dict[str, Any]]:
    """Calls embedded in a Fool quote page, newest first. Keeps only headlines naming this ticker, e.g. '(AAPL)'."""
    s = page.replace('\\"', '"')
    seen, out = set(), []
    for path, head in _LIST.findall(s):
        head = _text(head.replace('\\"', '"'))
        if path in seen or f"({t.upper()})" not in head.upper():
            continue
        seen.add(path)
        y, m, d = path.split("/")[3:6]
        q = _QTR.search(head)
        out.append({"id": path, "path": path, "title": head, "date": f"{y}-{m}-{d}", "source": "fool",
                    "quarter": f"{q.group(1).upper()} {q.group(2)}" if q else None})
    out.sort(key=lambda x: x["date"], reverse=True)
    return out


_HANDOFF = re.compile(r"first question|open (?:the )?(?:call|line|floor)?\s*(?:up )?(?:for|to) (?:your )?questions|"
                      r"question[- ]and[- ]answer|q&a session|take (?:your |our |some )?questions", re.I)


def _qa_index(turns: list[dict[str, Any]]) -> int | None:
    """First turn of the Q&A, after the prepared remarks: the operator introducing a question ('our first question',
    'take our first from ...'), or the turn after one that ends by handing over to questions."""
    for i, x in enumerate(turns):
        if i < 2:
            continue
        if x["speaker"].lower() == "operator" and re.search(r"\b(?:question|first)\b", x["text"], re.I):
            return i
        if i + 1 < len(turns) and _HANDOFF.search(x["text"][-220:]):
            return i + 1
    return None


def _doc(turns: list[dict[str, Any]], **extra: Any) -> dict[str, Any]:
    return {"ok": True, "turns": turns, "qa_index": _qa_index(turns),
            "speakers": list(dict.fromkeys(x["speaker"] for x in turns)),
            "words": sum(len(x["text"].split()) for x in turns), **extra}


def parse_call(page: str) -> dict[str, Any]:
    """Speaker turns from a Fool call page. Paragraphs without a leading speaker continue the previous turn."""
    title = re.search(r"<h1[^>]*>(.*?)</h1>", page, re.S)
    start = re.search(r'<h2[^>]*id="full-conference-call-transcript"[^>]*>.*?</h2>', page, re.S)
    if not start:
        start = re.search(r"<h2[^>]*>\s*Full Conference Call Transcript\s*</h2>", page, re.S | re.I)
    if not start:
        return {"ok": False, "error": "This page has no transcript section."}
    body = page[start.end():]
    end = re.search(r"<h2[\s>]|<div[^>]*(?:id|class)=\"[^\"]*(?:article-disclosure|related)", body)
    body = body[:end.start()] if end else body
    turns: list[dict[str, Any]] = []
    for p in re.findall(r"<p[^>]*>(.*?)</p>", body, re.S):
        sp = re.match(r"\s*<strong>(.*?)</strong>\s*(.*)", p, re.S)
        if sp and _text(sp.group(1)).endswith(":"):
            turns.append({"speaker": _text(sp.group(1))[:-1].strip(), "text": _text(sp.group(2))})
        elif turns:
            txt = _text(p)
            if txt:
                turns[-1]["text"] += "\n\n" + txt
    if not turns:
        return {"ok": False, "error": "Could not read the speaker turns on this page."}
    return _doc(turns, title=_text(title.group(1)) if title else None, source="The Motley Fool")


def parse_av(d: dict[str, Any]) -> dict[str, Any]:
    """Alpha Vantage JSON -> the same shape as parse_call, plus each speaker's job title."""
    if "transcript" not in d:
        msg = d.get("Information") or d.get("Note") or d.get("Error Message") or "No answer from Alpha Vantage."
        limited = bool(re.search(r"rate limit|requests per day|sparingly|premium", msg, re.I))
        return {"ok": False, "limited": limited,
                "error": "Alpha Vantage's free limit is used up for today (25 calls). Try again tomorrow." if limited else msg[:200]}
    turns = [{"speaker": (x.get("speaker") or "Unknown").strip(), "title": (x.get("title") or "").strip() or None,
              "text": re.sub(r"\n{3,}", "\n\n", (x.get("content") or "").strip())}
             for x in d["transcript"] if (x.get("content") or "").strip()]
    if not turns:
        return {"ok": False, "empty": True, "error": "Alpha Vantage has no transcript for this quarter yet."}
    return _doc(turns, source="Alpha Vantage")


def merge_quarters(fool: list[dict[str, Any]], reported: list[tuple[int, int, str | None]], t: str,
                   has_av: bool) -> list[dict[str, Any]]:
    """One row per recent quarter, newest first: Fool's call where it has one, else an Alpha Vantage row.
    reported: (fiscal year, quarter, report date) from Robinhood; empty means step back from Fool's newest."""
    by_q = {}
    for c in fool:
        k = _yq(c.get("quarter"))
        if k and k not in by_q:
            by_q[k] = c
    if reported:
        want = sorted({(y, q) for y, q, _ in reported}, reverse=True)[:N_QUARTERS]
        dates = {(y, q): d for y, q, d in reported}
    elif by_q:
        want, dates = _back(*max(by_q), N_QUARTERS), {}
    else:
        return list(fool)
    out = []
    for y, q in want:
        if (y, q) in by_q:
            out.append(by_q[(y, q)])
        elif has_av:
            out.append({"id": f"av:{t}:{y}Q{q}", "quarter": _label(y, q), "date": dates.get((y, q)),
                        "title": f"{t} {_label(y, q)} earnings call", "source": "av"})
    # Fool calls outside the wanted window (older, or no quarter in the headline) stay at the end.
    used = {c["id"] for c in out}
    out += [c for c in fool if c["id"] not in used and (_yq(c.get("quarter")) or (0, 0)) < min(want)]
    return out


# ---------- fetchers ----------
def _fool_list(t: str) -> dict[str, Any]:
    known = store.kv_get(f"tran_exch:{t}")
    tried = [known] + [e for e in EXCHANGES if e != known] if known else list(EXCHANGES)
    for ex in tried:
        try:
            r = _get(f"{BASE}/quote/{ex}/{t.lower()}/")
        except requests.RequestException as e:
            return {"ok": False, "error": f"Could not reach fool.com ({e.__class__.__name__})."}
        if r.status_code != 200:
            continue
        store.kv_set(f"tran_exch:{t}", ex)
        return {"ok": True, "calls": parse_list(r.text, t), "source": f"{BASE}/quote/{ex}/{t.lower()}/"}
    return {"ok": False, "error": f"fool.com has no page for {t}."}


def _reported(t: str) -> list[tuple[int, int, str | None]]:
    """(fiscal year, quarter, report date) of reports already out, from Robinhood. Empty when not signed in."""
    try:
        if not rh_mcp.has_session():
            return []
        with rh_mcp._lock:
            rows = rh_mcp.call("get_earnings_results", {"symbol": t}).get("results", [])
    except Exception:
        return []
    out = []
    for r in rows:
        if r.get("year") and r.get("quarter") and (r.get("eps") or {}).get("actual") not in (None, ""):
            out.append((int(r["year"]), int(r["quarter"]), (r.get("report") or {}).get("date")))
    return out


def calls(t: str) -> dict[str, Any]:
    """Recent calls for a ticker (6-hour cache)."""
    t = t.upper()

    def build() -> dict[str, Any]:
        fl = _fool_list(t)
        items = merge_quarters(fl.get("calls") or [], _reported(t), t, av_key() is not None)
        if not items:
            why = fl.get("error") or f"No earnings call transcripts listed for {t}."
            return {"ok": False, "error": why + ("" if av_key() else " Add a free Alpha Vantage key in .secrets/alphavantage_key for a second source.")}
        return {"ok": True, "calls": items, "source": fl.get("source")}

    return equity.cached(f"tran_list:{t}", 6 * 3600, build)


def _fool_call(path: str) -> dict[str, Any]:
    hit = store.kv_get(f"tran:{path}")
    if hit:
        return hit
    try:
        r = _get(BASE + path)
    except requests.RequestException as e:
        return {"ok": False, "error": f"Could not reach fool.com ({e.__class__.__name__})."}
    if r.status_code != 200:
        return {"ok": False, "error": f"fool.com said {r.status_code}."}
    out = {**parse_call(r.text), "url": BASE + path}
    if out.get("ok"):
        out["fetched"] = datetime.now(timezone.utc).isoformat(timespec="seconds")
        store.kv_set(f"tran:{path}", out)
    return out


def _av_call(t: str, y: int, q: int) -> dict[str, Any]:
    key = f"tran:av:{t}:{y}Q{q}"
    hit = store.kv_get(key)
    if hit and (hit.get("ok") or time.time() - hit.get("checked", 0) < AV_EMPTY_RETRY):
        return hit
    k = av_key()
    if not k:
        return {"ok": False, "error": "No Alpha Vantage key (.secrets/alphavantage_key)."}
    with _av_lock:  # free key: at most one request a second
        time.sleep(max(0.0, 1.2 - (time.time() - _av_last[0])))
        try:
            r = requests.get(AV_URL, params={"function": "EARNINGS_CALL_TRANSCRIPT", "symbol": t, "quarter": f"{y}Q{q}", "apikey": k},
                             headers=UA, timeout=20)
            d = r.json()
        except (requests.RequestException, ValueError) as e:
            return {"ok": False, "error": f"Could not reach Alpha Vantage ({e.__class__.__name__})."}
        finally:
            _av_last[0] = time.time()
    out = parse_av(d)
    if out.get("ok"):
        out.update(title=f"{t} {_label(y, q)} Earnings Call Transcript",
                   fetched=datetime.now(timezone.utc).isoformat(timespec="seconds"))
        store.kv_set(key, out)
    elif out.get("empty"):
        store.kv_set(key, {**out, "checked": time.time()})
    return out


def call(cid: str) -> dict[str, Any]:
    """One parsed call by id: a Fool path, or 'av:TICKER:2026Q2'."""
    cid = cid or ""
    m = AV_ID.match(cid)
    if m:
        out = _av_call(m.group(1), int(m.group(2)), int(m.group(3)))
    elif PATH.match(cid):
        out = _fool_call(cid)
    else:
        return {"ok": False, "error": "Not a transcript id."}
    if out.get("ok"):  # saved calls keep their text; the Q&A marker follows the current rule
        out = {**out, "qa_index": _qa_index(out["turns"])}
    return out


def load(t: str) -> dict[str, Any]:
    """The TRAN section: the call list plus the newest readable call (an empty Alpha Vantage quarter is skipped)."""
    lst = calls(t)
    if not lst.get("ok"):
        return lst
    doc, first = None, lst["calls"][0]["id"]
    for c in lst["calls"][:3]:
        doc, first = call(c["id"]), c["id"]
        if doc.get("ok") or doc.get("limited"):
            break
    return {**lst, "path": first, "doc": doc}
