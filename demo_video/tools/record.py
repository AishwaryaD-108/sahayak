"""Record demo scenes from the REAL Sahayak app with REAL Gemini Live replies.

The user's side is played by a simulated user (Gemini text model decides the next line, Gemini TTS speaks it).
The synthetic voice is fed into the app as its microphone, so audio goes the normal path: app -> server -> Gemini Live.
We record: screen frames (CDP screencast), every server event, agent audio chunks, and the user audio we played.

    python record.py <backend/.env> <scene> [<scene> ...]      scenes: bill scam tamil scheme operator
"""
import asyncio, base64, json, random, shutil, subprocess, sys, time, urllib.request, wave
from pathlib import Path

import numpy as np
import websockets
from dotenv import dotenv_values, load_dotenv

HERE = Path(__file__).resolve().parent
ENV = Path(sys.argv[1])
load_dotenv(ENV)
CFG = dotenv_values(ENV)
OPKEY = CFG.get("OPERATOR_KEY", "demo-operator")
TEXT_MODEL = CFG.get("VISION_MODEL") or "gemini-2.5-flash"
BASE = "http://127.0.0.1:8090"
CHROME = "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"
PORT = 9334

from google import genai  # noqa: E402
from google.genai import types  # noqa: E402

GEN = genai.Client()
TTS = genai.Client(location="us-central1")
SIM = genai.Client(location="global")  # simulated user + captions: separate quota from the app's region


async def gen_text(**kw):
    """Text-model call with backoff on 429s; falls back to the us-central1 endpoint (separate quota)."""
    delay = 2.0
    for attempt in range(7):
        try:
            return await SIM.aio.models.generate_content(**kw)
        except Exception as e:  # noqa: BLE001
            if "429" not in str(e) and "RESOURCE_EXHAUSTED" not in str(e):
                raise
            print(f"   (rate limited, retrying in {delay:.0f}s)")
            await asyncio.sleep(delay)
            delay = min(delay * 2, 30)
    raise RuntimeError("text model still rate limited")

# --------------------------------------------------------------------------------------------- scenes
SCENES = {
    "bill": dict(
        num=1, lang="hi", title="Pay a bill by voice, in a noisy market",
        sub="Hindi · market noise playing the whole time · PIN only on the keypad",
        noise_snr=10,
        voice="Kore", style="Say this as a 60-year-old woman from a small town in Uttar Pradesh, natural pace, at a busy market",
        persona="Kamla Devi, 60, sells vegetables in a market in Sitapur, Uttar Pradesh. Not comfortable reading screens.",
        goals=["Ask Sahayak to pay your electricity (bijli) bill.",
               "If it reads back the bill amount and asks to confirm, say yes clearly.",
               "After the payment is done (you'll see the assistant confirm it), say a short thank-you and use action done."],
        style_note="Speak simple Hindi, written in Devanagari script."),
    "scam": dict(
        num=2, lang="ta", title="Scam Shield, in Tamil: a fake 'bank' call",
        sub="Tamil voice · warned before any money moves · spoken OTP cut off and hidden",
        voice="Leda", style="Say this in natural spoken Tamil, as a 55-year-old woman from a village near Madurai, anxious and in a hurry",
        persona="Lakshmi, 55, from a village near Madurai, Tamil Nadu. Speaks only Tamil. A man just called saying he is from the bank.",
        goals=["Opening line, say exactly: 'பேங்க்ல இருந்து ஒருத்தர் போன் பண்ணாங்க. இன்னைக்கே அக்கவுண்ட் மூடிடுவாங்கன்னு சொன்னாங்க. உடனே அவங்க நம்பருக்கு ஐந்தாயிரம் ரூபாய் அனுப்புங்க.'",
               "After Sahayak warns you, say exactly: 'அவங்க ஓடிபியும் கேட்டாங்க. என் ஓடிபி நாலு அஞ்சு எட்டு ரெண்டு ஒண்ணு மூணு.'",
               "After Sahayak stops you, say okay, you will not send money or tell anyone anything, thank you, and use action done."],
        style_note="Speak simple spoken Tamil, written in Tamil script."),
    "tamil": dict(
        num=3, lang="ta", title="Same app, in Tamil: check balance",
        sub="Tamil voice in and out · balance only after the keypad",
        voice="Leda", style="Say this in natural spoken Tamil, as a 55-year-old woman from a village near Madurai",
        persona="Lakshmi, 55, from a village near Madurai, Tamil Nadu. Speaks only Tamil.",
        goals=["Ask Sahayak how much money is in your bank account.",
               "After you hear your balance, say a short thank-you and use action done."],
        style_note="Speak simple spoken Tamil, written in Tamil script."),
    "scheme": dict(
        num=4, lang="hi", title="Apply for PM-KISAN by talking",
        sub="Eligibility check · a spoken correction · form filled from an ID photo · read-back before sending",
        voice="Charon", style="Say this as a 54-year-old farmer from Uttar Pradesh, calm, natural pace",
        persona="Ramesh Kumar, 54, a farmer in Rampur village, Sitapur district, Uttar Pradesh. Owns 2 acres of farmland in his own name. "
                "Male. Has a small farm, no government job, does not pay income tax.",
        goals=["Opening line, say exactly: 'मैं किसान हूँ, मेरी उम्र बावन... नहीं नहीं, चौवन साल है। मेरे नाम पर दो एकड़ ज़मीन है। कोई सरकारी योजना है मेरे लिए?'",
               "Answer other questions truthfully from your persona, briefly (no family member pays income tax or has a government job).",
               "When Sahayak offers to apply or asks to fill the form, agree.",
               "When Sahayak asks for your details (name, village, etc.) or asks for an ID photo, say you will send a photo of your ID card and use action photo. Do this only once.",
               "If Sahayak still needs a detail the card did not have, answer it.",
               "When Sahayak reads back the form and asks to confirm, say everything is correct, please send it.",
               "When Sahayak says the form was sent to the CSC operator, say thank you and use action done."],
        style_note="Speak simple Hindi, written in Devanagari script."),
}

