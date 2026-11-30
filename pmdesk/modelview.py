"""MODEL: how a position's model gets to its value, on one screen, with only the critical items highlighted.

Reads the workbook in the ticker's coverage folder (model-notes/*Model*.xlsx), read-only with cached values. The rows
come from the workbook's DRIVER_EXPORT named range (blueprint section 10E: Section | Item | Unit | Bear | Base | Bull |
Comparison | Source), else from the research folder's scripts/driver_export_map.json cell map, the same fallback pattern as
SCENARIO_EXPORT. Failing rows on the workbook's Checks tab (a Pass column reading FALSE) are listed as they are.

Flags are plain rules, no judgment calls: where the value sits (terminal share), how much cushion the price leaves,
where the model departs from guidance or consensus, what the last print did against the model, and model age.
"""
from __future__ import annotations

import json
import re
from datetime import date, datetime
from pathlib import Path
from typing import Any

from .security import coverage

SECTIONS = ("VALUE", "BRIDGE", "DRIVER", "TRACK", "NOTE")
_cache: dict[str, tuple[float, dict[str, Any]]] = {}

# Rule thresholds (shown in the view so the reader knows why something is flagged)
TERMINAL_HEAVY = 0.75      # terminal value share of EV
THIN_CUSHION = 0.10        # base value within 10% of the price
DEEP_BEAR = -0.40          # bear value 40%+ below the price
OFF_CONSENSUS = 0.10       # model vs guidance / consensus gap
TRACK_MISS = 0.05          # last print vs model / estimate gap
RERATING_SHARE = 0.40      # share of the return that comes from a higher exit multiple
STALE_DAYS = 60            # as-of date older than this


def _num(x: Any) -> float | None:
    return float(x) if isinstance(x, (int, float)) and not isinstance(x, bool) else None


def _model_path(hq: Path, t: str) -> tuple[Path | None, dict[str, Any] | None]:
    cov = coverage(hq, t)
    if not cov:
        return None, None
    nd = Path(cov["folder"]) / "model-notes"
    models = sorted((p for p in nd.glob("*Model*.xlsx") if not p.name.startswith("~$")), key=lambda p: p.stat().st_mtime,
                    reverse=True) if nd.exists() else []
    return (models[0] if models else None), cov


# ---------- reading ----------
def _cell(wb: Any, ref: Any) -> Any:
    if ref is None or isinstance(ref, (int, float)):
        return ref
    sh, addr = ref.rsplit("!", 1) if "!" in ref else ("Summary", ref)
    try:
        return wb[sh][addr].value
    except (KeyError, ValueError):
        return None


def rows_from_export(cells: list[list[Any]]) -> list[dict[str, Any]]:
    """DRIVER_EXPORT block rows -> view rows. Columns: Section, Item, Unit, Bear, Base, Bull, Comparison, Source."""
    out = []
    for c in cells:
        c = list(c) + [None] * (8 - len(c))
        sec = str(c[0] or "").strip().upper()
        if sec not in SECTIONS or not c[1]:
            continue
        out.append({"s": sec, "item": str(c[1]).strip(), "unit": str(c[2] or "").strip(), "bear": c[3], "base": c[4],
                    "bull": c[5], "cmp": c[6], "src": c[7]})
    return out


def failing_checks(ws: Any) -> list[dict[str, Any]]:
    """Rows on a Checks tab whose Pass cell reads FALSE: label (first text cell) and the measured value if any."""
    out = []
    for row in ws.iter_rows(values_only=True):
        if not any(v is False for v in row):  # `is`: a difference of 0 must not count as FALSE
            continue
        label = next((v for v in row if isinstance(v, str) and v.strip()), None)
        val = next((v for v in row if _num(v) is not None), None)
        if label:
            out.append({"check": label.strip(), "value": val})
    return out


def read_workbook(path: Path, t: str, dmap: dict[str, Any]) -> dict[str, Any]:
    from openpyxl import load_workbook
    wb = load_workbook(path, data_only=True)
    dn = wb.defined_names.get("DRIVER_EXPORT") if hasattr(wb.defined_names, "get") else None
    source, rows, as_of = None, [], None
    if dn is not None:
        cells = []
        for sheet, ref in dn.destinations:
            cells += [[c.value for c in r] for r in wb[sheet][ref]]
        rows, source = rows_from_export(cells), "DRIVER_EXPORT block"
    elif t in dmap:
        m = dmap[t]
        rows = [{"s": r["s"], "item": r["item"], "unit": r.get("unit", ""), "bear": _cell(wb, r.get("bear")),
                 "base": _cell(wb, r.get("base")), "bull": _cell(wb, r.get("bull")), "cmp": _cell(wb, r.get("cmp")),
                 "src": r.get("src")} for r in m.get("rows", [])]
        as_of = _cell(wb, m.get("as_of"))
        source = "driver_export_map.json (cells checked against their labels by sync_all.py)"
    se = wb.defined_names.get("SCENARIO_EXPORT") if hasattr(wb.defined_names, "get") else None
    if se is not None and as_of is None:
        for sheet, ref in se.destinations:
            for r in wb[sheet][ref]:
                if isinstance(r[0].value, str) and r[0].value.lower().startswith("as-of"):
                    as_of = r[1].value
    checks = failing_checks(wb["Checks"]) if "Checks" in wb.sheetnames else []
    if isinstance(as_of, datetime):
        as_of = as_of.date().isoformat()
    return {"rows": rows, "source": source, "as_of": as_of, "checks": checks}


