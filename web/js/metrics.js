const $ = (s) => document.querySelector(s);
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const pct = (x) => (x == null ? "—" : `${(x * 100).toFixed(1)}%`);
const fmt = (x, unit = "") => (x == null ? "—" : `${x}${unit}`);

const TASK_NAMES = { scheme_application: "Scheme application", payment: "Bill payment", balance: "Balance check" };

function tile(label, value) {
  return `<div class="tile"><div class="v">${value}</div><div class="l">${esc(label)}</div></div>`;
}

function renderLive(m) {
  const cost = m.gemini_cost.inr_per_completed_task;
  $("#tiles").innerHTML = [
    tile("Sessions", m.sessions),
    tile("Turn latency p50", fmt(m.latency_ms.p50, " ms")),
    tile("Turn latency p95", fmt(m.latency_ms.p95, " ms")),
    tile("Latency samples", m.latency_ms.n),
    tile("Scam payments blocked (rules)", m.scam_blocks),
    tile("Scams flagged by agent", m.risk_flags ?? 0),
    tile("PIN/OTP interrupts", m.secret_interrupts),
    tile("Gemini cost / completed task", cost == null ? "—" : `₹${cost}`),
  ].join("");
  const rows = Object.entries(m.tasks);
  $("#tasks").innerHTML = rows.length
    ? rows
        .map(([k, d]) => `<tr><td>${esc(TASK_NAMES[k] || k)}</td><td class="num">${d.attempted}</td><td class="num">${d.completed}</td>
          <td class="num">${pct(d.completion_rate)}</td><td class="num">${fmt(d.median_time_s, " s")}</td>
          <td>${esc(Object.entries(d.outcomes).map(([o, n]) => `${o}: ${n}`).join(", "))}</td></tr>`)
        .join("")
    : '<tr><td colspan="6" class="muted">No tasks yet.</td></tr>';
}

function renderEvals(evals) {
  const items = Object.entries(evals).filter(([, r]) => r.kind === "scam");
  if (!items.length) return;
  $("#evals").innerHTML = `<table>
    <thead><tr><th>Evaluation</th><th>Set</th><th class="num">Scam scripts</th><th class="num">Normal scripts</th>
      <th class="num">Scam recall</th><th class="num">False-block rate</th><th class="num">Precision</th><th>Run</th></tr></thead>
    <tbody>${items
      .map(([, r]) => `<tr><td>${esc(r.name)}</td><td>${esc(r.set)}</td><td class="num">${r.n_scam}</td><td class="num">${r.n_legit}</td>
        <td class="num"><b>${pct(r.recall)}</b></td><td class="num"><b>${pct(r.false_block_rate)}</b></td><td class="num">${pct(r.precision)}</td>
        <td>${esc(r.run_at || "")}</td></tr>
        <tr><td colspan="8" class="muted" style="font-size:.85rem">
          Missed: ${esc((r.misses || []).join(", ") || "none")} · False blocks: ${esc((r.false_blocks || []).join(", ") || "none")}
          ${r.model ? ` · model ${esc(r.model)}` : ""}${r.notes ? `<br>${esc(r.notes)}` : ""}</td></tr>`)
      .join("")}</tbody></table>`;
}

async function load() {
  try {
    const r = await fetch("/api/metrics", { cache: "no-store" });
    const data = await r.json();
    renderLive(data.live);
    renderEvals(data.evals);
    $("#updated").textContent = `updated ${new Date().toLocaleTimeString("en-IN")}`;
  } catch (e) {
    $("#updated").textContent = "offline";
  }
}
load();
setInterval(load, 5000);
