/* GPC: technical chart for one security. Candles at any bar size (1 minute to weekly), volume and indicators
   (moving averages, session VWAP, Bollinger, RSI, MACD). Scroll to zoom, drag to pan, double-click the price
   axis to reset it. Data: /api/ohlc (pmdesk/technicals.py). Drawing: TradingView Lightweight Charts, vendored
   in web/vendor (Apache-2.0). GIP opens the same chart on 1-minute bars. */
"use strict";

const GPC_IV = [["1m", "1m"], ["5m", "5m"], ["15m", "15m"], ["30m", "30m"], ["1h", "1H"], ["1d", "D"], ["1wk", "W"]];
const GPC_INTRA = new Set(["1m", "5m", "15m", "30m", "1h"]);
// Bars in view when a chart opens: about a session of 1m, a week of 5m, a year of dailies, five years of weeklies.
const GPC_VIEW = { "1m": 390, "5m": 390, "15m": 260, "30m": 270, "1h": 450, "1d": 252, "1wk": 260 };
// key, button, tooltip, on by default
const GPC_IND = [
  ["vol", "VOL", "Volume with its 20-bar average", true],
  ["vwap", "VWAP", "Session VWAP, resets each day (intraday bars only)", true],
  ["ema9", "EMA9", "9-bar exponential moving average", false],
  ["ema21", "EMA21", "21-bar exponential moving average", false],
  ["sma20", "SMA20", "20-bar simple moving average", false],
  ["sma50", "SMA50", "50-bar simple moving average", true],
  ["sma200", "SMA200", "200-bar simple moving average", true],
  ["bb", "BB", "Bollinger bands: 20-bar average ± 2 standard deviations", false],
  ["rsi", "RSI", "RSI 14 (Wilder), 70/30 lines", false],
  ["macd", "MACD", "MACD 12/26/9: line, signal and histogram", false],
];
const GPC_COL = { vwap: "#ffa028", ema9: "#4fd1c5", ema21: "#c9a0ff", sma20: "#d4d4d4", sma50: "#4da3ff", sma200: "#f472b6",
  bb: "#7a7a7a", rsi: "#ffa028", macd: "#4da3ff", macd_signal: "#ffa028", up: "#2fd67b", dn: "#ff4d4d" };
const GPC_DATA = {};  // "SYM|iv|ext" -> {t, d}
const GPC_LIVE = new Set();  // mounted charts, so detached ones get freed

const gpcInd = () => new Set((lsGet("gpc:ind") ?? GPC_IND.filter((x) => x[3]).map((x) => x[0]).join(",")).split(",").filter(Boolean));

async function gpcGet(sym, iv, ext, fresh = false) {
  const k = `${sym}|${iv}|${ext ? 1 : 0}`, hit = GPC_DATA[k];
  if (!fresh && hit && Date.now() - hit.t < (GPC_INTRA.has(iv) ? 30e3 : 600e3)) return hit.d;
  const r = await fetch(`/api/ohlc?symbol=${encodeURIComponent(sym)}&interval=${iv}&prepost=${ext ? "true" : "false"}`);
  if (!r.ok) throw new Error("ohlc " + r.status);
  const d = await r.json();
  if ((d.bars || []).length) GPC_DATA[k] = { t: Date.now(), d };
  return d;
}

/** Chart placeholder for a security window. iv = bar size to open on (else the last one used). */
function gpcSlot(sym, iv = null) {
  iv = iv || lsGet("gpc:iv") || "1d";
  const ind = gpcInd(), ext = lsGet("gpc:ext") === "1";
  const ivb = GPC_IV.map(([k, l]) => `<button data-iv="${k}" class="${k === iv ? "on" : ""}">${l}</button>`).join("");
  const indb = GPC_IND.map(([k, l, tip]) => `<button data-ind="${k}" title="${esc(tip)}" class="${ind.has(k) ? "on" : ""}">${l}</button>`).join("");
  return `<div class="gpc" data-sym="${esc(sym)}" data-iv="${iv}" data-ext="${ext ? 1 : 0}">
    <div class="rbar gpcbar">${ivb}<i class="gpcsep"></i><button data-ext title="Include pre-market and after-hours bars (intraday only)" class="${ext ? "on" : ""}">EXT</button><i class="gpcsep"></i>${indb}<span class="chg"></span></div>
    <div class="gpcplot"><div class="gpcleg"></div><span class="dim gpcmsg">loading...</span></div>
    <div class="cnote"></div></div>`;
}

