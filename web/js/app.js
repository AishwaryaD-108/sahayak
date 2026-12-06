import { Earcons } from "./earcons.js";

const $ = (s) => document.querySelector(s);
const micBtn = $("#mic");
const micLabel = $("#micLabel");
const statusEl = $("#status");
const logEl = $("#log");
const alertsEl = $("#alerts");
const connEl = $("#conn");
const latencyEl = $("#latency");
const sessionEl = $("#session");
const keypad = $("#keypad");

let ws = null;
let capCtx = null, playCtx = null, capNode = null, playNode = null, micStream = null;
let earcons = null;
let active = false;
let agentPlaying = false;
let agentTurnActive = false;
let awaitingReply = false;
let lastUserSpeechAt = 0;
let noiseFloor = 0.01;
const bubbles = new Map(); // "user:3" -> element
let keypadAction = null;
let pin = "";

// ------------------------------------------------------------------ UI helpers
function setStatus(hi, en = "") {
  statusEl.innerHTML = `${hi}${en ? ` <span class="en" lang="en">${en}</span>` : ""}`;
}

function setConn(text, cls = "") {
  connEl.textContent = text;
  connEl.className = `chip ${cls}`;
}

function esc(s) {
  return String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
}

function showAlert(kind, title, body = "", sticky = false) {
  const div = document.createElement("div");
  div.className = `alert ${kind}`;
  div.innerHTML = `${esc(title)}${body ? `<p>${body}</p>` : ""}`;
  alertsEl.prepend(div);
  while (alertsEl.children.length > 3) alertsEl.lastChild.remove();
  if (!sticky) setTimeout(() => div.remove(), 15000);
}

function upsertBubble(role, id, text) {
  const key = `${role}:${id}`;
  let el = bubbles.get(key);
  if (!el) {
    el = document.createElement("div");
    el.className = `bubble ${role}`;
    el.setAttribute("aria-label", role === "user" ? "आप" : "सहायक");
    logEl.append(el);
    bubbles.set(key, el);
  }
  el.textContent = text;
  logEl.scrollTop = logEl.scrollHeight;
}

function sysNote(text) {
  const el = document.createElement("div");
  el.className = "bubble sys";
  el.textContent = text;
  logEl.append(el);
  logEl.scrollTop = logEl.scrollHeight;
}

function setControls(enabled) {
  document.querySelectorAll(".quick button").forEach((b) => (b.disabled = !enabled));
}

function updateMicVisual() {
  micBtn.classList.toggle("agent", agentPlaying);
  if (!active) return;
  setStatus(agentPlaying ? "सहायक बोल रहा है… आप बीच में बोल सकते हैं" : "सुन रहा हूँ… बोलिए",
            agentPlaying ? "Sahayak is speaking — you can interrupt" : "Listening — speak now");
}

function send(obj) {
  if (ws && ws.readyState === WebSocket.OPEN) ws.send(JSON.stringify(obj));
}

// ------------------------------------------------------------------ start / stop
async function start() {
  // Create audio contexts inside the tap (required on iOS).
  playCtx = new AudioContext({ sampleRate: 24000 });
  capCtx = new AudioContext();
  earcons = new Earcons(playCtx);
  setStatus("माइक चालू हो रहा है…", "Starting microphone…");
  try {
    micStream = await navigator.mediaDevices.getUserMedia({
      audio: { echoCancellation: true, noiseSuppression: true, autoGainControl: true, channelCount: 1 },
    });
  } catch (e) {
    setStatus("माइक की अनुमति नहीं मिली", "Microphone permission denied");
    showAlert("danger", "माइक की अनुमति दीजिए", "Browser settings → Microphone → Allow");
    await teardown();
    return;
  }
  await playCtx.audioWorklet.addModule("/static/js/playback-worklet.js");
  playNode = new AudioWorkletNode(playCtx, "playback-processor");
  playNode.connect(playCtx.destination);
  playNode.port.onmessage = (e) => {
    agentPlaying = e.data.playing;
    updateMicVisual();
  };

  await capCtx.audioWorklet.addModule("/static/js/capture-worklet.js");
  const src = capCtx.createMediaStreamSource(micStream);
  capNode = new AudioWorkletNode(capCtx, "capture-processor");
  const mute = capCtx.createGain();
  mute.gain.value = 0;
  src.connect(capNode).connect(mute).connect(capCtx.destination);
  capNode.port.onmessage = (e) => onMic(e.data);

  const proto = location.protocol === "https:" ? "wss://" : "ws://";
  ws = new WebSocket(`${proto}${location.host}/ws/voice`);
  ws.binaryType = "arraybuffer";
  ws.onopen = () => setConn("जुड़ रहा है…", "warn");
  ws.onmessage = (e) => (typeof e.data === "string" ? onEvent(JSON.parse(e.data)) : onAudio(e.data));
  ws.onclose = () => {
    if (active) {
      showAlert("warn", "बातचीत बंद हो गई", "Connection closed. Tap the button to start again.");
      stop(false);
    }
  };
  active = true;
  micBtn.setAttribute("aria-pressed", "true");
  micLabel.textContent = "बातचीत बंद करें";
}