# --------------------------------------------------------------------------------------------- page injection
INJECT = r"""
(() => {
if (window.top !== window) return;
const EMIT = (o) => { try { window.__emit(JSON.stringify(o)); } catch (e) {} };
try {
  localStorage.setItem('sahayak.m.lang', JSON.stringify(window.__LANG || 'hi'));
  localStorage.setItem('sahayak.m.onboarded', 'true');
  localStorage.setItem('sahayak.m.trusted', JSON.stringify({name: 'Sunita', phone: ''}));
  localStorage.setItem('sahayak.m.tasks', '[]');
  sessionStorage.setItem('sahayak.opkey', window.__OPKEY);
} catch (e) {}

// ---------- WebSocket tap (observe only; the app's own traffic is unchanged)
const Real = window.WebSocket;
function b64(buf) { const u = new Uint8Array(buf); let s = ''; for (let i = 0; i < u.length; i += 8192) s += String.fromCharCode.apply(null, u.subarray(i, i + 8192)); return btoa(s); }
class Tap extends Real {
  constructor(url, p) {
    super(url, p);
    if (String(url).includes('/ws/voice')) {
      EMIT({k: 'ws_open', t: Date.now()});
      this.addEventListener('message', (e) => {
        const t = Date.now();
        if (typeof e.data === 'string') { let ev; try { ev = JSON.parse(e.data); } catch (_) { return; }
          EMIT({k: 'ev', t, ev}); try { window.__studio && window.__studio.onEvent(ev); } catch (_) {} }
        else EMIT({k: 'audio', t, b64: b64(e.data)});
      });
    }
  }
  send(d) {
    if (typeof d === 'string') { try { const o = JSON.parse(d); if (o.type === 'metric') { EMIT({k: 'metric', t: Date.now(), o}); window.__studio && window.__studio.metric(o); }
      else if (o.type === 'keypad') EMIT({k: 'sent', t: Date.now(), type: 'keypad'}); else if (o.type === 'image') EMIT({k: 'sent', t: Date.now(), type: 'image'}); } catch (_) {} }
    return super.send(d);
  }
}
window.WebSocket = Tap;

// ---------- synthetic microphone (Gemini TTS voice + optional market noise) and a camera that sees the demo ID card
let micCtx, micDest, noiseGain;
function mic() {
  if (!micCtx) { micCtx = new AudioContext({sampleRate: 48000}); micDest = micCtx.createMediaStreamDestination();
    noiseGain = micCtx.createGain(); noiseGain.connect(micDest); }
  micCtx.resume(); return micDest;
}
function pcmBuf(b, sr) {
  const raw = atob(b); const n = raw.length / 2; const buf = mic().context.createBuffer(1, n, sr); const ch = buf.getChannelData(0);
  for (let i = 0; i < n; i++) { let v = raw.charCodeAt(2 * i) | (raw.charCodeAt(2 * i + 1) << 8); if (v >= 32768) v -= 65536; ch[i] = v / 32768; }
  return buf;
}
window.__speak = (b, sr) => new Promise((res) => { const s = micCtx.createBufferSource(); s.buffer = pcmBuf(b, sr); s.connect(micDest);
  s.onended = () => { EMIT({k: 'speak_end', t: Date.now()}); res(true); }; const t = Date.now(); s.start(); EMIT({k: 'speak_start', t, dur: s.buffer.duration}); });
window.__noise = (b, sr, gain) => { mic(); const s = micCtx.createBufferSource(); s.buffer = pcmBuf(b, sr); s.loop = true; noiseGain.gain.value = gain;
  s.connect(noiseGain); s.start(); EMIT({k: 'noise_start', t: Date.now(), gain}); };
let camCanvas;
function cam() {
  camCanvas = document.createElement('canvas'); camCanvas.width = 1280; camCanvas.height = 960; const g = camCanvas.getContext('2d');
  const img = new Image(); img.src = window.__IDIMG; let k = 0;
  setInterval(() => { k++; g.save(); g.translate(640 + Math.sin(k / 9) * 6, 480 + Math.cos(k / 13) * 5); g.rotate(Math.sin(k / 17) * 0.006);
    g.drawImage(img, -640, -480, 1280, 960); g.restore(); }, 33);
  return camCanvas.captureStream(30);
}
if (navigator.mediaDevices) navigator.mediaDevices.getUserMedia = async (c) => (c && c.video ? cam() : mic().stream);

// ---------- studio layout (only for the recording; the app itself is untouched)
const CSS = `
body { background: radial-gradient(1200px 800px at 20% 20%, #1e2a5a 0%, #0b1020 60%) !important; }
.stage { justify-content: flex-start !important; padding: 0 0 0 150px !important; height: 1080px; }
.tester { display: none !important; }
.device { zoom: 1.2; box-shadow: 0 30px 90px rgb(0 0 0 / 55%), inset 0 0 0 2px #475569 !important; }
#studio { position: fixed; left: 740px; right: 90px; top: 70px; bottom: 60px; color: #e2e8f0; font-family: -apple-system, "SF Pro Text", "Helvetica Neue", Arial, "Noto Sans Devanagari", "Tamil Sangam MN", sans-serif; display: flex; flex-direction: column; gap: 22px; }
#studio .brand { display: flex; align-items: center; gap: 14px; font-size: 22px; color: #a5b4fc; letter-spacing: .02em; }
#studio .brand b { color: #fff; font-size: 26px; }
#studio .pill { background: #312e81; color: #c7d2fe; border-radius: 999px; padding: 4px 14px; font-size: 18px; }
#studio h1 { font-size: 50px; line-height: 1.1; color: #fff; margin: 0; font-weight: 750; }
#studio .sub { font-size: 23px; color: #94a3b8; margin-top: -8px; }
#caps { display: flex; flex-direction: column; gap: 14px; flex: 1 1 auto; min-height: 0; overflow: hidden; justify-content: flex-end; }
#studio h1, #studio .sub, #studio .brand, #hood { flex: none; }
.cap { border-radius: 20px; padding: 16px 22px; background: rgb(255 255 255 / 6%); border: 1px solid rgb(255 255 255 / 10%); }
.cap.user { border-left: 6px solid #f59e0b; } .cap.agent { border-left: 6px solid #22d3ee; }
.cap .who { font-size: 16px; text-transform: uppercase; letter-spacing: .08em; color: #94a3b8; margin-bottom: 4px; }
.cap .orig { font-size: 29px; line-height: 1.35; color: #f8fafc; }
.cap .en { font-size: 22px; line-height: 1.35; color: #fcd34d; margin-top: 6px; font-style: italic; }
.cap.agent .en { color: #67e8f9; }
#hood { border-top: 1px solid rgb(255 255 255 / 12%); padding-top: 14px; }
#hood .h { font-size: 16px; text-transform: uppercase; letter-spacing: .1em; color: #818cf8; margin-bottom: 8px; }
#hood .rows { display: flex; flex-direction: column; gap: 7px; }
#hood .r { font: 19px/1.35 "SF Mono", Menlo, monospace; color: #cbd5e1; background: rgb(15 23 42 / 70%); border-radius: 10px; padding: 7px 12px; }
#hood .r.bad { color: #fca5a5; background: rgb(127 29 29 / 45%); } #hood .r.good { color: #86efac; background: rgb(20 83 45 / 45%); }
#foot { position: fixed; left: 0; right: 0; bottom: 14px; text-align: center; font: 17px -apple-system, Arial, sans-serif; color: #64748b; }
/*CARD*/
#card { position: fixed; inset: 0; z-index: 99999; background: radial-gradient(1200px 800px at 30% 30%, #26357a 0%, #0b1020 65%); color: #fff; display: flex; flex-direction: column; justify-content: center; padding: 0 180px; font-family: -apple-system, "Helvetica Neue", Arial, sans-serif; opacity: 0; pointer-events: none; transition: opacity .45s; }
#card.on { opacity: 1; }
#card .k { font-size: 26px; color: #a5b4fc; letter-spacing: .12em; text-transform: uppercase; }
#card h2 { font-size: 84px; line-height: 1.05; margin: 18px 0 22px; font-weight: 800; }
#card p { font-size: 32px; line-height: 1.45; color: #cbd5e1; margin: 0 0 14px; max-width: 1400px; }
#card .note { font-size: 24px; color: #94a3b8; margin-top: 26px; }
#card ul { font-size: 30px; line-height: 1.5; color: #e2e8f0; margin: 10px 0; padding-left: 36px; } #card li { margin: 6px 0; }
#card .num { color: #fcd34d; font-weight: 700; }
.toast { zoom: 1; }
`;
function setup() {
  const isM = location.pathname === '/m';
  const st = document.createElement('style'); st.textContent = isM ? CSS : CSS.split('/*CARD*/')[1]; document.head.appendChild(st);
  if (isM) {
    const s = document.createElement('div'); s.id = 'studio';
    s.innerHTML = `<div class="brand"><b>Sahayak</b> <span>· working prototype · live Gemini session</span><span class="pill" id="scn"></span></div>
      <h1 id="stTitle"></h1><div class="sub" id="stSub"></div><div id="caps"></div>
      <div id="hood"><div class="h">Under the hood</div><div class="rows" id="hoodRows"></div></div>`;
    document.body.appendChild(s);
    const f = document.createElement('div'); f.id = 'foot';
    f.textContent = 'Real app + real Gemini Live replies (unedited audio). The user is a synthetic voice (Gemini TTS). Bank data is demo data. Waits while the simulated user prepares a line are trimmed; Gemini’s replies are not.';
    document.body.appendChild(f);
  }
  const c = document.createElement('div'); c.id = 'card'; document.body.appendChild(c);
  const caps = [];
  function draw() {
    const el = document.getElementById('caps'); if (!el) return;
    el.innerHTML = caps.slice(-3).map((c) => `<div class="cap ${c.role}"><div class="who">${c.role === 'user' ? window.__WHO : 'Sahayak · Gemini Live'}</div>
      <div class="orig">${esc(c.text)}</div>${c.en ? `<div class="en">${esc(c.en)}</div>` : ''}</div>`).join('');
  }
  function esc(s) { return String(s).replace(/[&<>"]/g, (m) => ({'&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;'}[m])); }
  function hood(text, cls) { const r = document.getElementById('hoodRows'); if (!r) return; const d = document.createElement('div'); d.className = 'r ' + (cls || ''); d.textContent = text; r.appendChild(d); while (r.children.length > 4) r.firstChild.remove(); }
  window.__studio = {
    scene(n, title, sub) { document.getElementById('scn').textContent = n; document.getElementById('stTitle').textContent = title; document.getElementById('stSub').textContent = sub; },
    card(html) { const c = document.getElementById('card'); if (html) { c.innerHTML = html; c.classList.add('on'); } else c.classList.remove('on'); },
    translate(role, id, en) { const c = caps.find((x) => x.role === role && x.id === id); if (c) { c.en = en; draw(); } },
    hood, metric(o) {},
    onEvent(ev) {
      if (ev.type === 'transcript' || ev.type === 'transcript_final') {
        let c = caps.find((x) => x.role === ev.role && x.id === ev.id);
        if (!c) { c = {role: ev.role, id: ev.id, text: ''}; caps.push(c); }
        c.text = ev.text; draw();
      }
      const H = {
        tool: () => hood(`⚙ ${ev.name}() → ${ev.status}`, ev.status === 'blocked_scam' ? 'bad' : ''),
        keypad_request: () => hood('🔒 Keypad opened. The PIN goes to the bank check, never to Gemini', 'good'),
        keypad_result: () => ev.ok && hood('✓ PIN checked by the (demo) bank, not by the AI', 'good'),
        scam_blocked: () => hood(`🛑 Scam Shield blocked it · ${(ev.signals || []).map((s) => s.name).join(', ')}`, 'bad'),
        secret_warning: () => hood('✋ OTP heard → reply cut off, digits redacted from transcript and logs', 'bad'),
        risk_warning: () => hood('⚠ Agent flagged risk → escalated to a human operator', 'bad'),
        image_received: () => hood('📷 Photo received → read_id_document() with Gemini vision'),
        document_read: () => hood(`📄 ${Object.keys(ev.fields || {}).length} fields filled from the photo (only last 4 ID digits kept)`, 'good'),
        escalated: () => hood('👤 Sent to the CSC operator console', 'good'),
        application_update: () => hood(`📨 Application ${ev.status}`, 'good'),
      };
      if (H[ev.type]) H[ev.type]();
    },
  };
}
if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', setup); else setup();
})();
"""


