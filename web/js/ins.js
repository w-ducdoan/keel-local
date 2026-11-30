/* INS: who is trading the stock. In a security window: company insiders from SEC Form 4 (filed within two business
   days of the trade) and members of Congress (STOCK Act disclosures, up to 45 days late, amounts as ranges). In the
   PORT window: the same across your holdings and watchlist, open-market trades only. */
"use strict";

BOOKFN.INS = "Insider and congressional trades in your names";
let INSB = null, insbBusy = false, insbKey = "";

const insRange = (x) => (x.min != null ? `${dBig(x.min)} to ${dBig(x.max)}` : "--");
const insLag = (d) => (d == null ? "" : `<span class="dim small" title="Days between the trade and its public filing">+${d}d</span>`);
const insKind = (x) => `<span class="${x.kind === "buy" ? "pos" : x.kind === "sell" ? "neg" : "dim"}">${esc(x.kind)}</span>${x.plan ? ' <span class="dtag" title="Sold under a pre-arranged 10b5-1 trading plan">10b5-1</span>' : ""}`;

function insSecBody(t) {
  const d = eqGet(t, "ins");
  if (!d?.ok) return miss(d, "insider transactions");
  const cg = d.congress || {}, y = d.year || {}, sec = d.source === "SEC Form 4";
  const tabs = ["Open market", "All filings", "Roster", "Congress"];
  const tab = tabs.includes(dTab("ins:tab", "Open market")) ? dTab("ins:tab", "Open market") : "Open market";
  let head = `<div class="small" style="margin:3px 0">Last 12 months, open market: <span class="pos">${y.buys ?? 0} buys ${y.buy_value ? dBig(y.buy_value) : ""}</span> · <span class="neg">${y.sells ?? 0} sells ${y.sell_value ? dBig(y.sell_value) : ""}</span>${y.sells ? ` <span class="dim">(${y.plan_sells ?? 0} under 10b5-1 plans)</span>` : ""}${cg.ok ? ` · Congress: ${(cg.trades || []).length} trades` : ""}</div>`;
  if (y.cluster) head += `<div class="small amb" style="margin:2px 0">Cluster buying: ${y.cluster.insiders.length} insiders bought within 30 days of ${esc(y.cluster.start)} (${y.cluster.insiders.map(esc).join(", ")})</div>`;
  if (!sec && d.sec_error) head += `<div class="small dim">SEC read failed (${esc(d.sec_error)}); showing Yahoo's insider table.</div>`;
  let body;
  if (tab === "Congress") {
    body = !cg.ok ? `<div class="dim" style="padding:6px">${esc(cg.error || "No congressional data.")}</div>` : !(cg.trades || []).length ? '<div class="dim" style="padding:6px">No disclosed congressional trades in this stock.</div>'
      : `<table><tr><th>DISCLOSED</th><th>TRADED</th><th>MEMBER</th><th>TYPE</th><th class="num">AMOUNT (RANGE)</th></tr>${cg.trades.map((x) => `<tr><td class="dim">${esc(x.disclosed || "")}</td>
        <td class="dim">${esc(x.date || "")} ${insLag(x.lag)}</td><td>${esc(x.name || "")} <span class="dim small">${esc(x.chamber || "")} (${esc(x.party || "")})</span></td>
        <td>${insKind(x)}</td><td class="num">${insRange(x)}</td></tr>`).join("")}</table>
        <div class="cnote">STOCK Act disclosures via Tip Ranks (Robinhood). Filed up to 45 days after the trade; amounts are the disclosed ranges, not exact figures. Historical information, not a live signal.</div>`;
  } else if (tab === "Roster") {
    body = `<table><tr><th>INSIDER</th><th>ROLE</th><th>LATEST</th><th class="num">DATE</th><th class="num">SHARES HELD</th></tr>
      ${(d.roster || []).map((r) => `<tr><td>${esc(r.name)}</td><td class="small">${esc(r.position || "")}</td><td class="small">${esc(r.latest || "")}</td><td class="num dim">${esc(fmtDate(r.date))}</td><td class="num">${dCnt(r.shares)}</td></tr>`).join("")}</table>`;
  } else {
    const rows = (d.transactions || []).filter((x) => tab === "All filings" || x.kind === "buy" || x.kind === "sell");
    body = chartSlot(t, "des-ins", 120, "1Y") + (rows.length ? `<table><tr><th>TRADE</th>${sec ? "<th>FILED</th>" : ""}<th>INSIDER</th><th>TYPE</th><th class="num">SHARES</th>${sec ? '<th class="num">PRICE</th>' : ""}<th class="num">VALUE</th>${sec ? '<th class="num">HELD AFTER</th><th></th>' : ""}</tr>
      ${rows.map((x) => { const u = safeUrl(x.url); return `<tr title="${esc(x.text || "")}"><td class="dim">${esc(fmtDate(x.date))}</td>${sec ? `<td class="dim">${esc(x.filed || "")} ${insLag(x.lag)}</td>` : ""}
        <td style="max-width:190px;overflow:hidden;text-overflow:ellipsis">${esc(x.insider)} <span class="dim small">${esc(x.position || "")}</span></td><td>${insKind(x)}${tab === "All filings" && sec ? ` <span class="dim small">${esc(x.code)}</span>` : ""}</td>
        <td class="num">${dCnt(x.shares)}</td>${sec ? `<td class="num">${x.price ? money(x.price, 2) : "--"}</td>` : ""}<td class="num">${x.value ? dBig(x.value) : "--"}</td>
        ${sec ? `<td class="num dim">${dCnt(x.owned_after)}</td><td>${u ? `<a class="amb small" href="${esc(u)}" target="_blank" rel="noopener">4</a>` : ""}</td>` : ""}</tr>`; }).join("")}</table>`
      : `<div class="dim" style="padding:6px">${tab === "Open market" ? "No open-market buys or sales in the last year. ALL FILINGS shows grants, exercises and tax withholding." : "No filings."}</div>`)
      + `<div class="cnote">${sec ? "SEC Form 4, filed within two business days of the trade. Open market = codes P (purchase) and S (sale); grants, option exercises, tax withholding and gifts are compensation mechanics, shown under ALL FILINGS. 10b5-1 = sold under a pre-arranged plan, which says less than a discretionary sale." : "Yahoo insider table (SEC unavailable)."}</div>`;
  }
  return tabBar("ins:tab", tabs, tab) + head + body;
}

