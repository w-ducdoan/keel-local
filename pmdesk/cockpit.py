"""Position cockpit: the thesis on one screen. Reads the coverage folder's thesis (read-only) and pulls out
the Bear / Base / Bull values, the KPIs to watch and the thesis killers with their current status.

Theses are written by hand in a few styles, so every parser is tolerant: a table, a numbered list or
headings like "### Bear Case - $115-$130 Target, 25% Probability" all work, and anything it can't read
is shown as "not found" with a link to the file rather than guessed.
"""
from __future__ import annotations

import re
from datetime import datetime
from pathlib import Path
from typing import Any

from .hq import clean, parse_tables
from .security import coverage

_cache: dict[str, tuple[float, dict[str, Any]]] = {}
_wb_cache: dict[str, tuple[float, dict[str, Any] | None]] = {}
_EXPORT_KEYS = {"bear value": "bear", "base value": "base", "bull value": "bull", "weighted value": "weighted"}


def _sync_map(hq: Path) -> dict[str, Any]:
    """the research folder's scripts/scenario_sync_map.json (blueprint 10D): cell map plus pending / skip / na status."""
    p = hq / "scripts" / "scenario_sync_map.json"
    try:
        import json
        return json.loads(p.read_text(encoding="utf-8"))
    except Exception:
        return {}


def _workbook_values(path: str, ticker: str, smap: dict[str, Any]) -> dict[str, Any] | None:
    """Bear / Base / Bull / weighted from the workbook's SCENARIO_EXPORT block, else the sync map's cells.
    Read-only, cached by file time. None when the workbook gives no machine-readable values."""
    mt = Path(path).stat().st_mtime
    hit = _wb_cache.get(path)
    if hit and hit[0] == mt:
        return hit[1]
    vals: dict[str, Any] | None = None
    try:
        from openpyxl import load_workbook
        wb = load_workbook(path, data_only=True)
        dn = wb.defined_names.get("SCENARIO_EXPORT") if hasattr(wb.defined_names, "get") else None
        if dn is not None:
            vals = {}
            for sheet, ref in dn.destinations:
                for row in wb[sheet][ref]:
                    cells = [c.value for c in row]
                    label = re.sub(r"\s*\(.*?\)", "", cells[0]).strip().lower() if isinstance(cells[0], str) else ""
                    if len(cells) >= 2 and label in _EXPORT_KEYS:  # units in brackets are ignored
                        vals[_EXPORT_KEYS[label]] = cells[1]
        elif ticker in smap and smap[ticker].get("status") not in ("skip", "na", "pending"):
            m = smap[ticker]

            def cell(ref: str | None) -> Any:
                if not ref:
                    return None
                sh, addr = ref.split("!", 1) if "!" in ref else ("Scenarios", ref)
                return wb[sh][addr].value
            vals = {k: cell(m.get(k)) for k in ("bear", "base", "bull", "weighted")}
        if vals and not all(isinstance(vals.get(k), (int, float)) for k in ("bear", "base", "bull")):
            vals = None
    except Exception:
        vals = None
    _wb_cache[path] = (mt, vals)
    return vals
MONEY = re.compile(r"\$\s?([\d,]+(?:\.\d+)?)")
PCT = re.compile(r"(\d{1,3}(?:\.\d+)?)\s?%")


def _sections(text: str) -> list[tuple[str, int, list[str]]]:
    """(heading, level, body lines) for every markdown heading."""
    out: list[tuple[str, int, list[str]]] = []
    cur: tuple[str, int, list[str]] | None = None
    for line in text.splitlines():
        m = re.match(r"^(#{1,4})\s+(.*)", line)
        if m:
            cur = (clean(m.group(2)), len(m.group(1)), [])
            out.append(cur)
        elif cur:
            cur[2].append(line)
    return out


def _find(secs: list[tuple[str, int, list[str]]], pattern: str) -> tuple[str, int, list[str], int] | None:
    """Last matching section (theses keep the newest version lower down), with its sub-sections folded in."""
    hit = None
    for i, (h, lvl, body) in enumerate(secs):
        if re.search(pattern, h, re.I):
            hit = i
    if hit is None:
        return None
    h, lvl, body = secs[hit]
    lines = list(body)
    for h2, lvl2, body2 in secs[hit + 1:]:
        if lvl2 <= lvl:
            break
        lines += [f"{'#' * lvl2} {h2}"] + body2
    return h, lvl, lines, hit