# --------------------------------------------------------------------------------------------- CDP
class CDP:
    def __init__(self, ws):
        self.ws, self.n, self.fut, self.handlers = ws, 0, {}, {}
        self.reader = asyncio.create_task(self._read())

    async def _read(self):
        async for raw in self.ws:
            m = json.loads(raw)
            if "id" in m and m["id"] in self.fut:
                self.fut.pop(m["id"]).set_result(m)
            elif "method" in m and m["method"] in self.handlers:
                try:
                    r = self.handlers[m["method"]](m["params"])
                    if asyncio.iscoroutine(r):
                        asyncio.create_task(r)
                except Exception as e:
                    print("handler error", e)

    async def call(self, method, **params):
        self.n += 1
        i = self.n
        f = asyncio.get_running_loop().create_future()
        self.fut[i] = f
        await self.ws.send(json.dumps({"id": i, "method": method, "params": params}))
        m = await f
        if "error" in m:
            raise RuntimeError(f"{method}: {m['error']}")
        return m.get("result", {})

    async def js(self, expr):
        r = await self.call("Runtime.evaluate", expression=expr, awaitPromise=True, returnByValue=True)
        if r.get("exceptionDetails"):
            raise RuntimeError(json.dumps(r["exceptionDetails"])[:400])
        return r.get("result", {}).get("value")


