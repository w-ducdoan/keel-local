/* Functions as panels: any PORT function (PERF, RISK, EXPO, ATTR, TRIP, SI, THEME, ALT) or FLNG can be pinned to the
   PORT page as a live panel, as well as opened as a quick window. The FUNCTIONS launcher has a + PANEL toggle per
   function; a pinned panel has WINDOW (open it as a quick window) and UNPIN. Pins are remembered per browser. */
"use strict";

const fnPins = () => { try { return JSON.parse(lsGet("port:pins") || "[]"); } catch { return []; } };
function fnPin(code) {
  const p = fnPins();
  lsSet("port:pins", JSON.stringify(p.includes(code) ? p.filter((x) => x !== code) : [...p, code]));
  render();
}
const fnName = (code) => (code === "FLNG" ? FN.FLNG.name : BOOKFN[code] || code);
const fnOpen = (code) => (code === "FLNG" ? openFn("FLNG", {}) : openBook(code));

function fnPanelBody(code) {
  try {
    if (code === "FLNG") {
      setTimeout(() => loadF13(), 0);
      return `<div data-f13>${f13Body()}</div>`;
    }
    return bookHTML(code, {});
  } catch (e) {
    return `<div class="neg">${esc(code)} failed to draw: ${esc(e.message)}</div>`;
  }
}
/** The pinned panels for the PORT page grid. */
function fnPanelsHTML() {
  return fnPins().filter((c) => c === "FLNG" || BOOKFN[c]).map((c) => `<div class="p span2" data-pid="FN-${c}" data-span="6">
      <h3>${c} <i>${esc(fnName(c))}</i><span class="fnpanelbtns"><button class="mini" onclick="event.stopPropagation();fnOpen('${c}')" title="Open as a quick window">WINDOW</button>
        <button class="mini" onclick="event.stopPropagation();fnPin('${c}')" title="Remove this panel from the page">UNPIN</button></span></h3>
      <div class="pb" data-fnpanel="${c}">${fnPanelBody(c)}</div></div>`).join("");
}
/** Redraw pinned panels (all, or one function) after their data arrives. */
function fnPanelsPaint(code) {
  document.querySelectorAll(code ? `[data-fnpanel="${code}"]` : "[data-fnpanel]").forEach((el) => {
    const top = el.scrollTop;
    el.innerHTML = fnPanelBody(el.dataset.fnpanel);
    el.scrollTop = top;
    hydrate(el);
    fillCards(el);
  });
}
/** One launcher entry: the code opens the quick window; + PANEL pins it to the page. */
function fnLaunchItem(code, extra = "") {
  const on = fnPins().includes(code);
  return `<div class="fnitem"><button onclick="fnOpen('${code}')" title="Open as a quick window"><b>${code}</b><span>${esc(fnName(code))}${extra}</span></button>
    <button class="fnpin ${on ? "on" : ""}" onclick="fnPin('${code}')" title="${on ? "Remove the panel from this page" : "Also show it as a live panel on this page"}">${on ? "PANEL ON" : "+ PANEL"}</button></div>`;
}