/** Wire every GPC placeholder under root and draw it. */
function gpcMount(root) {
  root.querySelectorAll(".gpc:not([data-on])").forEach((el) => {
    el.dataset.on = "1";
    el.querySelector(".gpcbar").onclick = (e) => {
      const b = e.target.closest("button");
      if (!b) return;
      if (b.dataset.iv) {
        el.dataset.iv = b.dataset.iv; lsSet("gpc:iv", b.dataset.iv);
        el.querySelectorAll("[data-iv]").forEach((x) => x.classList.toggle("on", x === b));
        gpcDraw(el);
      } else if (b.hasAttribute("data-ext")) {
        const on = el.dataset.ext !== "1";
        el.dataset.ext = on ? "1" : "0"; lsSet("gpc:ext", on ? "1" : "0"); b.classList.toggle("on", on);
        gpcDraw(el);
      } else if (b.dataset.ind) {
        const s = gpcInd();
        s.has(b.dataset.ind) ? s.delete(b.dataset.ind) : s.add(b.dataset.ind);
        lsSet("gpc:ind", [...s].join(",")); b.classList.toggle("on", s.has(b.dataset.ind));
        gpcDraw(el, true);
      }
    };
    gpcDraw(el);
    // Intraday bars refresh every 30 seconds while the chart is on screen.
    const timer = setInterval(() => {
      if (!el.isConnected) return clearInterval(timer);
      if (GPC_INTRA.has(el.dataset.iv) && !document.hidden) gpcRefresh(el);
    }, 30e3);
  });
}

async function gpcDraw(el, keepView = false) {
  const sym = el.dataset.sym, iv = el.dataset.iv, ext = el.dataset.ext === "1" && GPC_INTRA.has(iv);
  const plot = el.querySelector(".gpcplot"), seq = (el._seq = (el._seq || 0) + 1);
  const view = keepView && el._gpc ? el._gpc.chart.timeScale().getVisibleLogicalRange() : null;
  el.querySelector("[data-ext]").disabled = !GPC_INTRA.has(iv);
  let d;
  try {
    if (!GPC_DATA[`${sym}|${iv}|${ext ? 1 : 0}`]) gpcMsg(el, "loading...");
    d = await gpcGet(sym, iv, ext);
  } catch (e) { d = { bars: [], note: "Data source failed: " + e.message }; }
  if (seq !== el._seq || !el.isConnected) return;  // a newer click won, or the window moved on
  for (const g of GPC_LIVE) if (!g.el.isConnected) { g.chart.remove(); GPC_LIVE.delete(g); }
  if (el._gpc) { el._gpc.chart.remove(); GPC_LIVE.delete(el._gpc); el._gpc = null; }
  el.querySelector(".cnote").textContent = d.note || "";
  if ((d.bars || []).length < 2) { gpcMsg(el, d.note || "No bars."); el.querySelector(".chg").textContent = ""; return; }
  gpcMsg(el, "");
  const g = gpcBuild(el, plot, d, gpcInd());
  el._gpc = g; GPC_LIVE.add(g);
  const nb = d.bars.length, ts = g.chart.timeScale();
  if (view) ts.setVisibleLogicalRange(view);
  else ts.setVisibleLogicalRange({ from: Math.max(0, nb - GPC_VIEW[iv]), to: nb + 2 });
  gpcSummary(el, d);
}

function gpcMsg(el, msg) {
  const m = el.querySelector(".gpcmsg");
  if (m) { m.textContent = msg; m.hidden = !msg; }
}