def _status(text: str) -> str:
    t = text.lower()
    if re.search(r"\bnot (yet )?triggered\b|\bintact\b|\bpass\b|\bnone of\b", t):
        return "ok"
    if re.search(r"\bamber\b|\bwatch\b|\bapproaching\b|\bunconfirmed\b|\bbent\b", t):
        return "watch"
    if re.search(r"\b(triggered|fired|tripped)\b", t):  # explicit status words only, not "if X fails"
        return "hit"
    return "unknown"


def _scenarios(sec: tuple[str, int, list[str], int] | None) -> tuple[list[dict[str, Any]], float | None]:
    if not sec:
        return [], None
    _, _, lines, _ = sec
    cases: dict[str, dict[str, Any]] = {}
    weighted = None
    for t in parse_tables(lines):
        hdr = [h.lower() for h in t["header"]]
        pcol = next((i for i, h in enumerate(hdr) if "prob" in h), None)
        vcol = next((i for i, h in enumerate(hdr) if re.search(r"value|target|price", h)), None)
        for raw in t["rows"]:
            name = clean(raw[0]).lower()
            case = next((c for c in ("bear", "base", "bull") if c in name), None)
            cells = [clean(c) for c in raw]
            vtxt = cells[vcol] if vcol is not None and vcol < len(cells) else " ".join(cells[1:])
            mv = MONEY.search(vtxt)
            if "weighted" in name and mv:
                weighted = float(mv.group(1).replace(",", ""))
                continue
            if not case or not mv:
                continue
            ptxt = cells[pcol] if pcol is not None and pcol < len(cells) else ""
            mp = PCT.search(ptxt)
            cases[case] = {"case": case, "value": float(mv.group(1).replace(",", "")),
                           "prob": float(mp.group(1)) / 100 if mp else None, "text": " | ".join(cells[1:])[:300]}
    if not cases:  # paragraph style: "**Bull (25%): $1,242.**" or "**Bull case - 25% probability / ~$230 target**"
        for line in lines:
            if line.startswith("#") or line.lstrip().startswith("|"):
                continue
            c = clean(line)
            m = re.match(r"^(Bear|Base|Bull)\b(.{0,140})", c, re.I)
            if not m:
                continue
            mv, mp = MONEY.search(m.group(2)), PCT.search(m.group(2))
            if mv and m.group(1).lower() not in cases:
                cases[m.group(1).lower()] = {"case": m.group(1).lower(), "value": float(mv.group(1).replace(",", "")),
                                             "prob": float(mp.group(1)) / 100 if mp else None, "text": c[:300]}
    if not cases:  # heading style: "### Bear Case - $115-$130 Target, 25% Probability"
        for line in lines:
            m = re.match(r"^#{2,4}\s+(Bear|Base|Bull)\b(.*)", clean(line) if not line.startswith("#") else line, re.I)
            if not m:
                continue
            vals = [float(x.replace(",", "")) for x in MONEY.findall(m.group(2))]
            mp = PCT.search(m.group(2))
            if vals:
                cases[m.group(1).lower()] = {"case": m.group(1).lower(), "value": sum(vals) / len(vals),
                                             "prob": float(mp.group(1)) / 100 if mp else None, "text": clean(m.group(2))[:300]}
    if weighted is None:
        m = re.search(r"(?:probability-)?weighted (?:value|target)[^$]{0,40}\$([\d,]+(?:\.\d+)?)", "\n".join(lines), re.I)
        if m:
            weighted = float(m.group(1).replace(",", ""))
    if weighted is None and cases and all(c.get("prob") for c in cases.values()):
        weighted = sum(c["value"] * c["prob"] for c in cases.values())
    order = {"bear": 0, "base": 1, "bull": 2}
    return sorted(cases.values(), key=lambda c: order[c["case"]]), weighted


LOGVAL = re.compile(r"\b(bear|base|bull|weighted)\b(?:\s+(?:case|value))?\s*[:=]?\s*~?\$([\d,]+(?:\.\d+)?)", re.I)


