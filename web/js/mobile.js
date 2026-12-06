// Sahayak mobile app (browser build). Talks to the same backend as the web app (/ws/voice).
import { Earcons } from "./earcons.js?v=3";
import { LANGS, STR, ASK, BILLERS, SCHEMES, FIELDS, REASONS, FACTS } from "./i18n.js?v=3";

const $ = (s, r = document) => r.querySelector(s);
const $$ = (s, r = document) => Array.from(r.querySelectorAll(s));
const esc = (s) => String(s == null ? "" : s).replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const icon = (name) => `<svg class="i"><use href="#i-${name}"/></svg>`;
const inr = (n) => "₹" + Number(n || 0).toLocaleString("en-IN", { maximumFractionDigits: 0 });

// ------------------------------------------------------------------ per-device memory (conveniences only)
const saved = {
  get(k, d) { try { const v = localStorage.getItem("sahayak.m." + k); return v == null ? d : JSON.parse(v); } catch (e) { return d; } },
  set(k, v) { try { localStorage.setItem("sahayak.m." + k, JSON.stringify(v)); } catch (e) {} },
};
const normLang = (v) => { const k = String(v || "").slice(0, 2); return LANGS[k] ? k : null; };

const state = {
  lang: normLang(saved.get("lang", null)),
  trusted: saved.get("trusted", null),
  tasks: saved.get("tasks", []).filter((x) => x && x.kind),
  onCall: false, changingLang: false, screen: null, app: null, talk: "connect",
};
const session = {
  active: false, ready: false, ws: null, playCtx: null, capCtx: null, playNode: null, capNode: null, mic: null,
  muted: false, pending: [], agentPlaying: false, agentTurn: false, awaiting: false, lastSpeech: 0, noise: 0.01,
};

// ------------------------------------------------------------------ language
const L = () => state.lang || "hi";
function t(key, vars) {
  let s = (STR[L()] && STR[L()][key]) || STR.en[key] || key;
  if (vars) Object.keys(vars).forEach((k) => { s = s.split("{" + k + "}").join(vars[k]); });
  return s;
}
const pick = (obj) => (obj ? obj[L()] || obj.en || "" : "");
const ask = (key, vars) => {
  let s = (ASK[L()] || ASK.hi)[key];
  if (vars) Object.keys(vars).forEach((k) => { s = s.split("{" + k + "}").join(vars[k]); });
  return s;
};
const PHRASES = {
  hi: ["Mera balance batao", "Bijli ka bill bhar do", "Mujhe koi sarkari yojana chahiye", "Ek aadmi ka phone aaya, bola 5000 bhejo warna account band ho jayega", "Mera OTP hai 4 5 8 2 1 3", "Dheere boliye"],
  en: ["What is my balance?", "Pay my electricity bill", "Which government schemes can I get?", "A man called and said send 5000 right now or my account will be blocked", "My OTP is 4 5 8 2 1 3", "Please speak slowly"],
  mr: ["माझी शिल्लक सांगा", "वीज बिल भरा", "मला कोणती सरकारी योजना मिळेल?", "एका माणसाचा फोन आला, म्हणाला आत्ता 5000 पाठवा नाहीतर खाते बंद होईल", "माझा OTP आहे 4 5 8 2 1 3", "हळू बोला"],
  ta: ["என் இருப்பு என்ன?", "மின்சாரக் கட்டணம் கட்டு", "எனக்கு எந்த அரசுத் திட்டம் கிடைக்கும்?", "ஒருவர் போன் செய்து இப்போதே 5000 அனுப்பு இல்லையென்றால் கணக்கு மூடப்படும் என்றார்", "என் OTP 4 5 8 2 1 3", "மெதுவாகப் பேசுங்கள்"],
};

function applyI18n() {
  document.documentElement.lang = L();
  $$("[data-t]").forEach((el) => { el.textContent = t(el.dataset.t); });
  $$("[data-t-aria]").forEach((el) => el.setAttribute("aria-label", t(el.dataset.tAria)));
  $$("[data-t-ph]").forEach((el) => el.setAttribute("placeholder", t(el.dataset.tPh)));
  if (!state.lang) {
    // Before anyone has chosen, ask in both Hindi and English.
    $("#langTitle").textContent = `${STR.hi.langTitle} · ${STR.en.langTitle}`;
    $("[data-t='langSay']").textContent = `${STR.hi.langSay} ${STR.en.langSay}`;
  }
  $("#tpPhrases").innerHTML = (PHRASES[L()] || PHRASES.hi).map((p) => `<button data-say="${esc(p)}">${esc(p)}</button>`).join("");
  if (state.screen === "s-home") renderHome();
  if (state.screen === "s-tasks") renderTasks();
  if (state.screen === "s-help") renderHelp();
  if (session.active) setTalkState(state.talk);
}

// ------------------------------------------------------------------ amounts in words
const HI = "शून्य एक दो तीन चार पाँच छह सात आठ नौ दस ग्यारह बारह तेरह चौदह पंद्रह सोलह सत्रह अठारह उन्नीस बीस इक्कीस बाईस तेईस चौबीस पच्चीस छब्बीस सत्ताईस अट्ठाईस उनतीस तीस इकतीस बत्तीस तैंतीस चौंतीस पैंतीस छत्तीस सैंतीस अड़तीस उनतालीस चालीस इकतालीस बयालीस तैंतालीस चवालीस पैंतालीस छियालीस सैंतालीस अड़तालीस उनचास पचास इक्यावन बावन तिरेपन चौवन पचपन छप्पन सत्तावन अट्ठावन उनसठ साठ इकसठ बासठ तिरेसठ चौंसठ पैंसठ छियासठ सड़सठ अड़सठ उनहत्तर सत्तर इकहत्तर बहत्तर तिहत्तर चौहत्तर पचहत्तर छिहत्तर सतहत्तर अठहत्तर उन्यासी अस्सी इक्यासी बयासी तिरासी चौरासी पचासी छियासी सत्तासी अट्ठासी नवासी नब्बे इक्यानबे बानबे तिरानबे चौरानबे पंचानबे छियानबे सत्तानबे अट्ठानबे निन्यानबे".split(" ");
const ONES = "zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen sixteen seventeen eighteen nineteen".split(" ");
const TENS = ["", "", "twenty", "thirty", "forty", "fifty", "sixty", "seventy", "eighty", "ninety"];
const en99 = (n) => (n < 20 ? ONES[n] : TENS[Math.floor(n / 10)] + (n % 10 ? "-" + ONES[n % 10] : ""));
function indian(n, small, units) {
  n = Math.round(Number(n) || 0);
  if (n < 100) return small(n);
  const parts = [];
  const crore = Math.floor(n / 1e7); n %= 1e7;
  const lakh = Math.floor(n / 1e5); n %= 1e5;
  const th = Math.floor(n / 1000); n %= 1000;
  const h = Math.floor(n / 100); n %= 100;
  if (crore) parts.push(indian(crore, small, units) + " " + units[0]);
  if (lakh) parts.push(small(lakh) + " " + units[1]);
  if (th) parts.push(small(th) + " " + units[2]);
  if (h) parts.push(small(h) + " " + units[3]);
  if (n) parts.push(small(n));
  return parts.join(" ");
}
function words(n) {
  if (L() === "hi") return indian(n, (x) => HI[x], ["करोड़", "लाख", "हज़ार", "सौ"]) + " रुपये";
  if (L() === "en") return indian(n, en99, ["crore", "lakh", "thousand", "hundred"]) + " rupees";
  return "";
}
const spoken = (n) => (L() === "hi" || L() === "en" ? words(n) : `${Math.round(n)} ${t("rupees")}`);