/** Build the chart. Returns {el, chart, feeds}: feeds re-apply fresh data to every series without rebuilding. */
function gpcBuild(el, plot, d, ind) {
  const LC = LightweightCharts, intra = !!d.intraday;
  const lower = ["rsi", "macd"].filter((k) => ind.has(k));
  plot.style.height = 400 + 100 * lower.length + "px";
  const chart = LC.createChart(plot, {
    autoSize: true,
    layout: { background: { color: "#000" }, textColor: "#8a8a8a", fontSize: 10, fontFamily: "Consolas, 'IBM Plex Mono', monospace",
      panes: { separatorColor: "#262626", separatorHoverColor: "#333" } },
    grid: { vertLines: { color: "#111" }, horzLines: { color: "#111" } },
    rightPriceScale: { borderColor: "#262626", scaleMargins: { top: 0.06, bottom: ind.has("vol") ? 0.24 : 0.06 } },
    timeScale: { borderColor: "#262626", timeVisible: intra, secondsVisible: false, rightOffset: 2 },
    crosshair: { mode: LC.CrosshairMode.Normal },
  });
  const feeds = [], legend = [];
  // One point per bar; a bar with no value (warm-up, zero-volume pre-market VWAP) is a gap, not a line across it.
  // The library joins across blank points, so a gap point is drawn transparent at the NEXT real value
  // (the last one at the very end): it still counts toward the price scale, so it must sit where the line resumes.
  const pts = (key) => (d2) => {
    const rows = d2.ind[key] || [], m = new Map(rows), out = new Array(d2.bars.length);
    let next = rows.length ? rows.at(-1)[1] : 0;
    for (let i = d2.bars.length - 1; i >= 0; i--) {
      const t = d2.bars[i][0];
      if (m.has(t)) { next = m.get(t); out[i] = { time: t, value: next }; } else out[i] = { time: t, value: next, color: "transparent" };
    }
    return out;
  };
  const add = (type, opts, pane, feed) => {
    const s = chart.addSeries(type, opts, pane);
    s.setData(feed(d)); feeds.push((d2) => s.setData(feed(d2)));
    return s;
  };
  const line = (key, color, pane = 0, extra = {}, label = null) => {
    const s = add(LC.LineSeries, { color, lineWidth: 1, priceLineVisible: false, lastValueVisible: false, crosshairMarkerVisible: false, ...extra }, pane, pts(key));
    if (label) legend.push([label, color, s, key]);
    return s;
  };
  const candles = add(LC.CandlestickSeries, { upColor: GPC_COL.up, downColor: GPC_COL.dn, wickUpColor: GPC_COL.up, wickDownColor: GPC_COL.dn,
    borderVisible: false, priceLineColor: "#555" }, 0,
  (d2) => d2.bars.map((b) => ({ time: b[0], open: b[1], high: b[2], low: b[3], close: b[4] })));
  if (ind.has("vol")) {
    add(LC.HistogramSeries, { priceScaleId: "vol", priceFormat: { type: "volume" }, lastValueVisible: false, priceLineVisible: false }, 0,
      (d2) => d2.bars.map((b) => ({ time: b[0], value: b[5], color: b[4] >= b[1] ? "rgba(47,214,123,.35)" : "rgba(255,77,77,.35)" })));
    line("vol_ma20", "#8a8a8a", 0, { priceScaleId: "vol" });
    chart.priceScale("vol").applyOptions({ scaleMargins: { top: 0.8, bottom: 0 } });
  }
  if (ind.has("bb")) {
    line("bb_upper", GPC_COL.bb, 0, {}, "BB");
    line("bb_mid", GPC_COL.bb, 0, { lineStyle: 2 });
    line("bb_lower", GPC_COL.bb, 0);
  }
  for (const k of ["sma200", "sma50", "sma20", "ema21", "ema9"]) if (ind.has(k)) line(k, GPC_COL[k], 0, {}, k.toUpperCase());
  if (ind.has("vwap") && intra) line("vwap", GPC_COL.vwap, 0, { lineWidth: 2 }, "VWAP");
  let pane = 1;
  if (ind.has("rsi")) {
    const s = line("rsi14", GPC_COL.rsi, pane, { lastValueVisible: true }, "RSI");
    for (const p of [70, 30]) s.createPriceLine({ price: p, color: "#444", lineWidth: 1, lineStyle: 2, axisLabelVisible: false });
    pane++;
  }
  if (ind.has("macd")) {
    add(LC.HistogramSeries, { priceLineVisible: false, lastValueVisible: false }, pane,
      (d2) => (d2.ind.macd_hist || []).map(([t, v]) => ({ time: t, value: v, color: v >= 0 ? "rgba(47,214,123,.5)" : "rgba(255,77,77,.5)" })));
    line("macd", GPC_COL.macd, pane, {}, "MACD");
    line("macd_signal", GPC_COL.macd_signal, pane, {}, "SIG");
    pane++;
  }
  // Lower panes (RSI, MACD) a quarter of the price pane each, whatever the window size.
  chart.panes().forEach((pn, i) => pn.setStretchFactor(i ? 1 : 4));
  const g = { el, chart, feeds, d, candles, legend };
  chart.subscribeCrosshairMove((p) => gpcLegend(g, p));
  gpcLegend(g, null);
  return g;
}

