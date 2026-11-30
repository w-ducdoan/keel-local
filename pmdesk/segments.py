"""Revenue disclosed by product, business segment, or geography in SEC XBRL filings."""
from __future__ import annotations

import json
import re
import time
from collections import defaultdict
from datetime import date
from decimal import Decimal, InvalidOperation
from html.parser import HTMLParser
from pathlib import Path
from typing import Any
from urllib.parse import quote

import requests

from . import sec

_FORMS = {"10-K", "10-Q", "20-F", "40-F", "10-K/A", "10-Q/A", "20-F/A", "40-F/A"}
_MAX_FILINGS = 8
_CACHE_TTL = 86400
_REVENUE_TAGS = {
    "revenuefromcontractwithcustomerexcludingassessedtax",
    "revenuefromcontractwithcustomerincludingassessedtax",
    "revenuefromcontractswithcustomers",
    "revenues",
    "salesrevenuenet",
    "salesrevenuegoodsnet",
    "salesrevenuegoodsandservicesnet",
    "salesrevenuegoods",
    "salesrevenueservicesnet",
}
_REVENUE_EXCLUSIONS = (
    "cost", "deferred", "remainingperformance", "contractasset", "liability", "receivable",
    "share", "return", "discount", "refund", "backlog", "unearned",
)


