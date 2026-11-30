/* TRAN: earnings call transcripts in the security window. Pick a call from the quarter strip, read it by
   speaker, search it (Enter jumps to the next hit), and jump to where the Q&A starts. Sources: The Motley
   Fool's free transcript pages, with Alpha Vantage (free key, 25 calls a day) filling quarters Fool doesn't
   list; those carry speaker titles and are marked with a dot in the strip. A call is fetched once and kept. */
"use strict";

const TRAN_SEL = {};   // ticker -> id of the call being read (default: newest)
const TRAN_DOC = {};   // call id -> parsed call (or {loading}/{ok:false})
const TRAN_Q = {};     // ticker -> search text
const TRAN_HIT = {};   // ticker -> index of the current search hit

function tranDoc(t) {
  const d = eqGet(t, "tran");
  if (!d?.ok) return null;
  const p = TRAN_SEL[t] || d.path;
  return p === d.path && !TRAN_DOC[p] ? d.doc : TRAN_DOC[p];
}

function bodyTran(t) {
  const d = eqGet(t, "tran");
  if (!d) return '<div class="loading">Finding earnings call transcripts...</div>';
  if (!d.ok) return `<div class="dim" style="padding:6px">${esc(d.error || "No transcripts.")}</div>`;
  const cur = TRAN_SEL[t] || d.path, doc = tranDoc(t), meta = d.calls.find((c) => c.id === cur) || {};
  const strip = d.calls.map((c) => `<button class="${c.id === cur ? "on" : ""}" title="${esc(c.title)}${c.date ? " · " + esc(c.date) : ""} · ${c.source === "av" ? "Alpha Vantage" : "The Motley Fool"}"
    onclick="tranPick('${esc(t)}','${esc(c.id)}')">${esc(c.quarter || c.date)}${c.source === "av" ? "&middot;" : ""}</button>`).join("");
  let out = `<div class="rbar" style="margin-bottom:6px">${strip}</div>`;
  if (!doc || doc.loading) return out + '<div class="loading">Loading the transcript...</div>';
  if (!doc.ok) return out + `<div class="dim" style="padding:6px">${esc(doc.error || "Could not read this call.")}</div>`;
  const q = TRAN_Q[t] || "";
  out += `<div><b class="amb">${esc(doc.title || meta.title || "")}</b> <span class="dim">${meta.date ? esc(meta.date) + " · " : ""}${n(doc.words, 0)} words · ${doc.turns.length} turns</span></div>
    <div class="small dim" style="margin:2px 0 6px">${doc.speakers.filter((s) => s.toLowerCase() !== "operator").map(esc).join(" · ")}</div>
    <div class="rbar trbar"><input class="trfind" placeholder="Search the call (Enter = next hit)" value="${esc(q)}"
      oninput="tranFind('${esc(t)}', this)" onkeydown="if(event.key==='Enter'){event.preventDefault();tranNext('${esc(t)}', this, event.shiftKey ? -1 : 1)}">
      <span class="trcount dim small"></span>
      ${doc.qa_index != null ? `<button onclick="tranJump(this,'.trqa')">Q&amp;A</button>` : ""}<button onclick="tranJump(this,'.trn')">TOP</button>
      ${safeUrl(doc.url) ? `<a class="amb small" href="${esc(doc.url)}" target="_blank" rel="noopener" style="margin-left:auto">fool.com</a>` : `<span class="dim small" style="margin-left:auto">${esc(doc.source || "")}</span>`}</div>
    <div class="trturns" data-tt="${esc(t)}">${tranTurns(doc, q)}</div>
    <div class="cnote">Transcript: ${esc(doc.source || "The Motley Fool")}. Quarters marked &middot; come from Alpha Vantage (25 free calls a day; each is saved after the first read). Speakers before the Q&amp;A in amber are company management; check figures against the filing before using them.</div>`;
  setTimeout(() => tranCount(t), 0);
  return out;
}

function tranTurns(doc, q) {
  // Match on the escaped text with an escaped query, so a hit never lands inside an entity like &amp;.
  const qq = q.trim(), re = qq.length > 1 ? new RegExp(esc(qq).replace(/[.*+?^${}()|[\]\\]/g, "\\$&"), "gi") : null;
  const mark = (s) => (re ? esc(s).replace(re, (m) => `<mark class="trm">${m}</mark>`) : esc(s));
  const mgmt = new Set(doc.turns.slice(0, doc.qa_index ?? doc.turns.length).map((x) => x.speaker));
  return doc.turns.map((x, i) => {
    const op = x.speaker.toLowerCase() === "operator", cls = op ? "dim" : mgmt.has(x.speaker) ? "amb" : "";
    return `${i === doc.qa_index ? '<div class="trqa sec2">QUESTIONS AND ANSWERS</div>' : ""}<div class="trn"><div class="trsp ${cls}">${mark(x.speaker)}${x.title ? ` <span class="dim" style="font-weight:normal">· ${mark(x.title)}</span>` : ""}</div>
      <div class="trtx">${x.text.split("\n\n").map((p) => `<p>${mark(p)}</p>`).join("")}</div></div>`;
  }).join("");
}

async function tranPick(t, id) {
  TRAN_SEL[t] = id; TRAN_HIT[t] = -1;
  const d = eqGet(t, "tran");
  if (!TRAN_DOC[id]?.ok && !(d?.path === id && d.doc?.ok)) {  // retry a failed read (e.g. yesterday's used-up limit)
    TRAN_DOC[id] = { loading: true };
    secWinPaint(t, "tran");
    try {
      const r = await fetch(`/api/transcript?id=${encodeURIComponent(id)}`);
      TRAN_DOC[id] = r.ok ? await r.json() : { ok: false, error: `Server said ${r.status}` };
    } catch (e) { TRAN_DOC[id] = { ok: false, error: e.message }; }
  }
  secWinPaint(t, "tran");
}

function tranFind(t, inp) {
  TRAN_Q[t] = inp.value; TRAN_HIT[t] = -1;
  const box = inp.closest(".secbody, .pb")?.querySelector(".trturns"), doc = tranDoc(t);
  if (box && doc?.ok) box.innerHTML = tranTurns(doc, inp.value);
  tranCount(t, inp);
}

function tranCount(t, inp) {
  document.querySelectorAll(`.trturns[data-tt="${CSS.escape(t)}"]`).forEach((box) => {
    const c = box.parentElement.querySelector(".trcount"), k = box.querySelectorAll("mark.trm").length;
    if (c) c.textContent = (TRAN_Q[t] || "").trim().length > 1 ? `${k} hit${k === 1 ? "" : "s"}` : "";
  });
}

function tranNext(t, inp, dir) {
  const box = inp.closest(".secbody, .pb")?.querySelector(".trturns");
  const hits = box ? [...box.querySelectorAll("mark.trm")] : [];
  if (!hits.length) return;
  hits.forEach((h) => h.classList.remove("on"));
  TRAN_HIT[t] = ((TRAN_HIT[t] ?? -1) + dir + hits.length) % hits.length;
  const h = hits[TRAN_HIT[t]];
  h.classList.add("on");
  h.scrollIntoView({ block: "center" });
  const c = inp.parentElement.querySelector(".trcount");
  if (c) c.textContent = `${TRAN_HIT[t] + 1} of ${hits.length}`;
}

function tranJump(btn, sel) {
  btn.closest(".secbody, .pb")?.querySelector(sel)?.scrollIntoView({ block: "start" });
}
