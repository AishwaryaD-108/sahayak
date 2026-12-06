const $ = (s) => document.querySelector(s);
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const time = (ts) => (ts ? new Date(ts * 1000).toLocaleTimeString("en-IN", { hour: "2-digit", minute: "2-digit", second: "2-digit" }) : "");

const state = { applications: new Map(), escalations: new Map(), sessions: new Map(), active: new Set() };
let ws = null;

function getKey() {
  try { return sessionStorage.getItem("sahayak.opkey") || ""; } catch { return ""; }
}
function setKey(k) {
  try { sessionStorage.setItem("sahayak.opkey", k); } catch {}
}

function connect(key) {
  const proto = location.protocol === "https:" ? "wss://" : "ws://";
  ws = new WebSocket(`${proto}${location.host}/ws/operator?key=${encodeURIComponent(key)}`);
  ws.onopen = () => setConn("connected", "ok");
  ws.onclose = () => {
    setConn("disconnected", "danger");
    setTimeout(() => connect(key), 2000);
  };
  ws.onmessage = (e) => onEvent(JSON.parse(e.data));
}

function setConn(t, cls) {
  $("#conn").textContent = t;
  $("#conn").className = `chip ${cls}`;
}

function send(cmd) {
  if (ws?.readyState === WebSocket.OPEN) ws.send(JSON.stringify(cmd));
}

// ------------------------------------------------------------------ events
function onEvent(ev) {
  switch (ev.type) {
    case "auth_error":
      setKey("");
      ws.onclose = null;
      showLogin("Wrong key");
      return;
    case "snapshot":
      $("#login").hidden = true;
      $("#console").hidden = false;
      ev.applications.forEach((a) => state.applications.set(a.application_id, a));
      ev.escalations.forEach((x) => state.escalations.set(x.escalation_id, x));
      ev.sessions.forEach((s) => state.sessions.set(s.session_id, s));
      state.active = new Set(ev.active);
      ev.audit.forEach(feed);
      renderAll();
      return;
    case "application":
      state.applications.set(ev.application.application_id, ev.application);
      renderApps();
      return;
    case "escalation":
      if (!state.escalations.has(ev.escalation.escalation_id)) beep();
      state.escalations.set(ev.escalation.escalation_id, ev.escalation);
      renderEscs();
      return;
    case "session_started":
      state.sessions.set(ev.session.session_id, { ...ev.session, transcript: [] });
      state.active.add(ev.session.session_id);
      renderActive();
      return;
    case "session_ended":
      state.active.delete(ev.session_id);
      renderActive();
      return;
    case "transcript": {
      const s = state.sessions.get(ev.session_id);
      if (s) (s.transcript ||= []).push(ev.entry);
      feedLine(`<b>${esc(ev.session_id)}</b> ${ev.entry.role === "user" ? "🧑" : "🤖"} ${esc(ev.entry.text)}`);
      return;
    }
    case "latency":
      feedLine(`<b>${esc(ev.session_id)}</b> ⏱ ${ev.ms} ms`);
      return;
    case "audit":
      feed(ev.event);
      return;
    case "op_ok":
      if (ev.delivered_to_user === false) feedLine("ℹ user is not connected; decision saved");
      return;
    case "op_error":
      alert(ev.message);
      return;
  }
}

function feed(a) {
  const skip = new Set(["system_note"]);
  if (skip.has(a.kind)) return;
  let detail = "";
  if (a.kind === "tool_call") detail = `${a.tool} → ${a.status}`;
  else if (a.kind === "scam_check") detail = `score ${a.score} → <b>${a.decision}</b> ${a.signals?.map((s) => s.name).join(", ") || ""}`;
  else if (a.kind === "payment_completed") detail = `₹${a.amount} ${a.biller_id}`;
  else if (a.kind === "secret_interrupt") detail = `<b style="color:var(--danger)">${a.secret_kind} spoken → interrupted, redacted</b>`;
  feedLine(`${time(a.ts)} <b>${esc(a.session_id)}</b> ${esc(a.kind)} ${detail}`);
}

function feedLine(html) {
  const d = document.createElement("div");
  d.innerHTML = html;
  $("#feed").prepend(d);
  while ($("#feed").children.length > 300) $("#feed").lastChild.remove();
}

function beep() {
  try {
    const c = new AudioContext();
    const o = c.createOscillator();
    const g = c.createGain();
    o.frequency.value = 660;
    g.gain.value = 0.1;
    o.connect(g).connect(c.destination);
    o.start();
    o.stop(c.currentTime + 0.25);
  } catch {}
}

// ------------------------------------------------------------------ render
function renderAll() {
  renderApps();
  renderEscs();
  renderActive();
}

function renderActive() {
  $("#activeCount").textContent = `${state.active.size} live`;
}

function fieldsTable(fields) {
  return `<dl class="kv">${Object.entries(fields || {}).map(([k, v]) => `<dt>${esc(k)}</dt><dd>${esc(v)}</dd>`).join("")}</dl>`;
}

function transcriptOf(sessionId, n = 8) {
  const s = state.sessions.get(sessionId);
  const t = (s?.transcript || []).slice(-n);
  if (!t.length) return "";
  return `<details><summary class="muted" style="font-size:.85rem">Transcript (${esc(sessionId)})</summary><div class="excerpt">${t
    .map((e) => `${e.role === "user" ? "🧑" : "🤖"} ${esc(e.text)}`)
    .join("\n")}</div></details>`;
}

