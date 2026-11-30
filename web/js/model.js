/* MODEL: a position's model on one screen. Critical flags first (plain rules: cushion vs price, terminal share,
   re-rating reliance, gaps to guidance or consensus, the last print, failing checks, model age), then the value
   build-up, the return bridge, the key drivers by case and the tracking rows. Read-only from the workbook's
   DRIVER_EXPORT block (blueprint 10E) or the research folder's driver_export_map.json. */
"use strict";

const MD_UNIT = { "$": (x) => money(x, 2), "$M": (x) => "$" + n(x, 0) + "M", "%": (x) => n(x * 100, 1) + "%", x: (x) => n(x, 1) + "x", M: (x) => n(x, 1) + "M", GW: (x) => n(x, 1) + " GW", "CHF M": (x) => "CHF " + n(x, 0) + "M", CHF: (x) => "CHF " + n(x, 2) };
const mdF = (v, u) => (v == null || v === "" ? "--" : typeof v === "number" ? (MD_UNIT[u] || ((x) => n(x, 2)))(v) : esc(String(v)));
const MD_LEVEL = { red: "var(--neg)", amber: "var(--amber)", info: "#9a9a9a" };

function mdGap(r) {
  if (typeof r.base !== "number" || typeof r.cmp !== "number") return null;
  return r.unit === "%" ? r.base - r.cmp : r.cmp ? r.base / r.cmp - 1 : null;
}