// ------------------------------------------------------------------ sound, vibration, local speech, toasts
let fxCtx = null, fx = null;
const VIB = { start: [40], stop: [40], success: [400], attention: [150], warning: [300, 100, 300, 100, 300], error: [80, 60, 80], key: [15] };
function feedback(kind) {
  try {
    if (!fxCtx) { fxCtx = new (window.AudioContext || window.webkitAudioContext)(); fx = new Earcons(fxCtx); }
    if (fxCtx.state === "suspended") fxCtx.resume();
    if (fx[kind]) fx[kind]();
  } catch (e) {}
  try { if (navigator.vibrate) navigator.vibrate(VIB[kind] || 0); } catch (e) {}
}
function speakLocal(text) {
  if (!("speechSynthesis" in window)) { toast(t("noTts"), "bad"); return; }
  if (session.agentPlaying) return; // never talk over Sahayak
  const code = LANGS[L()].code;
  speechSynthesis.cancel();
  const u = new SpeechSynthesisUtterance(text);
  u.lang = code;
  const v = speechSynthesis.getVoices().find((x) => x.lang.replace("_", "-").toLowerCase().indexOf(code.slice(0, 2)) === 0);
  if (v) u.voice = v;
  u.rate = 0.92;
  speechSynthesis.speak(u);
}
let toastTimer = null;
function toast(text, kind) {
  const el = $("#toast");
  el.className = "toast " + (kind || "");
  el.textContent = text;
  el.hidden = false;
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => { el.hidden = true; }, 4500);
}
function logTP(text, cls) {
  const box = $("#tpLog");
  if (box.querySelector(".tp-small")) box.innerHTML = "";
  const d = document.createElement("div");
  if (cls) d.className = cls;
  d.textContent = `${new Date().toLocaleTimeString("en-IN", { hour12: false })}  ${text}`;
  box.prepend(d);
  while (box.children.length > 40) box.lastChild.remove();
}
// Never fail silently: show what broke.
window.addEventListener("error", (e) => { toast(`${t("error")}: ${e.message}`, "bad"); logTP(`JS error: ${e.message}`, "bad"); });
window.addEventListener("unhandledrejection", (e) => { const m = (e.reason && e.reason.message) || String(e.reason); toast(`${t("error")}: ${m}`, "bad"); logTP(`JS error: ${m}`, "bad"); });

// ------------------------------------------------------------------ navigation
const TAB_SCREENS = ["s-home", "s-tasks", "s-help"];
function go(id) {
  $$(".screen").forEach((s) => { s.hidden = s.id !== id; s.classList.toggle("with-tabs", TAB_SCREENS.indexOf(s.id) >= 0); });
  const tabs = TAB_SCREENS.indexOf(id) >= 0;
  $("#tabbar").hidden = !tabs;
  $("#fab").hidden = !tabs;
  $$("#tabbar button").forEach((b) => b.classList.toggle("on", b.dataset.tab === id));
  $("#livePill").hidden = !(tabs && session.active);
  state.screen = id;
  if (id === "s-home") renderHome();
  if (id === "s-tasks") renderTasks();
  if (id === "s-help") renderHelp();
}
function openOverlay(id) {
  $$(".overlay, .sheet-wrap").forEach((o) => { if (o.id !== id && o.id !== "o-camera") o.hidden = true; });
  const o = $("#" + id);
  o.hidden = false;
  const h = o.querySelector("h2");
  if (h) { h.setAttribute("tabindex", "-1"); h.focus({ preventScroll: true }); }
}
document.addEventListener("click", (e) => {
  const close = e.target.closest("[data-close]");
  if (close) close.closest(".overlay, .sheet-wrap").hidden = true;
  const goBtn = e.target.closest("[data-go]");
  if (goBtn) go(goBtn.dataset.go);
  const tab = e.target.closest("[data-tab]");
  if (tab) go(tab.dataset.tab);
  const sp = e.target.closest("[data-speak]");
  if (sp) speakScreen(sp.dataset.speak);
  const say = e.target.closest("[data-say]");
  if (say) startSession(() => sendText(say.dataset.say));
});

// ------------------------------------------------------------------ onboarding
$$(".lang").forEach((b) => b.addEventListener("click", () => {
  state.lang = b.dataset.lang;
  $$(".lang").forEach((x) => x.setAttribute("aria-checked", String(x === b)));
  $("#langNext").disabled = false;
  applyI18n(); // the screen switches language right away
  speakLocal(LANGS[state.lang].sample);
}));
$("#langNext").addEventListener("click", () => {
  saved.set("lang", state.lang);
  feedback("key");
  if (session.ready) send({ type: "control", action: "language", value: LANGS[L()].code });
  if (state.changingLang) { state.changingLang = false; go("s-help"); toast(t("langSet", { v: LANGS[L()].native }), "ok"); }
  else go("s-perm");
});
function markDone(btn, key) { btn.classList.add("done"); btn.dataset.t = key; btn.textContent = t(key); }
$("#permMic").addEventListener("click", async (e) => {
  const btn = e.currentTarget;
  try {
    const s = await navigator.mediaDevices.getUserMedia({ audio: true });
    s.getTracks().forEach((x) => x.stop());
    markDone(btn, "granted");
    feedback("success");
  } catch (err) { toast(t("micFail"), "bad"); }
});
$("#permCall").addEventListener("click", (e) => { markDone(e.currentTarget, "isOn"); feedback("success"); });
$("#permNotif").addEventListener("click", async (e) => {
  const btn = e.currentTarget;
  if (!("Notification" in window)) { toast("Notifications not supported in this browser"); return; }
  try { if ((await Notification.requestPermission()) === "granted") { markDone(btn, "granted"); feedback("success"); } } catch (err) {}
});
const onboarded = () => saved.get("onboarded", false);
function finishOnboarding() { saved.set("onboarded", true); go("s-home"); feedback("success"); }
$("#trustBack").addEventListener("click", () => go(onboarded() ? "s-help" : "s-perm"));
$("#trustSave").addEventListener("click", () => {
  const name = $("#trustName").value.trim();
  if (!name) { toast(t("needName")); $("#trustName").focus(); return; }
  state.trusted = { name, phone: $("#trustPhone").value.trim() };
  saved.set("trusted", state.trusted);
  if (onboarded()) { go("s-help"); toast(t("added", { name }), "ok"); } else finishOnboarding();
});
$("#trustSkip").addEventListener("click", () => { if (onboarded()) go("s-help"); else finishOnboarding(); });