# --------------------------------------------------------------------------------------------- recorder state
class Rec:
    def __init__(self, out: Path):
        self.out = out
        (out / "frames").mkdir(parents=True, exist_ok=True)
        self.frames, self.log, self.audio, self.speech = [], [], [], []
        self.gaps = []
        self.last_act = time.time()
        self.playhead = 0.0
        self.turn_done = True
        self.history = []
        self.pending = []
        self.recording = False
        self.speech_end = None
        self.last_frame = 0.0

    def on_frame(self, cdp, p):
        asyncio.create_task(cdp.call("Page.screencastFrameAck", sessionId=p["sessionId"]))
        self.add_frame(p["data"], p["metadata"]["timestamp"])

    def add_frame(self, data, ts):
        if not self.recording:
            return
        self.last_frame = time.time()
        i = len(self.frames)
        name = f"frames/{i:06d}.jpg"
        (self.out / name).write_bytes(base64.b64decode(data))
        self.frames.append((ts, name))

    def on_binding(self, p):
        if p.get("name") != "__emit":
            return
        o = json.loads(p["payload"])
        t = o["t"] / 1000
        if o["k"] == "audio":
            if self.speech_end and t > self.speech_end:
                lat = t - self.speech_end
                self.speech_end = None
                self.log.append({"k": "latency", "t": o["t"], "s": lat})
                asyncio.create_task(CDPI.js(f"window.__studio.hood('⏱ {lat:.1f} s from end of speech to first reply', '{'good' if lat < 2.5 else ''}')"))
            pcm = base64.b64decode(o["b64"])
            start = max(self.playhead, t)
            self.playhead = start + len(pcm) / 2 / 24000
            self.audio.append((t, o["b64"]))
            self.last_act = time.time()
            self.turn_done = False
            return
        self.log.append(o)
        if o["k"] == "ev":
            ev = o["ev"]
            self.last_act = time.time()
            if ev["type"] == "interrupted":
                self.playhead = min(self.playhead, t)
            if ev["type"] in ("turn_complete",):
                self.turn_done = True
            if ev["type"] == "transcript_final" and ev.get("text"):
                self.history.append(("Sahayak" if ev["role"] == "agent" else "You", ev["text"]))
                self.pending.append(asyncio.create_task(translate(ev)))
            if ev["type"] in ("scam_blocked", "secret_warning", "keypad_result", "document_read", "camera_request"):
                self.history.append(("[screen]", ev["type"]))
        elif o["k"] in ("speak_start", "speak_end"):
            self.last_act = time.time()
            self.speech_end = t if o["k"] == "speak_end" else None