function bodyModel(t) {
  const d = eqGet(t, "model");
  if (!d) return '<div class="loading">Reading the model...</div>';
  if (!d.ok) return `<div class="dim" style="padding:6px">${esc(d.error || "No model.")}</div>`;
  const fl = d.flags || [], val = d.value || [], get = (re) => val.find((r) => re.test(r.item));
  let out = `<div class="small dim" style="margin-bottom:4px">${esc(d.model)} · values as of ${esc(d.as_of || "--")} · saved ${esc(d.modified)} · ${esc(d.source)} · synced ${esc(d.synced ? String(d.synced).slice(0, 16).replace("T", " ") : "never")}${d.open_in_excel ? ' · <span class="amb">open in Excel now: reads the last saved values</span>' : ""}</div>`;

  // Critical flags
  out += `<div class="sec2">CRITICAL <span class="dim">${fl.filter((f) => f.level === "red").length} red · ${fl.filter((f) => f.level === "amber").length} amber</span></div>`
    + (fl.length ? fl.map((f) => `<div class="mdflag" style="border-left-color:${MD_LEVEL[f.level]}"><b style="color:${MD_LEVEL[f.level]}">${esc(f.what)}</b> <span>${esc(f.detail)}</span></div>`).join("")
      : '<div class="dim small">Nothing flagged.</div>');

  // Notes from the workbook (verdict, gate, audit list)
  if ((d.note || []).length) out += `<div class="mdnotes">${d.note.filter((r) => r.base).map((r) => `<div class="small"><span class="dim">${esc(r.item)}:</span> ${esc(String(r.base).replace(/^[A-Za-z ]+:\s*/, ""))}</div>`).join("")}</div>`;

  // Value build-up: price against Bear / Base / Bull, and what the enterprise value is made of
  const vps = get(/^value per share/i), px = d.price || get(/live price/i)?.base;
  if (vps && px) {
    const pts = [["BEAR", vps.bear], ["BASE", vps.base], ["BULL", vps.bull]].filter((p) => typeof p[1] === "number");
    const lo = Math.min(px, ...pts.map((p) => p[1])) * 0.9, hi = Math.max(px, ...pts.map((p) => p[1])) * 1.05, pos = (x) => ((x - lo) / (hi - lo)) * 100;
    out += `<div class="sec2">VALUE VS PRICE</div><div class="mdrange">${pts.map(([k, v]) => `<div class="mdtick" style="left:${pos(v)}%"><span>${k}<br>${money(v, 2)}<br><i class="${v >= px ? "pos" : "neg"}">${spct(v / px - 1, 0)}</i></span></div>`).join("")}
      <div class="mdtick mdpx" style="left:${pos(px)}%"><span>PRICE<br>${money(px, 2)}</span></div></div>`;
  }
  const pvE = get(/pv of explicit/i), pvT = get(/pv of terminal/i), ev = get(/^enterprise value/i);
  if (pvE && pvT && typeof ev?.base === "number" && ev.base > 0) {
    const parts = [["Forecast years", pvE.base, "#4a7ab8"], ["Terminal", pvT.base, "#b8862f"]];
    const other = ev.base - pvE.base - pvT.base;
    if (Math.abs(other) > ev.base * 0.005) parts.push(["Other", other, "#6a6a6a"]);
    out += `<div class="small dim" style="margin-top:6px">Enterprise value ${mdF(ev.base, "$M")}, Base case:</div><div class="mdbar">${parts.map(([l, v, c]) => `<div style="width:${Math.max(0, (v / ev.base) * 100)}%;background:${c}" title="${esc(l)}: ${mdF(v, "$M")}">${esc(l)} ${n((v / ev.base) * 100, 0)}%</div>`).join("")}</div>`;
  }
  const valRows = val.filter((r) => !/^(live price|value per share)/i.test(r.item));
  out += `<table class="mdtbl"><tr><th>VALUE BUILD-UP</th><th class="num">BEAR</th><th class="num">BASE</th><th class="num">BULL</th><th class="num">MARKER</th></tr>
    ${valRows.map((r) => `<tr><td>${esc(r.item)}</td><td class="num dim">${mdF(r.bear, r.unit)}</td><td class="num">${mdF(r.base, r.unit)}</td><td class="num dim">${mdF(r.bull, r.unit)}</td><td class="num dim" title="${esc(r.src || "")}">${r.cmp != null ? mdF(r.cmp, r.unit) : ""}</td></tr>`).join("")}</table>`;

  // Return bridge
  if ((d.bridge || []).length) out += `<table class="mdtbl"><tr><th>WHERE THE RETURN COMES FROM</th><th class="num">BEAR</th><th class="num">BASE</th><th class="num">BULL</th><th class="num">SHARE</th></tr>
    ${d.bridge.map((r) => `<tr><td>${esc(r.item)}</td><td class="num dim">${mdF(r.bear, r.unit)}</td><td class="num">${mdF(r.base, r.unit)}</td><td class="num dim">${mdF(r.bull, r.unit)}</td><td class="num">${typeof r.cmp === "number" ? n(r.cmp * 100, 0) + "%" : ""}</td></tr>`).join("")}</table>`;

  // Drivers and tracking, with the gap to the marker highlighted past the flag thresholds
  const gapCell = (r, lim) => { const g = mdGap(r); if (g == null) return '<td class="num dim">--</td>'; const pct = r.unit === "%", big = Math.abs(g) > (pct ? 0.02 : lim);
    return `<td class="num ${big ? (g < 0 ? "neg" : "amb") : "dim"}">${pct ? (g >= 0 ? "+" : "") + n(g * 100, 1) + " pts" : spct(g, 0)}</td>`; };
  if ((d.driver || []).length) out += `<table class="mdtbl"><tr><th>KEY DRIVERS</th><th class="num">BEAR</th><th class="num">BASE</th><th class="num">BULL</th><th class="num">MARKER</th><th class="num">GAP</th><th>MARKER SOURCE</th></tr>
    ${d.driver.map((r) => `<tr><td>${esc(r.item)}</td><td class="num dim">${mdF(r.bear, r.unit)}</td><td class="num">${mdF(r.base, r.unit)}</td><td class="num dim">${mdF(r.bull, r.unit)}</td><td class="num">${r.cmp != null ? mdF(r.cmp, r.unit) : "--"}</td>${gapCell(r, 0.1)}<td class="small dim">${esc(r.src || "")}</td></tr>`).join("")}</table>`;
  if ((d.track || []).length) out += `<table class="mdtbl"><tr><th>TRACKING</th><th class="num">MODEL / ACTUAL</th><th class="num">MARKER</th><th class="num">GAP</th><th>MARKER SOURCE</th></tr>
    ${d.track.map((r) => `<tr><td>${esc(r.item)}</td><td class="num">${mdF(r.base, r.unit)}</td><td class="num">${mdF(r.cmp, r.unit)}</td>${gapCell(r, 0.05)}<td class="small dim">${esc(r.src || "")}</td></tr>`).join("")}</table>`;

  return out + `<div class="cnote">Flags: base value within 10% of the price, bear 40%+ below it, terminal over 75% of EV, re-rating over 40% of the return, drivers 10% (2 pts for margins) off their marker, tracking 5% off, any FALSE on the Checks tab, values older than 60 days; STALE when the workbook was saved after its last sync_all.py run or the last sync stopped. The Call row is the thesis Action Flag line. Marker = guidance, consensus, a thesis gate or the market-implied level, as the source column says. Read-only; the workbook is the source.</div>`;
}