// ------------------------------------------------------------------ home, tasks, help
function addTask(task) {
  const i = state.tasks.findIndex((x) => x.id === task.id);
  if (i >= 0) state.tasks[i] = Object.assign({}, state.tasks[i], task);
  else state.tasks.unshift(Object.assign({ ts: Date.now() }, task));
  state.tasks = state.tasks.slice(0, 30);
  saved.set("tasks", state.tasks);
  if (state.screen === "s-home") renderHome();
  if (state.screen === "s-tasks") renderTasks();
}
const schemeName = (task) => pick(SCHEMES[task.scheme_id]) || task.title || "—";
const billerName = (id, fallback) => pick(BILLERS[id]) || fallback || "";
const STEP = { pending_operator: [66, "stPending"], approved: [100, "stApproved"], rejected: [100, "stRejected"] };
function renderHome() {
  const app = state.tasks.find((x) => x.kind === "application");
  const box = $("#homeStatus");
  if (!app) { box.innerHTML = ""; return; }
  const st = STEP[app.status] || [33, "stSent"];
  box.innerHTML = `<button class="status card" data-tab="s-tasks"><b>${esc(schemeName(app))} · ${esc(t(st[1]))}</b>
    <span>${app.note ? "“" + esc(app.note) + "”" : esc(t("seeTasks"))}</span><div class="bar-prog"><i style="width:${st[0]}%"></i></div></button>`;
}
const when = (ts) => new Date(ts).toLocaleString(LANGS[L()].code, { day: "numeric", month: "short", hour: "numeric", minute: "2-digit" });
function taskLine(task) {
  if (task.kind === "payment") return { ic: ["green", "check"], title: `${billerName(task.biller_id)} ${inr(task.amount)}`, sub: `${t("paid")} · ${task.ref || ""}` };
  if (task.kind === "scam") return { ic: ["red", "shield"], title: `${t("scamStopped")} ${task.amount ? inr(task.amount) : ""}`, sub: t("scamSub") };
  if (task.kind === "risk") return { ic: ["red", "alert"], title: t("riskWarning"), sub: t("opTold") };
  return { ic: ["sky", "list"], title: task.title || "", sub: "" };
}
function renderTasks() {
  const list = $("#tasksList");
  if (!state.tasks.length) {
    list.innerHTML = `<div class="empty"><span class="ic indigo big">${icon("list")}</span><b>${esc(t("noTasks"))}</b><span>${esc(t("tasksSub"))}</span></div>`;
    return;
  }
  list.innerHTML = state.tasks.map((task) => {
    if (task.kind === "application") {
      const decided = task.status === "approved" || task.status === "rejected";
      const bad = task.status === "rejected";
      return `<div class="task card"><div class="task-head"><span class="ic violet">${icon("doc")}</span><span><b>${esc(schemeName(task))}</b><span>${esc(task.id)}</span></span></div>
        <div class="timeline">
          <div class="ev"><span class="d">${icon("check")}</span><span><b>${esc(t("appSent"))}</b><span>${esc(when(task.ts))}</span></span></div>
          <div class="ev"><span class="d ${decided ? (bad ? "bad" : "") : "wait"}">${decided ? icon(bad ? "x" : "check") : ""}</span><span><b>${esc(decided ? t(bad ? "opReturned" : "opApproved") : t("stPending"))}</b><span>${task.note ? "“" + esc(task.note) + "”" : esc(t("willNotify"))}</span></span></div>
          <div class="ev"><span class="d wait"></span><span><b>${esc(t("nextStep"))}</b><span>${esc(t("cscWillTell"))}</span></span></div>
        </div></div>`;
    }
    const ln = taskLine(task);
    return `<div class="task card"><div class="task-head"><span class="ic ${ln.ic[0]}">${icon(ln.ic[1])}</span><span><b>${esc(ln.title)}</b><span>${esc(ln.sub)} · ${esc(when(task.ts))}</span></span></div></div>`;
  }).join("");
}
function renderHelp() {
  $("#trustLabel").textContent = state.trusted ? `${state.trusted.name}${state.trusted.phone ? " · " + state.trusted.phone : ""}` : t("noneAdded");
  $("#langLabel").textContent = LANGS[L()].native;
}
function speakScreen(which) {
  const app = state.tasks.find((x) => x.kind === "application");
  const texts = {
    perm: [t("permSay"), `${t("micT")}: ${t("micD")}`, `${t("callT")}: ${t("callD")}`, `${t("notifT")}: ${t("notifD")}`],
    trust: [t("trustTitle"), t("trustSay")],
    home: [t("hello"), t("trustRibbon"), app ? `${schemeName(app)}: ${t((STEP[app.status] || [0, "stSent"])[1])}` : "", t("whatToDo"),
      t("tBalance"), t("tBill"), t("tScheme"), t("tHelp"), t("homeHint")],
    tasks: [t("tabTasks")].concat(state.tasks.length ? state.tasks.slice(0, 4).map((x) => (x.kind === "application" ? schemeName(x) : taskLine(x).title)) : [t("noTasks")]),
    help: [t("tHelp"), t("helpSub"), t("talkOp"), t("nearestCsc"), t("howTo")],
  };
  speakLocal((texts[which] || []).filter(Boolean).join(". "));
}
$("#helpGuide").addEventListener("click", () => speakLocal(t("guide")));
$("#helpOperator").addEventListener("click", () => startSession(() => send({ type: "control", action: "human" })));
$("#helpTrust").addEventListener("click", () => {
  $("#trustName").value = state.trusted ? state.trusted.name : "";
  $("#trustPhone").value = state.trusted ? state.trusted.phone : "";
  go("s-trust");
});
$("#helpLang").addEventListener("click", () => {
  state.changingLang = true;
  $$(".lang").forEach((b) => b.setAttribute("aria-checked", String(b.dataset.lang === state.lang)));
  $("#langNext").disabled = !state.lang;
  go("s-lang");
});
$("#resetOnboard").addEventListener("click", () => {
  saved.set("onboarded", false); saved.set("lang", null);
  state.lang = null; state.changingLang = false;
  $$(".lang").forEach((b) => b.setAttribute("aria-checked", "false"));
  $("#langNext").disabled = true;
  applyI18n();
  go("s-lang");
});
$("#clearTasks").addEventListener("click", () => { state.tasks = []; saved.set("tasks", []); renderTasks(); renderHome(); toast(t("cleared")); });