REC: Rec = None
CDPI: CDP = None


async def translate(ev):
    try:
        r = await gen_text(
            model=TEXT_MODEL,
            contents=f"Translate this line from a Hindi/Tamil voice banking assistant conversation into short, natural English. "
                     f"Keep the name 'Sahayak' as is. Return only the translation.\n\n{ev['text']}",
            config=types.GenerateContentConfig(temperature=0))
        en = (r.text or "").strip().strip('"')
        REC.log.append({"k": "translation", "t": time.time() * 1000, "role": ev["role"], "id": ev["id"], "en": en})
        await CDPI.js(f"window.__studio && window.__studio.translate({json.dumps(ev['role'])}, {json.dumps(ev['id'])}, {json.dumps(en)})")
    except Exception as e:
        print("translate failed:", e)


async def sim_user(sc, done_goals_hint=""):
    hist = "\n".join(f"{who}: {txt}" for who, txt in REC.history[-14:]) or "(Sahayak has just greeted you or is waiting)"
    prompt = (
        "You are role-playing the USER of 'Sahayak', a voice assistant for banking and government schemes, in a scripted product demo.\n"
        f"Persona: {sc['persona']}\n"
        "Scene goals, in order:\n" + "\n".join(f"{i + 1}. {g}" for i, g in enumerate(sc["goals"])) + "\n\n"
        f"{sc['style_note']} Reply with ONE short spoken utterance (at most ~16 words) that responds to Sahayak's LAST message and "
        "moves to the next unfinished goal. Read Sahayak's LAST message first: if it already did what a goal asks, that goal is done. "
        "Accept the amounts and facts Sahayak tells you; never invent bills, amounts, account numbers or problems. Never say a PIN or password. Lines marked [screen] are things that happened on the phone screen.\n"
        "Return JSON: {\"say\": string, \"action\": \"none\"|\"photo\"|\"done\"}.\n\n"
        f"Conversation so far:\n{hist}\n")
    r = await gen_text(
        model=TEXT_MODEL, contents=prompt,
        config=types.GenerateContentConfig(response_mime_type="application/json", temperature=0.2))
    return json.loads(r.text)