class _InlineXbrlParser(HTMLParser):
    """Read inline XBRL contexts and numeric facts without another HTML dependency."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.contexts: dict[str, dict[str, Any]] = {}
        self.facts: list[dict[str, str]] = []
        self._context: dict[str, Any] | None = None
        self._context_capture: tuple[str, str | None, str, list[str]] | None = None
        self._fact: dict[str, str] | None = None
        self._fact_tag: str | None = None
        self._fact_text: list[str] = []
        self._excluded = 0

    @staticmethod
    def _local(tag: str) -> str:
        return tag.rsplit(":", 1)[-1].lower()

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        local = self._local(tag)
        attr = {k.lower(): v or "" for k, v in attrs}
        if local == "context" and attr.get("id"):
            self._context = {"id": attr["id"], "dims": []}
        elif self._context is not None:
            if local in {"startdate", "enddate", "instant"}:
                self._context_capture = ("period", local, local, [])
            elif local == "explicitmember" and attr.get("dimension"):
                self._context_capture = ("dimension", attr["dimension"], local, [])
        if local == "nonfraction":
            self._fact = {
                "name": attr.get("name", ""),
                "contextref": attr.get("contextref", ""),
                "unitref": attr.get("unitref", ""),
                "scale": attr.get("scale", "0"),
                "sign": attr.get("sign", ""),
            }
            self._fact_tag = local
            self._fact_text = []
            self._excluded = 0
        elif local == "exclude" and self._fact is not None:
            self._excluded += 1

    def handle_endtag(self, tag: str) -> None:
        local = self._local(tag)
        if self._context_capture and local == self._context_capture[2]:
            kind, key, _, pieces = self._context_capture
            value = "".join(pieces).strip()
            if self._context is not None:
                if kind == "period":
                    self._context[key or ""] = value
                else:
                    self._context["dims"].append((key or "", value))
            self._context_capture = None
        if local == "exclude" and self._excluded:
            self._excluded -= 1
        if self._fact is not None and local == self._fact_tag:
            self._fact["text"] = "".join(self._fact_text).strip()
            self.facts.append(self._fact)
            self._fact = None
            self._fact_tag = None
            self._fact_text = []
        if local == "context" and self._context is not None:
            self.contexts[self._context["id"]] = self._context
            self._context = None

    def handle_data(self, data: str) -> None:
        if self._context_capture:
            self._context_capture[3].append(data)
        if self._fact is not None and not self._excluded:
            self._fact_text.append(data)

    def handle_startendtag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        self.handle_starttag(tag, attrs)
        self.handle_endtag(tag)


def _parse_document(document: str) -> tuple[dict[str, dict[str, Any]], list[dict[str, str]]]:
    parser = _InlineXbrlParser()
    parser.feed(document)
    parser.close()
    return parser.contexts, parser.facts


def _member_label(qname: str) -> str:
    local = qname.rsplit(":", 1)[-1]
    local = re.sub(r"Member$", "", local)
    local = local.replace("_", " ").replace("-", " ")
    local = re.sub(r"([A-Z]+)([A-Z][a-z])", r"\1 \2", local)
    local = re.sub(r"([a-z0-9])([A-Z])", r"\1 \2", local)
    label = re.sub(r"\s+", " ", local).strip()
    label = re.sub(r"\bI (Phone|Pad)\b", lambda match: "i" + match.group(1), label)
    return label or qname


def _axis_group(qname: str) -> str | None:
    axis = qname.rsplit(":", 1)[-1].lower()
    if any(s in axis for s in ("product", "service")):
        return "Product and service"
    if any(s in axis for s in ("geograph", "region", "country", "territor", "market", "location")):
        return "Geography"
    if any(s in axis for s in ("businesssegment", "operatingsegment", "reportablesegment", "segmentaxis")):
        return "Business segment"
    return None


def _revenue_priority(qname: str) -> int | None:
    local = qname.rsplit(":", 1)[-1].lower()
    if any(exclusion in local for exclusion in _REVENUE_EXCLUSIONS):
        return None
    if local in _REVENUE_TAGS:
        return 0
    if "revenue" in local:
        return 1
    if "salesrevenue" in local or local.endswith("sales"):
        return 2
    return None


def _number(fact: dict[str, str]) -> float | None:
    raw = fact.get("text", "").strip().replace("\u2212", "-")
    if not raw or raw in {"-", "—", "–"}:
        return None
    negative = raw.startswith("(") and raw.endswith(")")
    raw = raw.strip("() ").replace(",", "").replace("\u00a0", "")
    cleaned = re.sub(r"[^0-9eE.+-]", "", raw)
    if not cleaned:
        return None
    try:
        value = Decimal(cleaned)
        value *= Decimal(10) ** int(fact.get("scale", "0") or 0)
    except (InvalidOperation, ValueError, OverflowError):
        return None
    if fact.get("sign") == "-" or negative:
        value = -abs(value)
    try:
        return float(value)
    except (OverflowError, ValueError):
        return None


def _raw_records(contexts: dict[str, dict[str, Any]], facts: list[dict[str, str]], filed: str, form: str) -> list[dict[str, Any]]:
    records = []
    for fact in facts:
        priority = _revenue_priority(fact.get("name", ""))
        context = contexts.get(fact.get("contextref", ""))
        value = _number(fact)
        if priority is None or not context or value is None:
            continue
        start, end = context.get("startdate"), context.get("enddate")
        if not start or not end:
            continue
        try:
            duration = (date.fromisoformat(end) - date.fromisoformat(start)).days
        except ValueError:
            continue
        if duration < 70 or duration > 380:
            continue
        dims = [(axis, member, _axis_group(axis)) for axis, member in context.get("dims", [])]
        dims = [(axis, member, group) for axis, member, group in dims if group]
        groups = {group for _, _, group in dims}
        if len(dims) != 1 or len(groups) != 1:
            continue  # Avoid double-counting intersections such as product x geography.
        axis, member, group = dims[0]
        records.append({
            "group": group, "axis": axis, "member": member, "label": _member_label(member),
            "name": fact.get("name", ""), "priority": priority, "unit": fact.get("unitref", ""),
            "start": start, "end": end, "duration": duration, "value": value, "filed": filed, "form": form,
        })
    return records


def _normalize(records: list[dict[str, Any]]) -> tuple[dict[str, list[dict[str, Any]]], dict[str, list[str]]]:
    # The same fact can be repeated in a statement and a note. Keep the strongest revenue tag,
    # then the latest filing, for each dimension and period.
    best: dict[tuple[str, str, str, str, str, str], dict[str, Any]] = {}
    for record in records:
        key = (record["group"], record["axis"], record["member"], record["unit"], record["start"], record["end"])
        old = best.get(key)
        if old is None or (record["priority"], record["filed"]) < (old["priority"], old["filed"]):
            best[key] = record

    row_map: dict[tuple[str, str, str, str], dict[str, Any]] = {}
    for (group, axis, member, unit, _, _), record in best.items():
        key = (group, axis, member, unit)
        row_map.setdefault(key, {"label": record["label"], "axis": axis, "unit": unit, "tag": record["name"], "A": {}, "Q": {}, "_periods": []})
        row_map[key]["_periods"].append(record)

    periods = {"A": set(), "Q": set()}
    for row in row_map.values():
        items = row.pop("_periods")
        by_start: dict[str, list[dict[str, Any]]] = defaultdict(list)
        first_quarter_by_start: dict[str, float] = {}
        for item in items:
            if item["duration"] >= 330:
                row["A"][item["end"]] = item["value"]
                periods["A"].add(item["end"])
            elif 70 <= item["duration"] <= 110:
                row["Q"][item["end"]] = item["value"]
                periods["Q"].add(item["end"])
                first_quarter_by_start[item["start"]] = item["value"]
            else:
                by_start[item["start"]].append(item)
        # Most 10-Qs tag year-to-date segment revenue. Convert it to a quarter, preserving
        # a directly reported 3-month fact where one is available.
        for start, pieces in by_start.items():
            pieces.sort(key=lambda x: x["end"])
            prior = first_quarter_by_start.get(start, 0.0)
            for item in pieces:
                if item["end"] not in row["Q"]:
                    row["Q"][item["end"]] = item["value"] - prior
                    periods["Q"].add(item["end"])
                prior = item["value"]
        # Derive Q4 only when Q1-Q3 for the same fiscal year are all available.
        for year_end, annual in list(row["A"].items()):
            year_start = next((r["start"] for r in items if r["end"] == year_end and r["duration"] >= 330), None)
            if not year_start or year_end in row["Q"]:
                continue
            quarters = [(e, v) for e, v in row["Q"].items() if year_start < e < year_end]
            if len(quarters) == 3:
                row["Q"][year_end] = annual - sum(v for _, v in quarters)
                periods["Q"].add(year_end)

    tables: dict[str, list[dict[str, Any]]] = {"Product and service": [], "Business segment": [], "Geography": []}
    for (group, _, _, _), row in row_map.items():
        tables[group].append(row)
    for rows in tables.values():
        rows.sort(key=lambda x: (x["label"].casefold(), x["axis"].casefold()))
    return tables, {kind: sorted(values) for kind, values in periods.items()}


def _fetch_filing(cik: int, accession: str, primary: str) -> str:
    acc = accession.replace("-", "")
    path = quote(primary, safe="/._-")
    url = f"https://www.sec.gov/Archives/edgar/data/{cik}/{acc}/{path}"
    response = requests.get(url, headers=sec._ua(), timeout=40)
    time.sleep(0.15)
    response.raise_for_status()
    return response.text


def _cache_path(cik: int) -> Path:
    return sec.CACHE / f"segments_v3_{cik:010d}.json"


def breakdown(ticker: str, fresh: bool = False) -> dict[str, Any]:
    """Extract recent dimensioned revenue facts from a company's SEC filings."""
    ticker = ticker.upper()
    try:
        cik = sec.cik(ticker)
    except sec.NoContact as exc:
        return {"ok": False, "error": str(exc), "needs_contact": True}
    except Exception as exc:
        return {"ok": False, "error": f"SEC company lookup failed: {str(exc)[:160]}"}
    if cik is None:
        return {"ok": False, "error": f"{ticker} has no SEC company identifier."}

    cache = _cache_path(cik)
    if not fresh and cache.exists() and time.time() - cache.stat().st_mtime < _CACHE_TTL:
        try:
            return json.loads(cache.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            pass

    try:
        submissions = sec._get_json(f"https://data.sec.gov/submissions/CIK{cik:010d}.json", f"submissions_{cik:010d}.json", 86400)
    except sec.NoContact as exc:
        return {"ok": False, "error": str(exc), "needs_contact": True}
    except Exception as exc:
        return {"ok": False, "error": f"SEC filing lookup failed: {str(exc)[:160]}"}

    recent = (submissions or {}).get("filings", {}).get("recent", {})
    forms = recent.get("form", [])
    filings = []
    for index, form in enumerate(forms):
        if form not in _FORMS:
            continue
        primary = recent.get("primaryDocument", [])[index]
        if not primary:
            continue
        filings.append({
            "form": form, "filed": recent.get("filingDate", [""])[index],
            "accession": recent.get("accessionNumber", [""])[index], "primary": primary,
        })
        if len(filings) >= _MAX_FILINGS:
            break
    if not filings:
        return {"ok": False, "error": f"No recent 10-K, 10-Q, 20-F or 40-F filings found for {ticker}."}

    records: list[dict[str, Any]] = []
    failures = 0
    for filing in reversed(filings):
        try:
            document = _fetch_filing(cik, filing["accession"], filing["primary"])
            contexts, facts = _parse_document(document)
            records.extend(_raw_records(contexts, facts, filing["filed"], filing["form"]))
        except Exception:
            failures += 1

    tables, periods = _normalize(records)
    for kind, limit in (("A", 5), ("Q", 12)):
        periods[kind] = periods[kind][-limit:]
        for rows in tables.values():
            for row in rows:
                row[kind] = {end: row[kind][end] for end in periods[kind] if end in row[kind]}
    total_rows = sum(len(rows) for rows in tables.values())
    note = ("Revenue is read from tagged filing facts. Product, business-segment, and geographic disclosures differ by company; "
            "missing rows mean the recent filings did not provide usable dimension-tagged revenue. Tables preserve the filing's "
            "dimensions, so category totals can overlap product lines and regional segments can overlap country breakouts; "
            "do not sum across tables.")
    if failures:
        note += f" {failures} filing(s) could not be read; results may be partial."
    if not total_rows:
        note = "No usable dimension-tagged revenue was found in the recent SEC filings. Open the filing to review any untagged segment tables."
        if failures:
            note += f" {failures} filing(s) could not be read."
    result = {
        "ok": True, "ticker": ticker, "cik": cik,
        "entity": (submissions or {}).get("name", ticker),
        "currency": "", "periods": periods, "tables": tables,
        "filings_url": f"https://www.sec.gov/cgi-bin/browse-edgar?action=getcompany&CIK={cik}&type=10-K",
        "note": note,
    }
    try:
        cache.parent.mkdir(parents=True, exist_ok=True)
        cache.write_text(json.dumps(result), encoding="utf-8")
    except OSError:
        pass
    return result