async function teardown() {
  try { micStream?.getTracks().forEach((t) => t.stop()); } catch {}
  try { await capCtx?.close(); } catch {}
  try { await playCtx?.close(); } catch {}
  capCtx = playCtx = capNode = playNode = micStream = null;
}

async function stop(sendEnd = true) {
  if (sendEnd) send({ type: "end" });
  active = false;
  try { earcons?.stop(); } catch {}
  try { ws?.close(); } catch {}
  ws = null;
  setTimeout(teardown, 400);
  micBtn.setAttribute("aria-pressed", "false");
  micBtn.classList.remove("agent");
  micLabel.textContent = "बात शुरू करें";
  setStatus("बटन दबाइए और बोलिए", "Tap the button and speak");
  setConn("ऑफ़लाइन");
  setControls(false);
  if (keypad.open) keypad.close();
}

micBtn.addEventListener("click", () => (active ? stop() : start()));

// ------------------------------------------------------------------ audio
function onMic({ pcm, rms }) {
  micBtn.style.setProperty("--level", Math.min(1, rms * 12).toFixed(2));
  if (!agentPlaying) {
    // Adaptive threshold so steady market noise does not count as speech.
    const threshold = Math.max(0.02, noiseFloor * 3);
    if (rms > threshold) {
      lastUserSpeechAt = performance.now();
      awaitingReply = true;
    } else {
      noiseFloor = 0.97 * noiseFloor + 0.03 * rms;
    }
  }
  if (ws && ws.readyState === WebSocket.OPEN) ws.send(pcm);
}

function onAudio(buf) {
  if (!agentTurnActive) {
    agentTurnActive = true;
    if (awaitingReply && lastUserSpeechAt) {
      const ms = Math.round(performance.now() - lastUserSpeechAt);
      latencyEl.textContent = `⏱ ${ms} ms`;
      latencyEl.className = `chip ${ms < 1500 ? "ok" : ms < 3000 ? "warn" : "danger"}`;
      send({ type: "metric", name: "turn_latency_ms", value: ms });
    }
    awaitingReply = false;
  }
  playNode?.port.postMessage(buf, [buf]);
}

// ------------------------------------------------------------------ server events
function onEvent(ev) {
  switch (ev.type) {
    case "ready":
      setConn("जुड़ा हुआ", "ok");
      sessionEl.textContent = ev.session_id;
      setControls(true);
      earcons.start();
      updateMicVisual();
      break;
    case "transcript":
      upsertBubble(ev.role, ev.id ?? 0, ev.text);
      break;
    case "transcript_final":
      upsertBubble(ev.role, ev.id ?? 0, ev.text);
      if ($("#readLog").checked) {
        const sr = document.createElement("p");
        sr.className = "sr-only";
        sr.setAttribute("aria-live", "polite");
        alertsEl.append(sr);
        setTimeout(() => (sr.textContent = `${ev.role === "user" ? "आप" : "सहायक"}: ${ev.text}`), 50);
        setTimeout(() => sr.remove(), 8000);
      }
      break;
    case "interrupted":
      playNode?.port.postMessage("flush");
      agentTurnActive = false;
      break;
    case "turn_complete":
      agentTurnActive = false;
      break;
    case "tool":
      sysNote(`⚙ ${ev.name} → ${ev.status} (${ev.ms} ms)`);
      break;
    case "keypad_request":
      openKeypad(ev);
      break;
    case "keypad_result":
      onKeypadResult(ev);
      break;
    case "keypad_close":
      if (keypad.open) keypad.close();
      break;
    case "scam_blocked":
      earcons.warning();
      navigator.vibrate?.([300, 100, 300]);
      showAlert("danger", "⚠ पेमेंट रोका गया — धोखाधड़ी का खतरा",
        `${esc(ev.warning_hi)}<br><small lang="en">Scam Shield blocked this payment. Signals: ${esc(ev.signals.map((s) => s.name).join(", "))}</small>`, true);
      break;
    case "risk_warning":
      earcons.warning();
      showAlert("warn", "⚠ सावधान: यह धोखा हो सकता है", `<span lang="en">${esc(ev.reason)} — a human operator has been alerted.</span>`, true);
      break;
    case "secret_warning":
      earcons.warning();
      navigator.vibrate?.([200, 80, 200]);
      showAlert("danger", "✋ पिन / ओटीपी मत बोलिए", esc(ev.warning_hi));
      break;
    case "camera_request":
      earcons.attention();
      $("#photoBtn").focus();
      showAlert("warn", "📷 नीचे फ़ोटो वाला बटन दबाइए", "<span lang='en'>Tap “Send ID photo”</span>");
      break;
    case "image_received":
      sysNote("📷 फ़ोटो मिल गई, पढ़ रहे हैं… (photo received)");
      break;
    case "document_read":
      sysNote(`📄 फ़ॉर्म भरा गया: ${Object.keys(ev.fields || {}).join(", ") || "—"}`);
      break;
    case "application_update":
      earcons.success();
      showAlert(ev.status === "approved" ? "ok" : "warn",
        ev.status === "approved" ? "✅ आवेदन मंज़ूर हुआ" : "आवेदन वापस किया गया",
        `${esc(ev.application_id)} ${ev.note ? "— " + esc(ev.note) : ""}`, true);
      break;
    case "operator_message":
      earcons.attention();
      showAlert("ok", "🙋 ऑपरेटर का संदेश", esc(ev.text), true);
      break;
    case "escalated":
      showAlert("warn", "🙋 ऑपरेटर को बुलाया गया", "<span lang='en'>A CSC operator has been notified.</span>");
      break;
    case "session_timeout":
      showAlert("warn", "समय पूरा हुआ", "Session time limit reached.");
      stop();
      break;
    case "go_away":
      sysNote("Connection will reset soon");
      break;
    case "error":
      earcons?.error();
      showAlert("danger", "कुछ गड़बड़ हुई", esc(ev.message));
      break;
  }
}