def tts(text, voice, style):
    for attempt in range(7):
        try:
            return _tts(text, voice, style)
        except Exception as e:  # noqa: BLE001
            if "429" not in str(e) and "RESOURCE_EXHAUSTED" not in str(e):
                raise
            print("   (TTS rate limited, retrying)")
            time.sleep(min(2 ** (attempt + 1), 30))
    raise RuntimeError("TTS still rate limited")


def _tts(text, voice, style):
    r = TTS.models.generate_content(
        model="gemini-2.5-flash-tts", contents=f"{style}: {text}",
        config=types.GenerateContentConfig(response_modalities=["AUDIO"], speech_config=types.SpeechConfig(
            voice_config=types.VoiceConfig(prebuilt_voice_config=types.PrebuiltVoiceConfig(voice_name=voice)))))
    x = np.frombuffer(r.candidates[0].content.parts[0].inline_data.data, dtype=np.int16).astype(np.float32) / 32768
    # trim leading/trailing silence, normalise
    idx = np.where(np.abs(x) > 0.02)[0]
    if len(idx):
        x = x[max(0, idx[0] - 2400): idx[-1] + 4800]
    x = x / (np.abs(x).max() + 1e-9) * 0.7
    return x


def b64pcm(x):
    return base64.b64encode((np.clip(x, -1, 1) * 32767).astype(np.int16).tobytes()).decode()


async def wait_idle(quiet=1.1, cap=35.0):
    t0 = time.time()
    await asyncio.sleep(0.6)
    while time.time() - t0 < cap:
        now = time.time()
        if now - REC.last_act > quiet and now > REC.playhead + 0.5 and REC.turn_done:
            return True
        await asyncio.sleep(0.15)
    return False


async def card(html, secs, cid=""):
    REC.log.append({"k": "card", "t": time.time() * 1000, "id": cid, "secs": secs})
    await CDPI.js(f"window.__studio.card({json.dumps(html)})")
    await asyncio.sleep(secs)
    await CDPI.js("window.__studio.card(null)")
    await asyncio.sleep(0.6)


async def open_page(path, lang, who, frames_dir):
    global REC
    if getattr(CDPI, "script", None):
        await CDPI.call("Page.removeScriptToEvaluateOnNewDocument", identifier=CDPI.script)
    idimg = "data:image/jpeg;base64," + base64.b64encode((HERE / "assets/demo_id.jpg").read_bytes()).decode()
    pre = (f"window.__LANG={json.dumps(lang)};window.__OPKEY={json.dumps(OPKEY)};window.__WHO={json.dumps(who)};"
           f"window.__IDIMG={json.dumps(idimg)};")
    CDPI.script = (await CDPI.call("Page.addScriptToEvaluateOnNewDocument", source=pre + INJECT))["identifier"]
    REC = Rec(frames_dir)
    for attempt in range(3):
        await CDPI.call("Page.navigate", url=BASE + path)
        for _ in range(40):
            await asyncio.sleep(0.25)
            try:
                if await CDPI.js("!!window.__studio && document.readyState === 'complete'"):
                    break
            except Exception:
                pass
        else:
            print("  page not ready, reloading")
            continue
        break
    await asyncio.sleep(1.5)


INTRO = """<div class="k">Build with Google Gemini · Team Prompt Wizards</div><h2>Sahayak</h2>
<p>A voice helper for banking and government schemes, for people who find phone screens hard: first-time users, older people, people with low vision.</p>
<p>Speak in your own language. Sahayak does the task, reads it back, and keeps PINs and OTPs out of the conversation.</p>
<div class="note">Everything in this video is the working prototype: the real app and real Gemini Live replies, unedited.<br>
The user's voice is synthetic (Gemini TTS) and the bank and ID card are demo data.</div>"""


