"""Quarterly revenue for foreign filers (20-F / 40-F) from their quarterly results press releases.

These companies tag only annual figures in XBRL, but most file each quarter's press release as a 6-K exhibit
with a "Three-month period ended ..." table. Each release gives two quarters: the latest and the same quarter a
year earlier. The row read is the first one named net sales / revenue(s); amounts follow the table's own scale
("in millions", "in thousands"). Each filing's result is cached for good (published filings don't change)."""
from __future__ import annotations

import io
import json
import logging
import re
from datetime import date
import pandas as pd
import requests

from .. import sec, sec_events
from ..config import DATA_DIR

log = logging.getLogger("pmdesk.alt.pr")
CACHE = DATA_DIR / "alt_pr"
ROW = re.compile(r"^\s*(net sales|revenues?|total revenues?|net revenues?|total net revenues?|turnover)\s*$", re.I)
PERIOD = re.compile(r"(three[- ]months?(?: period)?|quarter) ended\s+([A-Z][a-z]+)\s+(\d{1,2})", re.I)
SCALE = re.compile(r"in (millions|thousands|billions)", re.I)
MONTHS = {m: i for i, m in enumerate(["january", "february", "march", "april", "may", "june", "july", "august", "september",
                                       "october", "november", "december"], 1)}


def _num(x: str) -> float | None:
    s = x.replace(",", "").replace("'", "").strip()
    neg = s.startswith("(") and s.endswith(")")
    s = s.strip("()")
    try:
        v = float(s)
    except ValueError:
        return None
    return -v if neg else v


def parse_release(html: str) -> dict[str, float]:
    """{quarter end ISO date: revenue} from one press release (the latest quarter and the year-ago quarter)."""
    try:
        tables = pd.read_html(io.StringIO(html))
    except ValueError:
        return {}
    for t in tables:
        cells = [[str(x) for x in r if str(x) != "nan"] for r in t.values]
        head = " ".join(" ".join(r) for r in cells[:4])
        m = PERIOD.search(head)
        if not m:  # a table with only six- or nine-month figures has no "three months ended" header
            continue
        years = [int(y) for y in re.findall(r"\b(20\d\d)\b", head)]
        years = list(dict.fromkeys(years))
        mon = MONTHS.get(m.group(2).lower())
        if not mon or len(years) < 2:
            continue
        for r in cells:
            if not r or not ROW.match(r[0]):
                continue
            nums: list[float] = []
            for x in r[1:]:
                v = _num(x)
                if v is not None and (not nums or v != nums[-1]):  # merged cells repeat a value
                    nums.append(v)
            if len(nums) < 2:
                break
            sc = SCALE.search(head)
            mult = {"millions": 1e6, "thousands": 1e3, "billions": 1e9}[sc.group(1).lower()] if sc else 1.0
            day = int(m.group(3))
            out = {}
            for y, v in zip(years[:2], nums[:2]):
                try:
                    out[date(y, mon, day).isoformat()] = v * mult
                except ValueError:
                    continue
            if out:
                return out
    return {}


def _exhibit(cik: int, acc: str) -> str | None:
    idx = requests.get(f"https://www.sec.gov/Archives/edgar/data/{cik}/{acc.replace('-', '')}/index.json", headers=sec._ua(), timeout=30)
    if idx.status_code != 200:
        return None
    names = [x["name"] for x in idx.json().get("directory", {}).get("item", []) if x["name"].lower().endswith((".htm", ".html"))
             and "index" not in x["name"].lower()]
    pick = [n for n in names if "press" in n.lower()] or [n for n in names if re.search(r"ex[-_]?99", n.lower())]
    return pick[0] if pick else None


def quarters(t: str) -> pd.Series:
    """Quarterly revenue by quarter end from every 6-K press release (newest filing wins on overlaps)."""
    c = sec.cik(t)
    if not c:
        return pd.Series(dtype=float)
    rec = sec_events._submissions(c)["filings"]["recent"]
    CACHE.mkdir(parents=True, exist_ok=True)
    found: dict[str, float] = {}
    for form, fdate, acc in zip(rec["form"], rec["filingDate"], rec["accessionNumber"]):
        if form != "6-K":
            continue
        p = CACHE / f"{acc}.json"
        if p.exists():
            got = json.loads(p.read_text(encoding="utf-8"))
        else:
            got = {}
            try:
                ex = _exhibit(c, acc)
                if ex:
                    html = requests.get(f"https://www.sec.gov/Archives/edgar/data/{c}/{acc.replace('-', '')}/{ex}", headers=sec._ua(), timeout=40).text
                    got = parse_release(html)
            except Exception as e:
                log.info("6-K %s: %s", acc, e)
                continue  # a failed fetch isn't cached
            p.write_text(json.dumps(got), encoding="utf-8")
        for d, v in got.items():
            found.setdefault(d, v)  # filings are newest first: a later restatement wins
    s = pd.Series({pd.Timestamp(d): v for d, v in found.items()}, dtype=float).sort_index()
    return fix_full_years(s[s > 0])


def fix_full_years(s: pd.Series) -> pd.Series:
    """Year-end releases often lead with the full year. A figure far above the three quarters before it is the
    full year: the fourth quarter is that minus those three; with any of them missing it can't be fixed, so it goes."""
    s = s.copy()
    for d in list(s.index):
        prior = [d - pd.DateOffset(months=k) + pd.offsets.MonthEnd(0) for k in (3, 6, 9)]
        have = [s.get(p) for p in prior]
        known = [v for v in have if v is not None]
        nxt = s.get(d + pd.DateOffset(months=3) + pd.offsets.MonthEnd(0))
        big = (known and s[d] > 1.8 * max(known)) or (not known and nxt is not None and s[d] > 2.5 * nxt)
        if not big:
            continue
        if len(known) == 3 and s[d] - sum(known) > 0:
            s[d] = s[d] - sum(known)
        else:
            s = s.drop(d)
    return s