# ---------- flags (pure, tested) ----------
def _find(rows: list[dict[str, Any]], pat: str, sec: str | None = None) -> dict[str, Any] | None:
    rx = re.compile(pat, re.I)
    return next((r for r in rows if (sec is None or r["s"] == sec) and rx.search(r["item"])), None)


def gap(r: dict[str, Any]) -> float | None:
    """Model vs comparison for DRIVER and TRACK rows: percentage points for % units, else a relative gap."""
    b, c = _num(r.get("base")), _num(r.get("cmp"))
    if r.get("s") not in ("DRIVER", "TRACK") or b is None or c is None:
        return None
    if r.get("unit") == "%":
        return b - c
    return b / c - 1 if c else None


def flags(rows: list[dict[str, Any]], checks: list[dict[str, Any]], as_of: str | None, price: float | None,
          today: date | None = None) -> list[dict[str, Any]]:
    """Critical items, most severe first. level: red (act or recheck now), amber (know it), info."""
    today = today or date.today()
    out: list[dict[str, Any]] = []
    vps = _find(rows, r"^value per share", "VALUE")
    px = price or _num((_find(rows, r"live price", "VALUE") or {}).get("base"))
    if vps and px:
        base, bear = _num(vps.get("base")), _num(vps.get("bear"))
        if base is not None and base / px - 1 < THIN_CUSHION:
            out.append({"level": "red" if base < px else "amber", "what": "Thin cushion",
                        "detail": f"Base value ${base:,.2f} is {base / px - 1:+.0%} vs the ${px:,.2f} price"})
        if bear is not None and bear / px - 1 < DEEP_BEAR:
            out.append({"level": "amber", "what": "Deep bear case", "detail": f"Bear value ${bear:,.2f} is {bear / px - 1:+.0%} vs the price"})
    ts = _find(rows, r"terminal value share", "VALUE")
    if ts and _num(ts.get("base")) is not None and ts["base"] > TERMINAL_HEAVY:
        out.append({"level": "amber", "what": "Value sits in the terminal",
                    "detail": f"{ts['base']:.0%} of enterprise value comes after the forecast years"})
    tm = _find(rows, r"terminal multiple", "VALUE")
    if tm and _num(tm.get("base")) and _num(tm.get("cmp")) and tm["base"] > tm["cmp"]:
        out.append({"level": "info", "what": "Exit multiple above the market's",
                    "detail": f"Model exits at {tm['base']:.1f}x; the price implies {tm['cmp']:.1f}x"})
    mc = _find(rows, r"multiple change", "BRIDGE")
    if mc and _num(mc.get("cmp")) is not None and mc["cmp"] > RERATING_SHARE:
        out.append({"level": "amber", "what": "Return leans on a re-rating",
                    "detail": f"{mc['cmp']:.0%} of the value change comes from a higher exit multiple"})
    for r in rows:
        g = gap(r)
        if g is None:
            continue
        pct = r.get("unit") == "%"
        if r["s"] == "DRIVER" and abs(g) > (0.02 if pct else OFF_CONSENSUS):
            out.append({"level": "amber", "what": "Off consensus" if not pct else "Off the marker",
                        "detail": f"{r['item']}: model {fmt(r['base'], r['unit'])} vs {fmt(r['cmp'], r['unit'])} ({r.get('src') or 'comparison'}), "
                                  + (f"{g * 100:+.1f} pts" if pct else f"{g:+.0%}")})
        if r["s"] == "TRACK" and abs(g) > (0.02 if pct else TRACK_MISS):
            out.append({"level": "red" if g < 0 else "info", "what": "Behind the marker" if g < 0 else "Ahead of the marker",
                        "detail": f"{r['item']}: {fmt(r['base'], r['unit'])} vs {fmt(r['cmp'], r['unit'])} ({r.get('src') or 'comparison'}), "
                                  + (f"{g * 100:+.1f} pts" if pct else f"{g:+.0%}")})
    for c in checks:
        out.append({"level": "amber", "what": "Model check failing", "detail": c["check"]})
    if as_of:
        try:
            age = (today - date.fromisoformat(str(as_of)[:10])).days
            if age > STALE_DAYS:
                out.append({"level": "amber", "what": "Model is old", "detail": f"Values as of {str(as_of)[:10]} ({age} days)"})
        except ValueError:
            pass
    order = {"red": 0, "amber": 1, "info": 2}
    return sorted(out, key=lambda f: order[f["level"]])


