"use strict";
// Every number on the page comes from data/results.json (written by scripts/build_site_data.py from results/).
const $ = (s) => document.querySelector(s);
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const num = (v, d) => {
  if (v === null || v === undefined || v === "") return "n/a";
  if (typeof v !== "number") return String(v);
  const s = d === undefined ? String(v) : v.toFixed(d);
  return s.startsWith("-") ? "−" + s.slice(1) : s;
};
const get = (obj, path) => path.split(".").reduce((o, k) => (o == null ? undefined : o[k]), obj);

function derive(D) {
  const pub = (name) => (D.published.find((p) => p.system.includes(name)) || {}).ex;
  return {
    opus_published: pub("Opus"),
    haiku_vs_sonnet: D.row.sonnet_A.ex - D.row.haiku_final.ex,
    sonnet_gap: pub("Sonnet") - D.row.sonnet_A.ex,
    flip_pct: D.repeat_pooled ? 100 * D.repeat_pooled.share : undefined,
    haiku_cascade_pct: 100 * D.gain.haiku.steps["vote->final"].ex_points / D.gain.haiku.ex_points,
    sonnet_cascade_pct: 100 * D.gain.sonnet.steps["vote->final"].ex_points / D.gain.sonnet.ex_points,
  };
}

function fill(D) {
  document.querySelectorAll("[data-v]").forEach((el) => {
    const v = get(D, el.dataset.v);
    el.textContent = num(v, el.dataset.d === undefined ? undefined : Number(el.dataset.d));
    if (el.dataset.t === "int" && typeof v === "number") el.textContent = v.toLocaleString("en-US");
  });
}

function stageTable(D) {
  const max = 100;
  const head = `<thead><tr><th>Stage</th><th>EX</th><th>95% CI</th><th>Official CLI</th><th>Calls / q</th><th>Model s / q</th><th>List $ / q</th></tr></thead>`;
  let body = "", last = "";
  for (const r of D.rows) {
    if (r.pipeline !== last) {
      body += `<tr class="grp"><th colspan="7">${esc(r.pipeline)} pipeline</th></tr>`;
      last = r.pipeline;
    }
    const best = r.stage === "final" ? " best" : "";
    const esc_ = r.escalated ? ` <span class="tag">${Object.entries(r.escalated).map(([m, x]) => `${esc(m)} ${num(x, 0)}%`).join(", ")}</span>` : "";
    body += `<tr class="${best}"><td>${esc(r.label)}${esc_}</td>
      <td class="exc"><span class="bar" style="--w:${(100 * r.ex / max).toFixed(1)}%"></span><b>${num(r.ex, 1)}</b></td>
      <td>${num(r.ci95[0], 1)} to ${num(r.ci95[1], 1)}</td>
      <td>${num(r.official_cli_ex_4_workers, 1)}</td>
      <td>${num(r.calls_per_question, 2)}</td>
      <td>${num(r.model_seconds_per_question, 1)}</td>
      <td>$${num(r.list_usd_per_question, 3)}</td></tr>`;
  }
  $("#stages").innerHTML = head + `<tbody>${body}</tbody>`;
}

function versusTable(D) {
  const pick = D.rows.filter((r) => r.stage === "A" || r.stage === "final");
  const rows = pick.map((r) => `<tr class="${r.stage === "final" ? "best" : ""}"><td>${esc(r.pipeline)}, ${r.stage === "A" ? "fixed prompt" : "full pipeline"}</td>
    <td><b>${num(r.ex, 1)}</b></td><td>${num(r.official_cli_soft_f1, 2)}</td><td>${num(r.model_seconds_per_question, 1)}</td><td>$${num(r.list_usd_per_question, 3)}</td></tr>`).join("");
  $("#versus").innerHTML = `<thead><tr><th>System</th><th>EX</th><th>Soft-F1</th><th>Model s / q</th><th>List $ / q</th></tr></thead><tbody>${rows}</tbody>`;
  const pub = D.published.map((p) => `<tr><td>${esc(p.system)}</td><td>${num(p.ex, 1)}</td></tr>`).join("");
  $("#published").innerHTML = `<thead><tr><th>System</th><th>EX</th></tr></thead><tbody>${pub}</tbody>`;
}

fetch("data/results.json")
  .then((r) => { if (!r.ok) throw new Error(r.status); return r.json(); })
  .then((D) => { D.calc = derive(D); fill(D); stageTable(D); versusTable(D); })
  .catch((e) => {
    document.querySelector("main").insertAdjacentHTML("afterbegin",
      `<p class="err">Could not load data/results.json (${esc(e.message)}). The same numbers are in the README and in results/ on GitHub.</p>`);
  });