/** OHLCV plus indicator values under the cursor (the latest bar when the cursor is off the chart). */
function gpcLegend(g, p) {
  const box = g.el.querySelector(".gpcleg");
  if (!box) return;
  const d = g.d, at = p && p.time != null ? p.time : d.bars.at(-1)[0];
  const i = gpcIndexOf(d.bars, at);
  if (i < 0) return;
  const b = d.bars[i], prev = i > 0 ? d.bars[i - 1][4] : null, chg = prev ? b[4] / prev - 1 : null;
  const val = (key) => { const arr = d.ind[key] || []; const j = gpcIndexOf(arr, at); return j >= 0 ? arr[j][1] : null; };
  const vol = b[5] >= 1e6 ? n(b[5] / 1e6, 2) + "M" : b[5] >= 1e3 ? n(b[5] / 1e3, 1) + "K" : String(b[5]);
  box.innerHTML = `<span class="dim">${esc(gpcFmtT(at, d.intraday))}</span> O <b>${n(b[1])}</b> H <b>${n(b[2])}</b> L <b>${n(b[3])}</b> C <b class="${cls(chg)}">${n(b[4])}</b>
    <span class="${cls(chg)}">${chg == null ? "" : spct(chg)}</span> <span class="dim">V</span> ${vol}
    <br>${g.legend.map(([label, color, , key]) => { const v = val(key); return v == null ? "" : `<span style="color:${color}">${label} ${n(v)}</span>`; }).join(" ")}`;
}

/** Bars and indicator rows are sorted by time: binary search for an exact time. */
function gpcIndexOf(arr, t) {
  let lo = 0, hi = arr.length - 1;
  while (lo <= hi) { const m = (lo + hi) >> 1, x = arr[m][0]; if (x === t) return m; if (x < t) lo = m + 1; else hi = m - 1; }
  return -1;
}

// Times are exchange wall-clock written as UTC, so format in UTC to read back the exchange's own clock.
function gpcFmtT(t, intra) {
  const o = { timeZone: "UTC", month: "short", day: "numeric", year: intra ? undefined : "2-digit" };
  if (intra) Object.assign(o, { hour: "2-digit", minute: "2-digit", hour12: false });
  return new Date(t * 1000).toLocaleString([], o);
}

/** Header: last price and the move from the prior close (prior session's last bar on intraday charts). */
function gpcSummary(el, d) {
  const b = d.bars, last = b.at(-1)[4];
  let prev = b.at(-2)[4];
  if (d.intraday && d.prev_close) prev = d.prev_close;  // official close, from the server
  else if (d.intraday) {
    const day = Math.floor(b.at(-1)[0] / 86400);
    for (let i = b.length - 1; i >= 0; i--) if (Math.floor(b[i][0] / 86400) < day) { prev = b[i][4]; break; }
  }
  const chg = last - prev, c = el.querySelector(".chg");
  c.className = "chg " + cls(chg);
  c.textContent = `${n(last)}  ${chg > 0 ? "+" : ""}${n(chg)} (${spct(last / prev - 1)})  vs prior close`;
}

/** Fresh intraday bars without rebuilding: keeps zoom and follows the right edge if you were looking at it. */
async function gpcRefresh(el) {
  const g = el._gpc;
  if (!g) return;
  const iv = el.dataset.iv, ext = el.dataset.ext === "1";
  let d;
  try { d = await gpcGet(el.dataset.sym, iv, ext, true); } catch { return; }
  if (el._gpc !== g || !el.isConnected || !(d.bars || []).length || el.dataset.iv !== iv) return;
  const ts = g.chart.timeScale(), r = ts.getVisibleLogicalRange(), n0 = g.d.bars.length, added = d.bars.length - n0;
  g.d = d;
  g.feeds.forEach((f) => f(d));
  if (r && added && r.to >= n0 - 1) ts.setVisibleLogicalRange({ from: r.from + added, to: r.to + added });
  gpcLegend(g, null);
  gpcSummary(el, d);
}