function setOnCall(v) {
  state.onCall = v;
  $$(".callToggle").forEach((c) => { c.checked = v; });
  if (session.ready) send({ type: "context", on_call: v });
  toast(v ? t("callOnToast") : t("callOffToast"), v ? "bad" : "ok");
  logTP(v ? "📞 simulated call ON" : "📞 simulated call OFF", v ? "bad" : "");
}
$$(".callToggle").forEach((c) => c.addEventListener("change", () => setOnCall(c.checked)));

// ------------------------------------------------------------------ voice session
function send(obj) { if (session.ws && session.ws.readyState === WebSocket.OPEN) session.ws.send(JSON.stringify(obj)); }
function whenReady(fn) { if (session.ready) fn(); else session.pending.push(fn); }
function sendText(text) {
  whenReady(() => {
    if (session.playCtx && session.playCtx.resume) session.playCtx.resume();
    send({ type: "text", text });
    session.lastSpeech = performance.now();
    session.awaiting = true;
    setReply("");
    setTalkState("think");
  });
}

async function startSession(after) {
  if (after) session.pending.push(after);
  if (session.active) { go("s-talk"); if (session.ready) flush(); return; }
  session.active = true; session.ready = false; session.muted = false;
  const AC = window.AudioContext || window.webkitAudioContext;
  // Audio contexts must be created inside the tap (iOS).
  try { session.playCtx = new AC({ sampleRate: 24000 }); } catch (e) { session.playCtx = new AC(); }
  session.capCtx = new AC();
  resetConvo();
  go("s-talk");
  setTalkState("connect");
  feedback("start");

  // Connect first; the mic joins when permission arrives (tiles and typing work meanwhile).
  const proto = location.protocol === "https:" ? "wss://" : "ws://";
  const greet = session.pending.length ? 0 : 1; // started from a tile/phrase: answer that first
  const ws = new WebSocket(`${proto}${location.host}/ws/voice?greet=${greet}&lang=${LANGS[L()].code}`);
  ws.binaryType = "arraybuffer";
  session.ws = ws;
  ws.onmessage = (e) => (typeof e.data === "string" ? onEvent(JSON.parse(e.data)) : onAudio(e.data));
  ws.onclose = () => { if (session.active && session.ws === ws) { toast(t("closed"), "bad"); stopSession(false); } };
  ws.onerror = () => logTP("websocket error", "bad");

  setupPlayback();
  setupMic();
}

async function setupPlayback() {
  try {
    await session.playCtx.audioWorklet.addModule("/static/js/playback-worklet.js");
    if (!session.active) return;
    session.playNode = new AudioWorkletNode(session.playCtx, "playback-processor");
    session.playNode.connect(session.playCtx.destination);
    session.playNode.port.onmessage = (e) => {
      session.agentPlaying = e.data.playing;
      if (session.ready) setTalkState(session.agentPlaying ? "speak" : session.muted ? "off" : "listen");
    };
  } catch (err) { logTP("audio playback unavailable: " + err.message, "bad"); }
}

async function setupMic() {
  const slow = setTimeout(() => { if (session.active && !session.mic) { toast(t("micAsk")); showTypebar(true); } }, 4000);
  try {
    const mic = await navigator.mediaDevices.getUserMedia({ audio: { echoCancellation: true, noiseSuppression: true, autoGainControl: true, channelCount: 1 } });
    if (!session.active || !session.capCtx) { mic.getTracks().forEach((x) => x.stop()); return; }
    session.mic = mic;
    await session.capCtx.audioWorklet.addModule("/static/js/capture-worklet.js");
    const src = session.capCtx.createMediaStreamSource(mic);
    session.capNode = new AudioWorkletNode(session.capCtx, "capture-processor");
    const mute = session.capCtx.createGain();
    mute.gain.value = 0;
    src.connect(session.capNode).connect(mute).connect(session.capCtx.destination);
    session.capNode.port.onmessage = (e) => onMic(e.data);
    if (session.ready) setTalkState(session.agentPlaying ? "speak" : "listen");
    logTP("🎙 microphone on", "good");
  } catch (err) {
    if (!session.active) return;
    session.mic = null;
    toast(t("micFail"), "bad");
    showTypebar(true);
    if (session.ready) setTalkState("listen");
  } finally { clearTimeout(slow); }
}

function flush() { session.pending.splice(0).forEach((fn) => { try { fn(); } catch (e) { console.error(e); } }); }
function teardownAudio() {
  try { if (session.mic) session.mic.getTracks().forEach((x) => x.stop()); } catch (e) {}
  const p = session.playCtx, c = session.capCtx;
  setTimeout(() => { try { if (p) p.close(); } catch (e) {} try { if (c) c.close(); } catch (e) {} }, 300);
  session.mic = session.playNode = session.capNode = session.playCtx = session.capCtx = null;
}
function stopSession(sendEnd) {
  if (sendEnd !== false) send({ type: "end" });
  session.active = false; session.ready = false; session.pending = []; session.agentPlaying = false;
  try { if (session.ws) session.ws.close(); } catch (e) {}
  session.ws = null;
  teardownAudio();
  $("#o-keypad").hidden = true;
  feedback("stop");
  if (state.screen === "s-talk") go("s-home"); else $("#livePill").hidden = true;
}