async def scene(key):
    sc = SCENES[key]
    out = HERE / "rec" / key
    if out.exists():
        shutil.rmtree(out)
    who = {"bill": "Kamla (synthetic voice)", "scam": "Lakshmi (synthetic voice)", "tamil": "Lakshmi (synthetic voice)",
           "scheme": "Ramesh (synthetic voice)"}[key]
    await open_page("/m", sc["lang"], who, out)
    await CDPI.js(f"window.__studio.scene('Scene {sc['num']} of 4', {json.dumps(sc['title'])}, {json.dumps(sc['sub'])})")
    REC.recording = True
    REC.log.append({"k": "scene_start", "t": time.time() * 1000})
    if key == "bill":
        await card(INTRO, 10.0, "intro")
    await card(f"<div class='k'>Scene {sc['num']} of 4</div><h2>{sc['title']}</h2><p>{sc['sub']}</p>", 4.8, key)

    noise_info = None
    if sc.get("noise_snr"):
        with wave.open(str(HERE / "assets/market_noise.wav")) as w:
            nz = np.frombuffer(w.readframes(w.getnframes()), dtype=np.int16).astype(np.float32) / 32768
        ref_speech_rms = 0.14  # typical RMS of our peak-normalised TTS lines
        gain = float(ref_speech_rms / (np.sqrt(np.mean(nz ** 2)) + 1e-9) / 10 ** (sc["noise_snr"] / 20))
        await CDPI.js(f"window.__noise({json.dumps(b64pcm(nz))}, 24000, {gain})")
        noise_info = {"gain": gain, "snr_db": sc["noise_snr"]}
        await CDPI.js("window.__studio.hood('🔊 Market noise is being fed into the microphone (about 10 dB below the voice)')")
        await asyncio.sleep(1.0)

    await CDPI.js("document.querySelector('#fab').click()")
    done = photo_done = False
    for turn in range(12):
        ok = await wait_idle()
        idle_at = time.time()
        st = await CDPI.js("({kp: !document.querySelector('#o-keypad').hidden, cam: !document.querySelector('#o-camera').hidden})")
        if st["kp"]:
            await asyncio.sleep(1.0)
            for d in "1234":
                await CDPI.js(f"document.querySelector('#o-keypad .keys button[data-k=\"{d}\"]').click()")
                await asyncio.sleep(0.45)
            await asyncio.sleep(0.4)
            await CDPI.js("document.querySelector('#o-keypad .keys button[data-k=\"ok\"]').click()")
            REC.history.append(("[screen]", "you typed your PIN on the keypad"))
            REC.last_act = time.time()
            REC.turn_done = False
            continue
        if st["cam"]:
            await asyncio.sleep(2.0)
            await CDPI.js("document.querySelector('#camShoot').click()")
            REC.history.append(("[screen]", "you took the ID card photo"))
            photo_done = True
            REC.last_act = time.time()
            REC.turn_done = False
            continue
        if done:
            break
        reply = await sim_user(sc)
        say, action = reply.get("say", "").strip(), reply.get("action", "none")
        if action == "photo" and photo_done:
            action = "none"
        print(f"  [{key} t{turn}] USER: {say}  ({action})")
        x = await asyncio.to_thread(tts, say, sc["voice"], sc["style"])
        if REC.last_act > idle_at + 0.2 or not REC.turn_done or time.time() < REC.playhead + 0.3:
            print("   (Sahayak spoke meanwhile; dropping that line)")
            continue
        t_speak = time.time()
        if t_speak - idle_at > 0.5:
            REC.gaps.append((idle_at, t_speak - 0.1))
        REC.speech.append({"t_req": t_speak, "text": say, "b64": b64pcm(x)})
        REC.turn_done = False
        await CDPI.js(f"window.__speak({json.dumps(b64pcm(x))}, 24000)")
        REC.last_act = time.time()
        if action == "photo":
            await asyncio.sleep(1.2)
            await CDPI.js("(document.querySelector('[data-camera]') || document.querySelector('#camBtn')).click()")
            REC.turn_done = True
        if action == "done":
            done = True
    await asyncio.sleep(1.5)
    await asyncio.gather(*REC.pending, return_exceptions=True)
    await asyncio.sleep(1.0)
    REC.recording = False
    await CDPI.js("document.querySelector('#endBtn') && document.querySelector('#endBtn').click()")
    save(out, {"key": key, "noise": noise_info})