def _model_log(text: str) -> tuple[str, dict[str, float]] | None:
    """Newest dated note line ("- 2026-11-17: ... weighted $65.0, base $61.6, bear $31.9, bull $104.9") that carries
    at least the bear and base values. Model refreshes are logged this way after the scenario table was written,
    so a table left un-updated would otherwise keep feeding old values to the tripwires."""
    best = None
    for line in text.splitlines():
        m = re.match(r"^\s*[-*]\s+(\d{4}-\d{2}-\d{2})\b(.*)", line)
        if not m:
            continue
        vals: dict[str, float] = {}
        for k, v in LOGVAL.findall(m.group(2)):
            vals.setdefault(k.lower(), float(v.replace(",", "")))
        if "bear" in vals and "base" in vals and (best is None or m.group(1) >= best[0]):
            best = (m.group(1), vals)
    return best


def _killers(sec: tuple[str, int, list[str], int] | None) -> list[dict[str, Any]]:
    if not sec:
        return []
    _, _, lines, _ = sec
    out = []
    tables = parse_tables(lines)
    if tables:
        t = tables[0]
        for raw in t["rows"]:
            cells = [clean(c) for c in raw]
            text = cells[0]
            rest = " ".join(cells[1:])
            out.append({"text": text, "detail": rest[:300], "status": _status(rest + " " + text)})
        return out
    for line in lines:
        m = re.match(r"^\s*(?:\d+[.)]|[-*])\s+(.*)", line)
        if m:
            text = clean(m.group(1))
            out.append({"text": text[:400], "detail": "", "status": _status(text)})
    return out


def _kpis(sec: tuple[str, int, list[str], int] | None) -> dict[str, Any] | None:
    if not sec:
        return None
    tables = parse_tables(sec[2])
    if not tables:
        return None
    t = tables[0]
    hdr = t["header"]
    scol = next((i for i, h in enumerate(hdr) if re.search(r"status|read|signal", h, re.I)), None)
    rows = []
    for raw in t["rows"][:14]:
        cells = [clean(c)[:220] for c in raw]
        st = _status(cells[scol]) if scol is not None and scol < len(cells) else "unknown"
        rows.append({"cells": cells, "status": st})
    return {"header": hdr, "rows": rows, "status_col": scol}


def _thesis_file(folder: Path) -> Path | None:
    t = folder / "thesis.md"
    if t.exists():
        return t
    memos = sorted(folder.glob("*memo*.md"), key=lambda p: p.stat().st_mtime, reverse=True)
    return memos[0] if memos else None