function renderApps() {
  const apps = [...state.applications.values()].sort((a, b) => {
    const rank = (x) => (x.status === "pending_operator" ? 0 : x.status === "draft" ? 1 : 2);
    return rank(a) - rank(b) || b.updated - a.updated;
  });
  $("#appCount").textContent = `${apps.filter((a) => a.status === "pending_operator").length} pending`;
  $("#apps").innerHTML = apps.length
    ? apps
        .map((a) => {
          const pending = a.status === "pending_operator";
          const cls = { pending_operator: "warn", approved: "ok", rejected: "danger", draft: "" }[a.status] || "";
          return `<article class="item">
            <h3>${esc(a.scheme_name)} <span class="chip ${cls}">${esc(a.status.replace("_", " "))}</span>
              ${a.document_used ? '<span class="chip">📄 ID photo</span>' : ""}</h3>
            <div class="muted" style="font-size:.85rem">${esc(a.application_id)} · ${time(a.updated)}</div>
            ${fieldsTable(a.fields)}
            ${transcriptOf(a.session_id)}
            ${pending ? `<div class="actions" data-app="${esc(a.application_id)}">
                <label class="sr-only" for="n-${esc(a.application_id)}">Note</label>
                <input id="n-${esc(a.application_id)}" placeholder="Note to user (optional)">
                <button class="btn ok sm" data-act="approve">Approve</button>
                <button class="btn danger sm" data-act="reject">Reject</button></div>` : a.operator_note ? `<p class="muted">Note: ${esc(a.operator_note)}</p>` : ""}
          </article>`;
        })
        .join("")
    : '<p class="muted">No applications yet.</p>';
}

function renderEscs() {
  const escs = [...state.escalations.values()].sort((a, b) => (a.status === "open" ? -1 : 1) - (b.status === "open" ? -1 : 1) || b.created - a.created);
  $("#escCount").textContent = `${escs.filter((e) => e.status === "open").length} open`;
  $("#escs").innerHTML = escs.length
    ? escs
        .map((e) => {
          const isScam = e.kind === "scam";
          const sig = e.details?.signals?.map((s) => `${s.name} (+${s.weight}: “${esc(s.evidence)}”)`).join("<br>") || "";
          return `<article class="item ${isScam ? "scam" : ""}">
            <h3>${isScam ? "🛑 Scam blocked" : e.kind === "risk" ? "⚠ Risk flagged by agent" : "🙋 Help requested"}
              <span class="chip ${e.status === "open" ? "danger" : "ok"}">${esc(e.status)}</span></h3>
            <div class="muted" style="font-size:.85rem">${esc(e.escalation_id)} · ${esc(e.session_id)} · ${time(e.created)}</div>
            <p style="margin:6px 0">${esc(e.reason)}</p>
            ${e.details?.amount ? `<dl class="kv"><dt>Payee</dt><dd>${esc(e.details.payee)}</dd><dt>Amount</dt><dd>₹${esc(e.details.amount)}</dd><dt>Score</dt><dd>${esc(e.details.score)}</dd></dl>` : ""}
            ${sig ? `<div class="excerpt" style="font-size:.8rem">${sig}</div>` : ""}
            ${e.transcript_excerpt ? `<div class="excerpt" style="margin-top:6px">${esc(e.transcript_excerpt)}</div>` : ""}
            ${e.status === "open" ? `<div class="actions" data-esc="${esc(e.escalation_id)}" data-session="${esc(e.session_id)}">
                <label class="sr-only" for="m-${esc(e.escalation_id)}">Message</label>
                <input id="m-${esc(e.escalation_id)}" placeholder="Message to user (Sahayak will say it)">
                <button class="btn sm" data-act="message">Send</button>
                <button class="btn ghost sm" data-act="resolve">Resolve</button></div>` : e.operator_note ? `<p class="muted">Note: ${esc(e.operator_note)}</p>` : ""}
          </article>`;
        })
        .join("")
    : '<p class="muted">Nothing needs attention.</p>';
}

// ------------------------------------------------------------------ actions
document.addEventListener("click", (e) => {
  const b = e.target.closest("button[data-act]");
  if (!b) return;
  const box = b.closest(".actions");
  const note = box.querySelector("input")?.value || "";
  const act = b.dataset.act;
  if (box.dataset.app) send({ type: act, application_id: box.dataset.app, note });
  else if (act === "message") {
    if (!note.trim()) return;
    send({ type: "message", session_id: box.dataset.session, note });
    box.querySelector("input").value = "";
    feedLine(`➡ sent to ${esc(box.dataset.session)}: ${esc(note)}`);
  } else if (act === "resolve") send({ type: "resolve", escalation_id: box.dataset.esc, note });
});

function showLogin(msg = "") {
  $("#login").hidden = false;
  $("#console").hidden = true;
  if (msg) setConn(msg, "danger");
  $("#key").focus();
}

$("#login").addEventListener("submit", (e) => {
  e.preventDefault();
  const k = $("#key").value.trim();
  setKey(k);
  connect(k);
});

const k = new URLSearchParams(location.search).get("key") || getKey();
if (k) {
  setKey(k);
  connect(k);
} else showLogin();