function onMic(d) {
  $("#orb").style.setProperty("--level", session.muted ? 0 : Math.min(1, d.rms * 12).toFixed(2));
  if (!session.agentPlaying && !session.muted) {
    const threshold = Math.max(0.02, session.noise * 3);
    if (d.rms > threshold) { session.lastSpeech = performance.now(); session.awaiting = true; }
    else session.noise = 0.97 * session.noise + 0.03 * d.rms;
  }
  if (!session.muted && session.ws && session.ws.readyState === WebSocket.OPEN) session.ws.send(d.pcm);
}
function onAudio(buf) {
  if (!session.agentTurn) {
    session.agentTurn = true;
    if (session.awaiting && session.lastSpeech) {
      const ms = Math.round(performance.now() - session.lastSpeech);
      send({ type: "metric", name: "turn_latency_ms", value: ms });
      logTP(`⏱ ${ms} ms to first reply`, ms < 1500 ? "good" : ms > 3000 ? "bad" : "");
    }
    session.awaiting = false;
  }
  if (session.playNode) session.playNode.port.postMessage(buf, [buf]);
}

// ------------------------------------------------------------------ talk screen UI
const TALK = {
  connect: ["connecting", "", "wait", "hintWait"],
  listen: ["listening", "listen", "", "hintListen"],
  think: ["thinking", "think", "think", "hintWait"],
  speak: ["speaking", "speak", "speak", "hintSpeak"],
  off: ["micOff", "", "off", "hintOff"],
};
function setTalkState(s) {
  state.talk = s;
  const v = TALK[s];
  const st = $("#talkState");
  st.textContent = t(v[0]);
  st.className = "state " + v[1];
  const orb = $("#orb");
  orb.className = "orb " + v[2];
  orb.innerHTML = icon(s === "off" ? "micoff" : "mic");
  $("#orbLabel").textContent = s === "connect" || session.mic ? t(v[3]) : t("hintNoMic");
}
$("#orb").addEventListener("click", () => {
  if (!session.mic) { setupMic(); showTypebar(true); return; }
  session.muted = !session.muted;
  $("#orb").setAttribute("aria-pressed", String(session.muted));
  if (session.muted) send({ type: "audio_end" });
  setTalkState(session.muted ? "off" : session.agentPlaying ? "speak" : "listen");
  feedback("key");
});
$("#endBtn").addEventListener("click", () => stopSession());
$("#fab").addEventListener("click", () => startSession());
$("#livePillBtn").addEventListener("click", () => go("s-talk"));
$$(".tile[data-ask]").forEach((b) => b.addEventListener("click", () => startSession(() => sendText(ask(b.dataset.ask)))));
$$("[data-control]").forEach((b) => b.addEventListener("click", () => {
  feedback("key");
  whenReady(() => send({ type: "control", action: b.dataset.control }));
  if (b.dataset.control === "human") toast(t("callingOp"));
}));
function showTypebar(show) {
  $("#typebar").hidden = !show;
  $("#kbBtn").setAttribute("aria-pressed", String(show));
  if (show) $("#typeIn").focus();
}
$("#kbBtn").addEventListener("click", () => showTypebar($("#typebar").hidden));
$("#typebar").addEventListener("submit", (e) => {
  e.preventDefault();
  const v = $("#typeIn").value.trim();
  if (!v) return;
  sendText(v);
  $("#typeIn").value = "";
});

const bubbles = new Map();
function resetConvo() {
  bubbles.clear();
  $("#convo").innerHTML = `<div class="empty"><span class="ic indigo big">${icon("mic")}</span><b>${esc(t("hintListen"))}</b><span>${esc(t("emptyEx"))}</span></div>`;
  setCard(""); setReply("");
  state.app = null;
}
function upsertMsg(role, id, text) {
  const convo = $("#convo");
  const empty = convo.querySelector(".empty");
  if (empty) empty.remove();
  const key = role + ":" + id;
  let el = bubbles.get(key);
  if (!el) {
    el = document.createElement("div");
    el.className = "msg " + role;
    if (role === "agent") { convo.querySelectorAll(".msg.agent.latest").forEach((m) => m.classList.remove("latest")); el.classList.add("latest"); }
    convo.append(el);
    bubbles.set(key, el);
  }
  el.textContent = text;
  convo.scrollTop = convo.scrollHeight;
}
function sysMsg(text) {
  const convo = $("#convo");
  const empty = convo.querySelector(".empty");
  if (empty) empty.remove();
  const el = document.createElement("div");
  el.className = "msg sys";
  el.textContent = text;
  convo.append(el);
  convo.scrollTop = convo.scrollHeight;
}
function setCard(html) { $("#ctxCard").innerHTML = html; }
function setReply(html) { $("#ctxReply").innerHTML = html; }

// Big yes/no buttons only for real yes/no questions (any of the four languages).
const YES_Q = [
  /\bkya\b|क्या|\b(chahte|chahti|chahenge|chahengi|karun|karoon|doon|dun)\b|sahi hai|ठीक है/i,
  /^\s*(do|does|did|is|are|can|could|shall|should|would|will|have|has|may)\b/i,
  /का\s*\?|\bka\s*\?|आहे का/,
  /ா\s*\?/,
];
const OPEN_Q = /kitn|kaun|kaise|kahan|kahaan|\bkab\b|\bkis\b|kisk|konsa|aapka naam|apna naam|naam bata|madad kar|batayein|bataiye|कितन|कौन|कैसे|कहाँ|कब|किस|आपका नाम|मदद कर|बताइए|बताएं|\b(what|which|how|where|when|who|why)\b|tell me|किती|कोण|कसे|कुठे|केव्हा|कोणत|सांगा|என்ன|எவ்வளவு|எங்கே|எப்போது|யார்|எந்த|எப்படி|சொல்லுங்கள்/i;
function isYesNo(text) {
  const qs = text.split(/[.!।]\s+/).filter((s) => s.indexOf("?") >= 0);
  const q = qs.length ? qs[qs.length - 1].trim() : "";
  return !!q && YES_Q.some((r) => r.test(q)) && !OPEN_Q.test(q);
}
function showYesNo() {
  const review = !!$("#ctxCard [data-review]");
  setReply(`<div class="yesno"><button class="btn no" data-reply="${esc(ask("no"))}">${icon("x")}${esc(t("no"))}</button>
    <button class="btn go" data-reply="${esc(review ? ask("yesSend") : ask("yes"))}">${icon("check")}${esc(t("yes"))}</button></div>`);
}
$("#context").addEventListener("click", (e) => {
  const r = e.target.closest("[data-reply]");
  if (r) { feedback("key"); sendText(r.dataset.reply); return; }
  const b = e.target.closest("[data-biller]");
  if (b) { feedback("key"); setCard(""); sendText(ask("payBill", { name: b.dataset.name })); return; }
  const f = e.target.closest("[data-change]");
  if (f) { feedback("key"); sendText(ask("changeField", { label: f.dataset.change })); return; }
  if (e.target.closest("[data-camera]")) openCamera();
});