// ---------- PORT window: across the book ----------
async function loadInsBook(days, watch) {
  const key = days + "|" + watch;
  if (insbBusy && insbKey === key) return;
  insbBusy = true; insbKey = key;
  try {
    const r = await fetch(`/api/insiders/book?days=${days}&watch=${watch}`);
    INSB = { key, d: r.ok ? await r.json() : { ok: false, error: `Server said ${r.status}` } };
  } catch (e) { INSB = { key, d: { ok: false, error: e.message } }; }
  insbBusy = false;
  if (WINS[BOOK_KEY]?.fn === "INS") bookPaint(true);
}

function insBookBody(o) {
  const days = +(o.days || 30), watch = o.watch !== "0", key = days + "|" + watch;
  const bar = chips([[7, "7D"], [30, "30D"], [90, "90D"]], days, (x) => `openBook('INS',{days:'${x}',watch:'${watch ? 1 : 0}'})`)
    + chips([["1", "HOLDINGS + WATCHLIST"], ["0", "HOLDINGS ONLY"]], watch ? "1" : "0", (x) => `openBook('INS',{days:'${days}',watch:'${x}'})`);
  if (!INSB || INSB.key !== key) { loadInsBook(days, watch); return bar + '<div class="loading">Reading SEC Form 4 filings and congressional disclosures for each name (the first scan takes a minute; filings are saved after that)...</div>'; }
  const d = INSB.d;
  if (!d.ok) return bar + `<div class="dim" style="padding:6px">${esc(d.error || "No data.")}</div>`;
  const nm = d.names || [];
  let out = bar + `<div class="small dim" style="margin-bottom:4px">${d.scanned} names scanned · ${(d.rows || []).length} open-market and congressional trades filed in the last ${days} days${d.errors?.length ? ` · ${d.errors.length} names failed` : ""}</div>`;
  if (nm.length) out += `<div class="sec2">INSIDERS BY NAME <span class="dim">open market, by filing date</span></div><table><tr><th>TICKER</th><th class="num">BUYS</th><th class="num">SELLS</th><th class="num">NET</th></tr>
    ${nm.map((s) => `<tr><td><a class="amb" href="javascript:void 0" onclick="openSec('${esc(s.ticker)}','INS')">${esc(s.ticker)}</a>${s.held ? ' <span class="dtag">HELD</span>' : ""}</td>
      <td class="num pos">${s.n_buy ? `${s.n_buy} · ${dBig(s.buy)}` : "--"}</td><td class="num neg">${s.n_sell ? `${s.n_sell} · ${dBig(s.sell)}` : "--"}</td>
      <td class="num ${s.buy - s.sell >= 0 ? "pos" : "neg"}">${dBig(s.buy - s.sell)}</td></tr>`).join("")}</table>`;
  out += `<div class="sec2">ALL TRADES</div>` + ((d.rows || []).length ? `<table><tr><th>FILED</th><th>TICKER</th><th>WHO</th><th>TYPE</th><th class="num">VALUE</th><th>TRADED</th></tr>
    ${d.rows.map((x) => `<tr><td class="dim">${esc(x.when || "")}</td><td><a class="amb" href="javascript:void 0" onclick="openSec('${esc(x.ticker)}','INS')">${esc(x.ticker)}</a>${x.held ? ' <span class="dtag">HELD</span>' : ""}</td>
      <td style="max-width:240px;overflow:hidden;text-overflow:ellipsis">${x.who === "congress" ? '<span class="dtag">CONGRESS</span> ' : ""}${esc(x.insider || "")} <span class="dim small">${esc(x.position || "")}</span></td>
      <td>${insKind(x)}</td><td class="num">${x.who === "congress" ? insRange(x) : x.value ? dBig(x.value) : "--"}</td><td class="dim">${esc(x.date || "")} ${insLag(x.lag)}</td></tr>`).join("")}</table>`
    : '<div class="dim" style="padding:6px">No open-market insider or congressional trades filed in this window.</div>');
  return out + `<div class="cnote">Insiders: SEC Form 4, open-market purchases (P) and sales (S) only. Congress: STOCK Act disclosures via Tip Ranks (Robinhood), up to 45 days late, amounts as ranges. Click a ticker for its INS window.</div>`;
}
