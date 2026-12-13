// Glider deployment search: plain JS, no build step, no third-party code.
// Everything from the API is inserted as text (never innerHTML), so metadata can't inject markup.

const EXAMPLES = [
  "nitrate in the North Sea in December 2025",
  "oxygen in the North Sea in 2025",
  "chlorophyll in the North Sea spring 2024",
  "seagliders in the Bay of Bengal",
  "any nutrients measured in 2026",
  "Aanderaa optodes since 2020",
  "deployments with an RBR Legato",
  "all FMRI deployments",
];

const $ = (sel) => document.querySelector(sel);

function el(tag, attrs = {}, ...children) {
  const node = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs)) {
    if (v == null || v === false) continue;
    if (k === "class") node.className = v;
    else if (k.startsWith("on")) node.addEventListener(k.slice(2), v);
    else node.setAttribute(k, v === true ? "" : v);
  }
  for (const c of children.flat()) {
    if (c == null || c === false) continue;
    node.append(c instanceof Node ? c : document.createTextNode(String(c)));
  }
  return node;
}

// ---- state: either a plain-English search, or structured filters after a chip is removed ----
let filter = null;      // {start, end, region, regionName, parameters: [{key, name}], platform_types, sensor}
let cursor = null;
let highlight = new Set();

// ---- API ----
async function api(path, params) {
  const url = new URL(path, location.origin);
  for (const [k, v] of Object.entries(params || {})) {
    if (Array.isArray(v)) v.forEach((x) => url.searchParams.append(k, x));
    else if (v != null && v !== "") url.searchParams.set(k, v);
  }
  const r = await fetch(url, { headers: { Accept: "application/json" } });
  if (!r.ok) {
    let detail = `${r.status} ${r.statusText}`;
    try { detail = (await r.json()).detail || detail; } catch { /* not JSON */ }
    if (r.status === 429) detail = `Too many searches. Try again in ${r.headers.get("Retry-After") || "a few"} seconds.`;
    throw new Error(detail);
  }
  return r.json();
}

// ---- rendering ----
function showStatus(msg, isError = false) {
  const s = $("#status");
  s.hidden = !msg;
  s.textContent = msg || "";
  s.classList.toggle("error", isError);
}

function fmtDate(d) {
  if (!d) return "?";
  return new Date(d + "T00:00:00Z").toLocaleDateString("en-GB", { day: "numeric", month: "short", year: "numeric", timeZone: "UTC" });
}

function card(d) {
  // one tag per name; broad C67 groups (Nutrients, Pigments) only when they were searched for
  const seen = new Set();
  const params = (d.parameters_measured || []).filter((p) => {
    if (p.key.startsWith("C67:") && !highlight.has(p.key)) return false;
    const name = p.name.toLowerCase();
    if (seen.has(name)) return false;
    seen.add(name);
    return true;
  });
  const dates = d.active && !d.end_date
    ? `${fmtDate(d.start_date)} – ongoing`
    : `${fmtDate(d.start_date)} – ${fmtDate(d.end_date)}`;
  return el("li", { class: "card" },
    el("div", { class: "card-head" },
      el("div", {},
        el("h3", {}, d.platform?.name || `Deployment ${d.id}`),
        el("div", { class: "camp" }, d.campaign)),
      el("a", { class: "link", href: d.links.metadata, target: "_blank", rel: "noopener" }, "BODC metadata ↗")),
    el("div", { class: "meta" },
      el("span", {}, dates,
        d.dates_are_planned ? el("span", { class: "planned", title: "Actual dates missing in the metadata" }, " (planned dates)") : null),
      el("span", {}, d.region ? d.region.name : "Region not stated"),
      d.platform?.type ? el("span", {}, d.platform.type) : null,
      el("span", {}, `#${d.id}`)),
    el("ul", { class: "tags", "aria-label": "Parameters measured" },
      params.map((p) => el("li", { class: "tag" + (highlight.has(p.key) ? " hit" : ""), title: p.nvs_label || "" }, p.name))),
    d.sensors?.length ? el("p", { class: "sensors" }, el("span", { class: "k" }, "Sensors "),
      d.sensors.flatMap((name, i) => [i ? " · " : "", el("span", { class: sensorHit(name) ? "hit" : "" }, name)])) : null,
    d.summary ? el("details", { class: "summary" }, el("summary", {}, "Campaign summary"), el("p", {}, d.summary)) : null);
}

function sensorHit(name) {
  const words = (filter?.sensor || "").toLowerCase().split(/\s+/).filter(Boolean);
  return words.length > 0 && words.some((w) => name.toLowerCase().includes(w));
}