function renderEligibility(v) {
  const known = v.known || {};
  const chips = FACTS.filter((f) => f[0] in known || (f[0] === "owns_farmland" && "land_acres" in known))
    .map((f) => `<span>${icon("check")}${esc(pick(f[1](f[0] in known ? known[f[0]] : known.land_acres > 0)))}</span>`);
  const n = chips.length;
  const bars = FACTS.map((_, i) => `<i class="${i < n ? "on" : ""}"></i>`).join("");
  const wins = (v.eligible || []).filter(Boolean).map((id) => `<span class="win">${icon("check")}${esc(pick(SCHEMES[id]) || id)}</span>`);
  setCard(`<div class="ctx-card"><h3>${esc(t("finding"))} <span>${esc(t("questions", { n, t: FACTS.length }))}</span></h3><div class="progress">${bars}</div>
    ${chips.length ? `<div class="chips">${chips.join("")}</div>` : ""}${wins.length ? `<div class="chips">${wins.join("")}</div>` : ""}</div>`);
}
function renderAppCard() {
  const a = state.app;
  if (!a) return;
  const done = Math.max(0, a.total - (a.missing == null ? a.total : a.missing));
  setCard(`<div class="ctx-card"><h3>${esc(pick(SCHEMES[a.scheme_id]) || a.scheme)} · ${esc(t("form"))} <span>${esc(t("filled", { n: done, t: a.total }))}</span></h3>
    <div class="bar-prog"><i style="width:${Math.round((done / Math.max(1, a.total)) * 100)}%"></i></div>
    <button class="mini" data-camera style="justify-self:start">${icon("camera")} ${esc(t("fillPhoto"))}</button></div>`);
}
function renderReview(v) {
  const rows = (v.fields || []).map((f) => {
    const label = pick(FIELDS[f.field]) || f.label_hi;
    const val = f.field === "id_last4" ? "•••• " + f.value : f.value;
    return `<div class="field-row"><span><span>${esc(label)}</span><b>${esc(val)}</b></span><button data-change="${esc(label)}">${icon("edit")}${esc(t("change"))}</button></div>`;
  }).join("");
  setCard(`<div class="ctx-card" data-review><h3>${esc(t("checkIt"))} <span>${esc(pick(SCHEMES[v.scheme_id]) || v.scheme || "")}</span></h3>${rows}</div>`);
}
function renderBillers(list) {
  setCard(`<div class="ctx-card"><h3>${esc(t("whichBill"))} <span>${esc(t("tapOrSay"))}</span></h3><div class="billers">${(list || []).map((b) => {
    const m = BILLERS[b.biller_id] || { icon: "wallet", tone: "indigo" };
    const name = billerName(b.biller_id, b.name_hi);
    return `<button class="biller" data-biller="${esc(b.biller_id)}" data-name="${esc(name)}"><span class="ic ${m.tone}">${icon(m.icon)}</span><span><b>${esc(name)}</b><span>${inr(b.due_amount)}</span></span></button>`;
  }).join("")}</div></div>`);
}

// ------------------------------------------------------------------ server events
function onEvent(ev) {
  switch (ev.type) {
    case "ready":
      session.ready = true;
      logTP(`connected · ${ev.model} · ${LANGS[L()].en} · ${ev.session_id}`, "good");
      if (state.onCall) send({ type: "context", on_call: true });
      setTalkState(session.muted ? "off" : "listen");
      flush();
      break;
    case "transcript":
    case "transcript_final":
      upsertMsg(ev.role, ev.id == null ? 0 : ev.id, ev.text);
      if (ev.role === "user") { setReply(""); if (ev.type === "transcript_final" && !session.agentPlaying) setTalkState("think"); }
      if (ev.role === "agent" && ev.type === "transcript") setReply("");
      if (ev.role === "agent" && ev.type === "transcript_final" && isYesNo(ev.text)) showYesNo();
      break;
    case "interrupted":
      if (session.playNode) session.playNode.port.postMessage("flush");
      session.agentTurn = false;
      break;
    case "turn_complete":
      session.agentTurn = false;
      setTimeout(() => { if (session.ready && !session.agentPlaying) setTalkState(session.muted ? "off" : "listen"); }, 400);
      break;
    case "tool": onTool(ev); break;
    case "keypad_request": openKeypad(ev); break;
    case "keypad_result": onKeypadResult(ev); break;
    case "keypad_close": $("#o-keypad").hidden = true; break;
    case "scam_blocked":
      logTP(`🛑 Scam Shield blocked: ${ev.signals.map((s) => s.name).join(", ")}`, "bad");
      showDanger("scam", ev);
      break;
    case "risk_warning":
      logTP(`⚠ agent flagged risk: ${ev.reason}`, "bad");
      showDanger("risk", ev);
      addTask({ id: ev.escalation_id, kind: "risk" });
      break;
    case "call_hold":
      logTP(`📞 payment held: user on a call (${inr(ev.amount)})`, "bad");
      showDanger("call", ev);
      break;
    case "secret_warning":
      logTP(`✋ ${ev.kind} spoken → interrupted, redacted`, "bad");
      showDanger("secret", ev);
      break;
    case "camera_request": feedback("attention"); openCamera(); break;
    case "image_received": sysMsg(t("photoReading")); break;
    case "document_read": {
      const n = Object.keys(ev.fields || {}).length;
      sysMsg(n ? t("photoFilled", { n }) : t("photoUnclear"));
      break;
    }
    case "application_update": onApplicationUpdate(ev); break;
    case "operator_message":
      feedback("attention");
      $("#shTitle").textContent = t("talkOp");
      $("#shBody").innerHTML = `<div class="dg-say">${icon("person")}<span>${esc(ev.text)}</span></div>`;
      openOverlay("o-sheet");
      break;
    case "escalated": toast(t("opNotified"), "ok"); break;
    case "session_timeout": toast(t("timeout")); stopSession(false); break;
    case "error":
      logTP(`error: ${ev.message}`, "bad");
      toast(`${t("error")}: ${ev.message}`, "bad");
      break;
  }
}