// ------------------------------------------------------------------ quick controls
document.querySelectorAll("[data-control]").forEach((b) =>
  b.addEventListener("click", () => send({ type: "control", action: b.dataset.control }))
);

$("#typeForm").addEventListener("submit", (e) => {
  e.preventDefault();
  const v = $("#typeInput").value.trim();
  if (!v || !active) return;
  send({ type: "text", text: v });
  lastUserSpeechAt = performance.now();
  awaitingReply = true;
  $("#typeInput").value = "";
});

// ------------------------------------------------------------------ photo
$("#photoBtn").addEventListener("click", () => $("#photo").click());
$("#photo").addEventListener("change", async (e) => {
  const file = e.target.files?.[0];
  e.target.value = "";
  if (!file) return;
  try {
    const bmp = await createImageBitmap(file);
    const scale = Math.min(1, 1280 / Math.max(bmp.width, bmp.height));
    const c = document.createElement("canvas");
    c.width = Math.round(bmp.width * scale);
    c.height = Math.round(bmp.height * scale);
    c.getContext("2d").drawImage(bmp, 0, 0, c.width, c.height);
    const blob = await new Promise((r) => c.toBlob(r, "image/jpeg", 0.85));
    const b64 = await new Promise((r) => {
      const fr = new FileReader();
      fr.onload = () => r(String(fr.result).split(",")[1]);
      fr.readAsDataURL(blob);
    });
    send({ type: "image", data: b64, mime: "image/jpeg" });
    earcons.key();
  } catch (err) {
    showAlert("danger", "फ़ोटो नहीं भेज पाए", esc(err.message));
  }
});

// ------------------------------------------------------------------ keypad (PIN never goes to the AI)
const dots = [...document.querySelectorAll(".dots span")];

function renderPin() {
  dots.forEach((d, i) => d.classList.toggle("on", i < pin.length));
  $("#kpCount").textContent = `4 में से ${pin.length} अंक डाले`;
}

function openKeypad(ev) {
  keypadAction = ev.action_id;
  pin = "";
  renderPin();
  $("#kpSummary").textContent = ev.summary_hi;
  $("#kpMsg").textContent = "";
  earcons.attention();
  navigator.vibrate?.(120);
  if (!keypad.open) keypad.showModal();
  $("#kpTitle").setAttribute("tabindex", "-1");
  $("#kpTitle").focus();
}

function onKeypadResult(ev) {
  if (ev.ok) {
    keypad.close();
    earcons.success();
    if (ev.kind === "balance") {
      showAlert("ok", `💰 बैलेंस: ₹${Number(ev.balance).toLocaleString("en-IN")}`);
    } else if (ev.kind === "payment") {
      const p = ev.payment;
      showAlert("ok", `✅ ₹${Number(p.amount).toLocaleString("en-IN")} भेज दिए`, `${esc(p.biller_name)} · Ref ${esc(p.reference)}`, true);
    }
  } else if (ev.locked) {
    keypad.close();
    earcons.error();
    showAlert("danger", esc(ev.message_hi));
  } else {
    earcons.error();
    navigator.vibrate?.([80, 60, 80]);
    pin = "";
    renderPin();
    $("#kpMsg").textContent = ev.message_hi;
  }
}

document.querySelectorAll(".keys button").forEach((b) =>
  b.addEventListener("click", () => {
    const k = b.dataset.k;
    navigator.vibrate?.(15);
    earcons?.key();
    if (k === "del") pin = pin.slice(0, -1);
    else if (k === "ok") {
      if (pin.length !== 4) {
        $("#kpMsg").textContent = "4 अंक डालिए";
        return;
      }
      send({ type: "keypad", action_id: keypadAction, pin });
      pin = "";
    } else if (pin.length < 4) pin += k;
    renderPin();
  })
);

$("#kpCancel").addEventListener("click", () => {
  pin = "";
  keypad.close();
  send({ type: "keypad_cancel" });
});
keypad.addEventListener("cancel", () => send({ type: "keypad_cancel" }));

$("#readLog").addEventListener("change", (e) => {
  try { localStorage.setItem("sahayak.readLog", e.target.checked ? "1" : "0"); } catch {}
});
try { $("#readLog").checked = localStorage.getItem("sahayak.readLog") === "1"; } catch {}