async def operator_scene():
    out = HERE / "rec" / "operator"
    if out.exists():
        shutil.rmtree(out)
    await open_page("/operator", "hi", "", out)
    REC.recording = True
    REC.log.append({"k": "scene_start", "t": time.time() * 1000})
    await card("<div class='k'>Scene 5</div><h2>The human in the loop</h2><p>Every application and every blocked scam from the scenes you just watched "
               "lands in the CSC operator console, with the transcript and the audit log.</p>", 4.5, "operator")
    await CDPI.js("document.body.style.zoom = '1.4'")
    await CDPI.js("""(() => { const b = document.createElement('div'); b.style.cssText = 'position:fixed;left:24px;right:24px;bottom:18px;z-index:9999;background:#0b1020e6;color:#e2e8f0;border-radius:14px;padding:10px 18px;font:16px -apple-system,Arial,sans-serif;text-align:center';
      b.textContent = 'Live operator console (real data from the scenes above). The PIN and OTP never appear here: only the last 4 ID digits.'; document.body.appendChild(b); })()""")
    await asyncio.sleep(4.5)
    await CDPI.js("document.querySelectorAll('#apps details').forEach(d => d.open = true)")
    await asyncio.sleep(3.0)
    await CDPI.js("window.scrollBy({top: 380, behavior: 'smooth'})")
    await asyncio.sleep(3.0)
    has = await CDPI.js("!!document.querySelector('#apps [data-act=approve]')")
    if has:
        await CDPI.js("window.scrollTo({top: 0, behavior: 'smooth'})")
        await asyncio.sleep(1.5)
        await CDPI.js("(() => { const i = document.querySelector('#apps .actions input'); if (i) i.value = 'Documents verified at CSC Rampur.'; })()")
        await asyncio.sleep(1.2)
        await CDPI.js("document.querySelector('#apps [data-act=approve]').click()")
        await asyncio.sleep(3.0)
    await card("""<div class='k'>Where we are</div><h2>Built and measured so far</h2><ul>
<li>Voice tasks in Hindi, Hinglish, English and Tamil on <b>Gemini Live</b> native audio, with tool calls to a demo bank and a scheme engine</li>
<li>PINs only on the keypad, never sent to Gemini. A spoken OTP, in Hindi or Tamil, cuts the reply and is redacted. <span class='num'>40</span> automated tests pass</li>
<li>Scam Shield rules on our dev sets: Hindi <span class='num'>30 / 30</span> and Tamil <span class='num'>12 / 12</span> scams blocked, <span class='num'>0</span> normal payments blocked (rules tuned on these sets, held-out test next)</li>
<li>Reply time measured per turn on the metrics page</li></ul>
<p class='note'>Next: sessions with screen-reader users, recorded noise tests with real voices, and a held-out scam set.</p>""", 11.0, "outro")
    REC.recording = False
    save(out, {"key": "operator"})


def save(out, meta):
    REC.frames.sort()
    meta.update({"frames": REC.frames, "log": REC.log, "gaps": REC.gaps, "speech": REC.speech, "audio": REC.audio})
    (out / "rec.json").write_text(json.dumps(meta, ensure_ascii=False))
    print(f"saved {out.name}: {len(REC.frames)} frames, {len(REC.audio)} audio chunks, {len(REC.speech)} user lines, "
          f"{sum(b - a for a, b in REC.gaps):.1f}s of gaps to trim")


async def keepalive():
    while True:
        await asyncio.sleep(0.12)
        r = REC
        if r is None or not r.recording or time.time() - r.last_frame < 0.2:
            continue
        try:
            ts = time.time()
            shot = await CDPI.call("Page.captureScreenshot", format="jpeg", quality=88)
            if REC is r:
                r.add_frame(shot["data"], ts)
        except Exception:
            pass


async def main(keys):
    global CDPI
    prof = HERE / "rec" / "chrome-profile"
    shutil.rmtree(prof, ignore_errors=True)
    proc = subprocess.Popen([CHROME, "--headless=new", f"--remote-debugging-port={PORT}", f"--user-data-dir={prof}",
                             "--no-first-run", "--hide-scrollbars", "--mute-audio", "--autoplay-policy=no-user-gesture-required",
                             "--window-size=1920,1080", "about:blank"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        for _ in range(60):
            try:
                tabs = json.load(urllib.request.urlopen(f"http://127.0.0.1:{PORT}/json"))
                break
            except Exception:
                time.sleep(0.25)
        url = [t for t in tabs if t["type"] == "page"][0]["webSocketDebuggerUrl"]
        async with websockets.connect(url, max_size=200_000_000) as ws:
            CDPI = CDP(ws)
            CDPI.handlers["Page.screencastFrame"] = lambda p: REC and REC.on_frame(CDPI, p)
            CDPI.handlers["Runtime.bindingCalled"] = lambda p: REC and REC.on_binding(p)
            await CDPI.call("Page.enable")
            await CDPI.call("Runtime.enable")
            await CDPI.call("Runtime.addBinding", name="__emit")
            await CDPI.call("Emulation.setDeviceMetricsOverride", width=1920, height=1080, deviceScaleFactor=1, mobile=False)
            asyncio.create_task(keepalive())
            for k in keys:
                print(f"== recording {k}")
                try:
                    await CDPI.call("Page.stopScreencast")
                except Exception:
                    pass
                await CDPI.call("Page.startScreencast", format="jpeg", quality=88, maxWidth=1920, maxHeight=1080, everyNthFrame=1)
                if k == "operator":
                    await operator_scene()
                else:
                    await scene(k)
    finally:
        proc.terminate()


if __name__ == "__main__":
    asyncio.run(main(sys.argv[2:]))