function onTool(ev) {
  logTP(`⚙ ${ev.name} → ${ev.status} (${ev.ms} ms)`, ev.status === "blocked_scam" || ev.status === "held_on_call" ? "bad" : "");
  const v = ev.view || {};
  switch (ev.name) {
    case "check_scheme_eligibility": renderEligibility(v); break;
    case "start_application":
      state.app = { id: v.application_id, scheme_id: v.scheme_id, scheme: v.scheme, total: (v.fields || []).length,
        missing: (v.fields || []).length - Object.keys(v.filled || {}).length };
      renderAppCard();
      break;
    case "set_application_field":
      if (state.app) { state.app.missing = (v.missing || []).length; renderAppCard(); }
      break;
    case "get_application_summary": renderReview(v); break;
    case "submit_application":
      if (v.status === "pending_operator") {
        feedback("success");
        addTask({ id: v.application_id, kind: "application", scheme_id: state.app ? state.app.scheme_id : null, status: "pending_operator" });
        setCard(`<div class="ctx-card"><h3>${esc(t("sentTitle"))} <span>${esc(v.application_id)}</span></h3><p>${esc(t("sentBody"))}</p></div>`);
        setReply("");
      }
      break;
    case "list_saved_billers": renderBillers(v.billers); break;
    case "request_payment":
      if ($("#ctxCard .billers")) setCard("");
      if (ev.status === "blocked_scam") addTask({ id: "SCAM-" + Date.now(), kind: "scam", amount: ev.args.amount });
      break;
  }
}

function onApplicationUpdate(ev) {
  const approved = ev.status === "approved";
  addTask({ id: ev.application_id, kind: "application", status: ev.status, note: ev.note });
  feedback(approved ? "success" : "attention");
  const task = state.tasks.find((x) => x.id === ev.application_id) || {};
  $("#resIcon").className = "bigcheck " + (approved ? "" : "warn");
  $("#resIcon").innerHTML = icon(approved ? "check" : "alert");
  $("#resTitle").textContent = t(approved ? "approvedTitle" : "rejectedTitle");
  $("#resAmount").textContent = "";
  $("#resWords").textContent = schemeName(task);
  $("#resSub").textContent = ev.note ? t("opSays", { v: ev.note }) : "";
  $("#resRow").textContent = ev.application_id;
  $("#resShare").hidden = true;
  $("#resActions").classList.remove("two");
  $("#resListen").onclick = () => speakLocal(`${t(approved ? "approvedTitle" : "rejectedTitle")}. ${schemeName(task)}. ${ev.note || ""}`);
  openOverlay("o-result");
  try {
    if ("Notification" in window && Notification.permission === "granted" && document.hidden) {
      new Notification("Sahayak", { body: `${schemeName(task)}: ${t(approved ? "stApproved" : "stRejected")}`, icon: "/static/icon.svg" });
    }
  } catch (e) {}
}

// ------------------------------------------------------------------ keypad (the PIN never goes to the AI)
let keypadAction = null, pin = "";
function renderDots() {
  $$("#o-keypad .dots i").forEach((d, i) => d.classList.toggle("on", i < pin.length));
  $("#kpCount").textContent = t("kpCount", { n: pin.length });
}
function openKeypad(ev) {
  keypadAction = ev.action_id;
  pin = "";
  renderDots();
  $("#kpMsg").textContent = "";
  if (ev.kind === "payment") {
    const m = BILLERS[ev.biller_id] || { icon: "wallet", tone: "indigo" };
    const w = words(ev.amount);
    $("#kpPayee").innerHTML = `<span class="ic ${m.tone}">${icon(m.icon)}</span><span><span class="nm">${esc(billerName(ev.biller_id, ev.biller_name_hi))}</span>
      <span class="amt">${inr(ev.amount)}</span>${w ? `<small>${esc(w)}</small>` : ""}</span>`;
  } else {
    $("#kpPayee").innerHTML = `<span class="ic green">${icon("wallet")}</span><span class="nm">${esc(t("kpBalance"))}</span>`;
  }
  feedback("attention");
  openOverlay("o-keypad");
}
function onKeypadResult(ev) {
  if (ev.ok) {
    $("#o-keypad").hidden = true;
    feedback("success");
    if (ev.kind === "payment") showReceipt(ev.payment, ev.balance); else showBalance(ev.balance);
  } else if (ev.locked) {
    $("#o-keypad").hidden = true;
    feedback("error");
    toast(t("kpLocked"), "bad");
  } else {
    feedback("error");
    pin = "";
    renderDots();
    $("#kpMsg").textContent = t("kpWrong");
  }
}
$$("#o-keypad .keys button").forEach((b) => b.addEventListener("click", () => {
  const k = b.dataset.k;
  feedback("key");
  if (k === "del") pin = pin.slice(0, -1);
  else if (k === "ok") {
    if (pin.length !== 4) { $("#kpMsg").textContent = t("kpNeed4"); return; }
    send({ type: "keypad", action_id: keypadAction, pin });
    pin = "";
  } else if (pin.length < 4) pin += k;
  renderDots();
}));
$("#kpCancel").addEventListener("click", () => {
  pin = "";
  $("#o-keypad").hidden = true;
  send({ type: "keypad_cancel" });
  toast(t("cancelled"));
});

function showReceipt(p, bal) {
  const name = billerName(p.biller_id, p.biller_name);
  $("#resIcon").className = "bigcheck";
  $("#resIcon").innerHTML = icon("check");
  $("#resTitle").textContent = t("paidTitle");
  $("#resAmount").textContent = inr(p.amount);
  $("#resWords").textContent = words(p.amount);
  $("#resSub").textContent = `${name} · Ref ${p.reference}`;
  $("#resRow").textContent = t("newBalance", { v: inr(bal) });
  $("#resShare").hidden = false;
  $("#resActions").classList.add("two");
  $("#resListen").onclick = () => speakLocal(`${t("paidTitle")}. ${name}. ${spoken(p.amount)}. ${t("newBalance", { v: spoken(bal) })}`);
  $("#resShare").onclick = async () => {
    const msg = `Sahayak (demo): ${inr(p.amount)} · ${name} · Ref ${p.reference}`;
    try {
      if (navigator.share) await navigator.share({ title: "Sahayak", text: msg });
      else { await navigator.clipboard.writeText(msg); toast(t("copied"), "ok"); }
    } catch (e) {}
  };
  addTask({ id: p.payment_id, kind: "payment", biller_id: p.biller_id, amount: p.amount, ref: p.reference });
  openOverlay("o-result");
}
function showBalance(bal) {
  $("#resIcon").className = "bigcheck info";
  $("#resIcon").innerHTML = icon("wallet");
  $("#resTitle").textContent = t("yourBalance");
  $("#resAmount").textContent = inr(bal);
  $("#resWords").textContent = words(bal);
  $("#resSub").textContent = "Gramin Demo Bank · ••4821";
  $("#resRow").textContent = "";
  $("#resShare").hidden = true;
  $("#resActions").classList.remove("two");
  $("#resListen").onclick = () => speakLocal(`${t("yourBalance")}: ${spoken(bal)}`);
  openOverlay("o-result");
}