function renderChips(f, parser) {
  const chips = $("#chips");
  chips.replaceChildren();
  const remove = (fn) => () => { fn(); runFilter(); };
  const chip = (k, v, onRemove, title) =>
    el("li", { class: "chip", title: title || "" },
      el("span", { class: "k" }, k), v,
      el("button", { type: "button", "aria-label": `Remove ${k} ${v}`, onclick: onRemove }, "×"));

  if (f.start || f.end) {
    const when = f.start && f.end ? `${fmtDate(f.start)} – ${fmtDate(f.end)}`
      : f.start ? `from ${fmtDate(f.start)}` : `until ${fmtDate(f.end)}`;
    chips.append(chip("when", when, remove(() => { f.start = f.end = null; })));
  }
  if (f.region) chips.append(chip("where", f.regionName, remove(() => { f.region = null; })));
  for (const p of f.parameters) {
    chips.append(chip("measured", p.name, remove(() => { f.parameters = f.parameters.filter((x) => x.key !== p.key); }),
      p.nvs_label ? `${p.key}: ${p.nvs_label}` : p.key));
  }
  if (f.sensor) chips.append(chip("sensor", f.sensor, remove(() => { f.sensor = null; })));
  for (const w of f.text) {
    chips.append(chip("mentions", w, remove(() => { f.text = f.text.filter((x) => x !== w); }),
      "Must appear in the campaign name, project, summary or glider name"));
  }
  for (const t of f.platform_types) {
    chips.append(chip("platform", t, remove(() => { f.platform_types = f.platform_types.filter((x) => x !== t); })));
  }
  if (!chips.children.length) chips.append(el("li", { class: "chip none" }, "everything"));
  $("#parser").textContent = parser || "";
  $("#chip-hint").hidden = !chips.querySelector("button");
}

function renderResults(items, total, nextCursor, append, hasNearest = false) {
  $("#results").hidden = total === 0 && hasNearest;   // the answer + closest matches say it already
  $("#results-h").textContent = total === 0 ? "No matching deployments"
    : `${total} deployment${total === 1 ? "" : "s"}, newest first`;
  const list = $("#list");
  if (!append) list.replaceChildren();
  items.forEach((d) => list.append(card(d)));
  cursor = nextCursor;
  $("#more").hidden = !nextCursor;
}

async function renderNearest(nearest) {
  const box = $("#nearest-groups");
  box.replaceChildren();
  $("#nearest").hidden = !nearest?.length;
  for (const n of nearest || []) {
    const list = el("ol", { class: "cards" });
    box.append(el("div", { class: "near-group" },
      el("h3", {}, `${n.count} ${n.count === 1 ? "deployment" : "deployments"} ${n.relaxed}`), list));
    const details = await Promise.all(n.deployment_ids.map((id) => api(`/v1/deployments/${id}`).catch(() => null)));
    details.filter(Boolean).forEach((d) => list.append(card(d)));
  }
}

// ---- actions ----
async function ask(q) {
  setBusy(true);
  showStatus("Searching…");
  $("#nearest").hidden = true;
  try {
    const body = await api("/v1/search", { q });
    const i = body.interpretation;
    filter = {
      start: i.time.from, end: i.time.to,
      region: i.region?.key || null, regionName: i.region?.name || null,
      parameters: i.parameters.map((p) => ({ key: p.key, name: p.name, nvs_label: p.nvs_label })),
      platform_types: [...i.platform_types],
      sensor: i.sensor || null,
      text: [...(i.text || [])],
    };
    highlight = new Set(filter.parameters.map((p) => p.key));
    $("#answer").hidden = false;
    $("#answer-text").textContent = body.answer;
    renderChips(filter, `interpreted by ${i.parser}`);
    renderResults(body.items, body.total, null, false, body.nearest?.length > 0);
    showStatus("");
    await renderNearest(body.nearest);
  } catch (e) {
    showStatus(e.message, true);
  } finally {
    setBusy(false);
  }
}

async function runFilter(append = false) {
  if (!append) cursor = null;
  setBusy(true);
  try {
    const body = await api("/v1/deployments", {
      start: filter.start, end: filter.end, region: filter.region,
      parameter: filter.parameters.map((p) => p.key), platform_type: filter.platform_types, sensor: filter.sensor,
      text: filter.text,
      cursor: append ? cursor : null, limit: 20,
    });
    highlight = new Set(filter.parameters.map((p) => p.key));
    if (!append) {
      $("#answer-text").textContent = "Showing deployments that match the conditions below.";
      renderChips(filter, "structured search");
      $("#nearest").hidden = true;
    }
    renderResults(body.items, body.total, body.next_cursor, append);
    showStatus("");
  } catch (e) {
    showStatus(e.message, true);
  } finally {
    setBusy(false);
  }
}

function setBusy(busy) {
  document.querySelectorAll("#ask button, #more").forEach((b) => { b.disabled = busy; });
}

// ---- wiring ----
document.addEventListener("DOMContentLoaded", () => {
  const input = $("#q");
  const submit = (q) => {
    input.value = q;
    const url = new URL(location.href);
    url.searchParams.set("q", q);
    history.replaceState(null, "", url);   // shareable link to the question
    ask(q);
  };
  $("#ask").addEventListener("submit", (e) => { e.preventDefault(); if (input.value.trim().length >= 3) submit(input.value.trim()); });
  $("#examples").append(...EXAMPLES.map((q) => el("button", { type: "button", onclick: () => submit(q) }, q)));
  $("#more").addEventListener("click", () => runFilter(true));
  checkIndex().then((ready) => {
    const q = new URLSearchParams(location.search).get("q");
    if (q && ready) submit(q);
    else input.focus();
  });
});

// An empty index would answer every question with "no deployments": say why instead.
async function checkIndex() {
  try {
    const r = await fetch("/ready");
    if (r.ok) return true;
    const body = await r.json().catch(() => ({}));
    showStatus(body.detail || "The search index is not ready yet.", true);
    return false;
  } catch {
    showStatus("Cannot reach the search API.", true);
    return false;
  }
}