def load(hq: Path, ticker: str) -> dict[str, Any]:
    cov = coverage(hq, ticker)
    if not cov:
        return {"ok": False, "covered": False,
                "error": "Not in coverage. New names start at Gate 0 (the research folder/workflows/underwriting-process.md)."}
    folder = Path(cov["folder"])
    f = _thesis_file(folder)
    models = sorted((p for p in (folder / "model-notes").glob("*Model*.xlsx") if not p.name.startswith("~$")),
                    key=lambda p: p.stat().st_mtime, reverse=True) if (folder / "model-notes").exists() else []
    model = ({"path": str(models[0]), "name": models[0].name,
              "modified": datetime.fromtimestamp(models[0].stat().st_mtime).strftime("%Y-%m-%d"),
              "open_in_excel": any((folder / "model-notes" / ("~$" + m.name)).exists() for m in models[:1])} if models else None)
    if not f:
        return {"ok": False, "covered": True, "bucket": cov["bucket"], "model": model,
                "error": "Coverage folder has no thesis.md or memo yet."}
    smap = _sync_map(hq)
    status = smap.get(ticker.upper(), {}).get("status")
    if status == "na":
        return {"ok": True, "covered": True, "bucket": cov["bucket"], "path": str(f), "file": f.name, "title": f.stem,
                "scenarios": [], "weighted": None, "model": model, "scenario_stale": None,
                "scenario_source": "not applicable: " + smap[ticker.upper()].get("reason", ""), "scenario_as_of": None,
                "kpis": None, "killers": []}
    wbv = _workbook_values(model["path"], ticker.upper(), smap) if model and status not in ("skip", "pending") else None
    key, mt = str(f), f.stat().st_mtime
    hit = _cache.get(key)
    if hit and hit[0] == mt:
        return {**hit[1], "model": model, "scenario_stale": _stale(hit[1], model, wbv, ticker)}
    text = f.read_text(encoding="utf-8")
    secs = _sections(text)
    title = next((h for h, lvl, _ in secs if lvl == 1), f.stem)
    m = re.search(r"(?m)^last_updated:\s*(\S+)", text)
    # Precedence: the dated "Current Scenarios (as of YYYY-MM-DD)" table (the standing rule, model-update-protocol
    # step 10), else the newest dated model-log line, else the last undated bear/base/bull section. A log line newer
    # than the dated table wins, since it means the table was not updated.
    cur = _find(secs, r"current scenarios.*as of\s*\d{4}-\d{2}-\d{2}")
    if cur:  # the dated table only: a nested sub-section (e.g. "### Previous scenario table (superseded)") is history
        cut = next((i for i, ln in enumerate(cur[2]) if ln.lstrip().startswith("#")), len(cur[2]))
        cur = (cur[0], cur[1], cur[2][:cut], cur[3])
    cur_day = re.search(r"\d{4}-\d{2}-\d{2}", cur[0]).group(0) if cur else None
    scen, weighted, scen_source, as_of = [], None, "scenario table", None
    if cur:
        scen, weighted = _scenarios(cur)
        scen_source, as_of = "current scenarios", cur_day
    if not scen:
        scen, weighted = _scenarios(_find(secs, r"^(?!.*superseded)(?:(?=.*\bbear\b)(?=.*\bbase\b)(?=.*\bbull\b)|.*recommendation with bull)"))
        scen_source, as_of = "scenario table (undated)", None
    logged = _model_log(text)
    if logged and (as_of is None or logged[0] > as_of):
        day, vals = logged
        probs = {s["case"]: s.get("prob") for s in scen}
        scen = [{"case": c, "value": vals[c], "prob": probs.get(c), "text": f"Model log {day}"}
                for c in ("bear", "base", "bull") if c in vals]
        weighted = vals.get("weighted")
        if weighted is None and scen and all(s.get("prob") for s in scen):
            weighted = sum(s["value"] * s["prob"] for s in scen)
        scen_source, as_of = "model log", day
    out = {
        "ok": True, "covered": True, "bucket": cov["bucket"], "path": str(f), "file": f.name, "title": title,
        "updated": m.group(1).strip("'\"") if m else datetime.fromtimestamp(mt).strftime("%Y-%m-%d"),
        "scenarios": scen, "weighted": weighted, "scenario_source": scen_source, "scenario_as_of": as_of,
        "kpis": _kpis(_find(secs, r"\bKPI")),
        "killers": _killers(_find(secs, r"thesis killers")),
    }
    _cache[key] = (mt, out)
    return {**out, "model": model, "scenario_stale": _stale(out, model, wbv, ticker)}


def _stale(out: dict[str, Any], model: dict[str, Any] | None, wbv: dict[str, Any] | None = None,
           ticker: str = "") -> str | None:
    """Why the scenario values may be out of date, or None. Only names with a workbook can be checked.
    Besides the date test, the thesis values are compared with the workbook's own (blueprint 10D)."""
    if not model or not out.get("scenarios"):
        return None
    as_of = out.get("scenario_as_of")
    if not as_of:
        return (f"scenario values are undated; model saved {model['modified']}. Add a 'Current Scenarios (as of date)' "
                "table to the thesis (model-update-protocol step 10).")
    if model["modified"] > as_of:
        return f"scenario values are from {as_of} but the model was saved {model['modified']}. Update the thesis table."
    if wbv:
        tab = {s["case"]: s.get("value") for s in out.get("scenarios", [])}
        diffs = [f"{k} ${tab[k]:,.2f} vs ${wbv[k]:,.2f}" for k in ("bear", "base", "bull")
                 if isinstance(tab.get(k), (int, float)) and abs(tab[k] - wbv[k]) > max(0.06, 0.002 * abs(wbv[k]))]
        if diffs:
            return ("thesis table differs from the workbook (" + "; ".join(diffs) + "). Run scripts/scenario_sync.py "
                    f"--ticker {ticker.upper()} --write (blueprint 10D).")
    return None