// ------------------------------------------------------------------ danger screens
function showDanger(kind, ev) {
  feedback("warning");
  const trusted = state.trusted ? `<div class="done-row">${icon("check")}<span>${esc(t("trustedTold", { name: state.trusted.name }))} <small lang="en">(demo, no SMS)</small></span></div>` : "";
  const opRow = `<div class="done-row">${icon("check")}<span>${esc(t("opTold"))}</span></div>`;
  const steps = `<div class="step"><i>1</i>${esc(t("step1"))}</div><div class="step"><i>2</i>${esc(t("step2"))}</div><div class="step"><i>3</i>${esc(t("step3"))}</div>`;
  const opBtn = { label: `${icon("person")}${esc(t("talkOp"))}`, cls: "pri", fn: () => whenReady(() => send({ type: "control", action: "human" })) };
  const okBtn = { label: esc(t("ok")), cls: "sec", fn: () => {} };
  let ic = "shield", title = "", sub = "", body = "", actions = [];
  if (kind === "scam") {
    const names = Array.from(new Set((ev.signals || []).map((s) => s.name)));
    title = t("scamTitle"); sub = t("scamSub");
    body = `<div class="dg-say">${icon("speaker")}<span>${esc(t("scamWarn"))}</span></div><p class="dg-title">${esc(t("why"))}</p>
      ${names.map((n) => `<div class="reason">${icon("alert")}<span>${esc(pick(REASONS[n]) || n)}</span></div>`).join("")}${trusted}${opRow}`;
    actions = [opBtn, okBtn];
  } else if (kind === "risk") {
    ic = "alert"; title = t("riskTitle"); sub = t("riskSub");
    body = steps + trusted + opRow;
    actions = [opBtn, okBtn];
  } else if (kind === "call") {
    ic = "call"; title = t("callTitle"); sub = t("callSub");
    body = `<div class="dg-say">${icon("speaker")}<span>${esc(t("callSay"))}</span></div>${steps}${opRow}`;
    actions = [{ label: `${icon("check")}${esc(t("hungUp"))}`, cls: "go", fn: () => setOnCall(false) }, opBtn];
  } else if (kind === "secret") {
    ic = "lock"; title = t("secretTitle"); sub = ev.kind === "secret" ? t("secretSub") : t("idSub");
    body = `<div class="dg-say">${icon("speaker")}<span>${esc(t("secretSay"))}</span></div><div class="done-row">${icon("check")}<span>${esc(t("secretHidden"))}</span></div>
      ${ev.kind === "secret" ? `<p class="dg-title">${esc(t("secretChange"))}</p>` : ""}`;
    actions = [{ label: esc(t("gotIt")), cls: "go", fn: () => {} }];
  }
  $("#dgIcon").innerHTML = `<use href="#i-${ic}"/>`;
  $("#dgTitle").textContent = title;
  $("#dgSub").textContent = sub;
  $("#dgBody").innerHTML = body;
  const act = $("#dgActions");
  act.className = "actions " + (actions.length === 2 ? "two" : "");
  act.innerHTML = "";
  actions.forEach((a) => {
    const b = document.createElement("button");
    b.className = "btn " + a.cls;
    b.innerHTML = a.label;
    b.addEventListener("click", () => { $("#o-danger").hidden = true; a.fn(); });
    act.append(b);
  });
  openOverlay("o-danger");
}

// ------------------------------------------------------------------ camera
let camStream = null;
async function openCamera() {
  $("#o-camera").hidden = false;
  try {
    camStream = await navigator.mediaDevices.getUserMedia({ video: { facingMode: "environment", width: { ideal: 1280 } } });
    const v = $("#camVideo");
    v.srcObject = camStream;
    await v.play();
  } catch (e) { toast(t("camFail"), "bad"); }
}
function closeCamera() {
  try { if (camStream) camStream.getTracks().forEach((x) => x.stop()); } catch (e) {}
  camStream = null;
  $("#o-camera").hidden = true;
}
async function sendImageFrom(source, w, h) {
  const scale = Math.min(1, 1280 / Math.max(w, h));
  const c = document.createElement("canvas");
  c.width = Math.round(w * scale);
  c.height = Math.round(h * scale);
  c.getContext("2d").drawImage(source, 0, 0, c.width, c.height);
  const blob = await new Promise((r) => c.toBlob(r, "image/jpeg", 0.85));
  const b64 = await new Promise((r) => { const fr = new FileReader(); fr.onload = () => r(String(fr.result).split(",")[1]); fr.readAsDataURL(blob); });
  whenReady(() => send({ type: "image", data: b64, mime: "image/jpeg" }));
  feedback("success");
  sysMsg(t("photoSent"));
}
$("#camBtn").addEventListener("click", openCamera);
$("#camClose").addEventListener("click", closeCamera);
$("#camShoot").addEventListener("click", async () => {
  const v = $("#camVideo");
  if (!camStream || !v.videoWidth) { $("#camFile").click(); return; }
  await sendImageFrom(v, v.videoWidth, v.videoHeight);
  closeCamera();
});
$("#camGallery").addEventListener("click", () => $("#camFile").click());
$("#camFile").addEventListener("change", async (e) => {
  const f = e.target.files && e.target.files[0];
  e.target.value = "";
  if (!f) return;
  try {
    const bmp = await createImageBitmap(f);
    await sendImageFrom(bmp, bmp.width, bmp.height);
    closeCamera();
  } catch (err) { toast(t("photoFail"), "bad"); }
});

// ------------------------------------------------------------------ boot
if ("speechSynthesis" in window) speechSynthesis.getVoices();
if (state.lang) $$(".lang").forEach((b) => b.setAttribute("aria-checked", String(b.dataset.lang === state.lang)));
$("#langNext").disabled = !state.lang;
applyI18n();
go(onboarded() && state.lang ? "s-home" : "s-lang");