def fmt(v: Any, unit: str) -> str:
    x = _num(v)
    if x is None:
        return str(v) if v not in (None, "") else "--"
    return {"$": f"${x:,.2f}", "$M": f"${x:,.0f}M", "%": f"{x * 100:.1f}%", "x": f"{x:.1f}x", "M": f"{x:,.1f}M",
            "GW": f"{x:,.1f} GW", "CHF M": f"CHF {x:,.0f}M", "CHF": f"CHF {x:,.2f}"}.get(unit, f"{x:,.2f}")



# ---------- sync state and the thesis call (blueprint 10D/10E, 2026-11-27) ----------
ACTION_FLAG = re.compile(r"^\*\*Action Flag:\*\*\s*(.+)$", re.M)


def thesis_call(folder: Path) -> str | None:
    """The current call: the thesis's **Action Flag:** line (first one), markdown stripped, cut at the first sentence
    break after the bold call so the view stays short."""
    p = folder / "thesis.md"
    if not p.exists():
        return None
    m = ACTION_FLAG.search(p.read_text(encoding="utf-8"))
    if not m:
        return None
    txt = re.sub(r"[*_`]", "", m.group(1)).strip()
    txt = re.sub(r"\s*Added \d{4}-\d{2}-\d{2} from .*$", "", txt)
    return txt[:400]


def sync_flags(state: dict[str, Any], t: str, mtime: float, today: date | None = None) -> list[dict[str, Any]]:
    """STALE when the workbook was saved after its last good sync (scripts/sync_state.json, written by
    scripts/sync_all.py), or when the last sync stopped. Pure, tested."""
    s = state.get(t) or {}
    out: list[dict[str, Any]] = []
    fail = s.get("last_fail")
    synced = s.get("synced_at")
    if fail and (not synced or str(fail.get("at", "")) > str(synced).replace("T", " ")[:16]):
        out.append({"level": "red", "what": "STALE: last sync stopped",
                    "detail": f"{fail.get('reason', '')} ({fail.get('at', '')}). Fix in Excel, save, then run sync_all.py --ticker {t}"})
    elif not synced:
        out.append({"level": "amber", "what": "STALE: never synced",
                    "detail": f"Run scripts/sync_all.py --ticker {t} once"})
    elif mtime > float(s.get("workbook_mtime") or 0) + 60:
        out.append({"level": "red", "what": "STALE: saved since the last sync",
                    "detail": f"Workbook saved {datetime.fromtimestamp(mtime):%Y-%m-%d %H:%M}, last sync {str(synced)[:16].replace('T', ' ')}. "
                              f"Run scripts/sync_all.py --ticker {t}"})
    return out


# ---------- entry ----------
def load(hq: Path, t: str, price: float | None = None) -> dict[str, Any]:
    t = t.upper()
    path, cov = _model_path(hq, t)
    if not cov:
        return {"ok": False, "error": "Not in coverage, so there is no model to break down."}
    if not path:
        return {"ok": False, "error": "No workbook in this name's model-notes folder yet."}
    mt = path.stat().st_mtime
    hit = _cache.get(str(path))
    if hit and hit[0] == mt:
        data = hit[1]
    else:
        try:
            dmap = json.loads((hq / "scripts" / "driver_export_map.json").read_text(encoding="utf-8"))
        except Exception:
            dmap = {}
        try:
            data = read_workbook(path, t, dmap)
        except Exception as e:
            return {"ok": False, "error": f"Could not read {path.name}: {str(e)[:150]}"}
        _cache[str(path)] = (mt, data)
    open_xl = (path.parent / ("~$" + path.name)).exists()
    if not data["rows"]:
        return {"ok": False, "error": f"{path.name} has no entry in driver_export_map.json yet; run scripts/sync_all.py --ticker " + t + " --init "
                "(blueprint section 10E).", "model": path.name, "checks": data["checks"]}
    try:
        state = json.loads((hq / "scripts" / "sync_state.json").read_text(encoding="utf-8"))
    except Exception:
        state = {}
    rows = [dict(r) for r in data["rows"]]
    call = thesis_call(Path(cov["folder"]))
    if call:
        rows = [r for r in rows if not (r["s"] == "NOTE" and re.match(r"verdict", r["item"], re.I))]
        rows.insert(next((i for i, r in enumerate(rows) if r["s"] == "NOTE"), len(rows)),
                    {"s": "NOTE", "item": "Call (thesis Action Flag)", "unit": "text", "base": call, "src": "thesis.md"})
    sflags = sync_flags(state, t, mt)
    out = {"ok": True, "model": path.name, "modified": datetime.fromtimestamp(mt).strftime("%Y-%m-%d"), "open_in_excel": open_xl,
           "source": data["source"], "as_of": data["as_of"], "price": price, "checks": data["checks"],
           "synced": (state.get(t) or {}).get("synced_at"),
           "flags": sflags + flags(rows, data["checks"], data["as_of"], price)}
    for s in SECTIONS:
        out[s.lower()] = [r for r in rows if r["s"] == s]
    return out
