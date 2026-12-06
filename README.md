# Sahayak (सहायक)

**A voice-first banking and welfare-scheme assistant on the Gemini Live API, with a Scam Shield.**
For people who can't read screens or don't use English: speak in Hindi or Hinglish, interrupt freely, and Sahayak checks scheme eligibility, fills the form (including from an ID photo), checks your balance and pays saved bills. A CSC operator approves applications, and a Scam Shield stops coercion-driven payments.

Build with Google Gemini Hackathon · Open Innovation: Real-World Voice AI with Google Gemini · Team Prompt Wizards. **All accounts and data are fake.**

## Links

- **Try it:** https://sahayak-489509923273.asia-south1.run.app/m (allow the microphone; demo keypad PIN **1234**)
- **Demo video (2 min, Hindi + Tamil):** https://storage.googleapis.com/sahayak-demo-489509923273/Sahayak_Demo_2min.mp4
- **Full demo (6 min, adds a Tamil balance check):** https://storage.googleapis.com/sahayak-demo-489509923273/Sahayak_Demo_Full.mp4
- **Deck:** [Sahayak_Deck_Final.pdf](Sahayak_Deck_Final.pdf)

The videos are recordings of the real app with real Gemini Live replies. The user's side is a synthetic voice (Gemini TTS) fed in as the microphone, driven by a scripted simulated user; see [demo_video/tools](demo_video/tools). Waits while the simulated user prepares a line are trimmed, and every fast-forward is labelled on screen.

The public demo is capped (5 live sessions at once, 300 per day, 10 minutes each) to protect the hackathon credits.

## What's in the prototype

| Area | What it does | Where |
|---|---|---|
| Live voice | Browser mic → FastAPI WebSocket → Gemini Live native audio → speaker. Barge-in, input/output transcription, per-turn latency | `backend/sahayak/live.py`, `web/js/app.js` |
| Schemes | Eligibility for PM-KISAN, Ujjwala, APY, PMJJBY (simplified rules), one question at a time, conversational form filling, ID photo reading (Gemini Flash), spoken read-back required before submit | `backend/sahayak/tools.py` |
| Banking | Balance and saved-biller payments; **confirmation on an on-screen keypad that Gemini never sees**; daily limit; undo | `tools.py`, keypad in `web/index.html` |
| Scam Shield | Layer 1: the agent calls `flag_risk` on coercion signs. Layer 2: deterministic server rules score every payment and block at ≥ 50 or over the daily limit, then escalate | `backend/sahayak/guards.py` |
| PIN/OTP exclusion | No tool accepts a secret. Live transcripts are scanned: if a user starts saying a PIN/OTP/full ID, the server interrupts and warns, and redacts it before anything is stored | `guards.find_secrets`, `live.py` |
| Operator console | Applications to approve or reject, scam/risk/help escalations with signals and transcript, message the user through the agent, live activity feed | `/operator` |
| Metrics | Live task completion, time on task, latency p50/p95, scam blocks, PIN interrupts, Gemini cost per task, and offline/live eval results | `/metrics`, `evals/` |
| Accessibility | Hindi-first UI, earcons, big targets, haptics, Repeat/Slower/Human buttons, transcript screen-reader output off by default (so it doesn't talk over the agent), high contrast, dark mode, PWA | `web/` |

## Run it locally

Prerequisites: a Google Cloud project with Vertex AI enabled, `gcloud auth application-default login`, and [`uv`](https://docs.astral.sh/uv/).

```bash
cd Sahayak/backend
```

```bash
cp .env.example .env
```

Edit `.env`: set your project ID, region and the exact Live model ID from the Vertex AI docs. Then:

```bash
uv sync --extra firestore
```

```bash
uv run python scripts/live_hello.py
```

That checks Gemini Live answers in Hindi. If it fails, it lists the model names you can use. Then start the app:

```bash
uv run uvicorn sahayak.main:app --port 8080
```

Open http://localhost:8080 (user app), http://localhost:8080/m (mobile app: onboarding, tiles, secure keypad, call-aware Scam Shield, tester panel), http://localhost:8080/operator (key = `OPERATOR_KEY`), and http://localhost:8080/metrics. The demo keypad PIN is **1234**. Microphones work on `localhost`; on a phone you need the HTTPS Cloud Run URL.

Tests (no cloud needed):

```bash
uv run pytest -q
```

## Deploy to Cloud Run

```bash
./deploy.sh setup
```

```bash
./deploy.sh
```

This runs one instance (`--max-instances 1`) with session affinity, because the demo keeps state in memory and mirrors it to Firestore.

## Safety design in one paragraph

Sahayak never needs a secret, so it never asks for one: PINs go only into the on-screen keypad, are compared on the server, and are thrown away (they are not logged or stored, and they never enter the Gemini session). If a user starts saying a PIN or OTP anyway, the server spots it in the live transcription, interrupts with a fixed warning, and redacts it before storage. **Honest limit:** the spoken audio has already reached the model by then; we prevent it by design and stop it fast, but we can't un-hear it. Every payment passes through the Scam Shield rules in code, whatever the model decided. Scheme applications always need a spoken read-back, a clear "haan", and human operator approval.

## Differences from the idea submission (made to fit a 3-day build)

- The frontend is dependency-free HTML/JS, not React. The agent uses the Google GenAI SDK Live API directly, not ADK.
- Firestore is a write-through mirror, and Cloud Run runs a single instance.
- Languages: Hindi, Hinglish, English and Tamil, all run live with Gemini Live. Tamil covers the full safety path: spoken-OTP detection (Tamil number words in Tamil script or romanised), Scam Shield phrases, and the fixed warnings. Tamil scam dev set: 12/12 scams blocked, 0/12 normal payments blocked (`evals/scam_tamil.jsonl`, written alongside the rules).
- **Planned, not built:** Vertex AI Agent Engine deployment, Gemini Enterprise registration, BigQuery dashboards, sessions with screen-reader users, real-recording noise tests, a held-out scam set.

## What we learned

- **Nearby speech is the hard part of market noise.** In our recorded runs, clear vendor shouts were heard as the user and triggered replies (the PIN keypad still protected the payment). Crowd murmur and traffic did not cause problems.
- **The model jumps ahead.** Gemini sometimes tried to submit a form before reading it back; the server refuses until the full read-back, so this has to live in code, not the prompt.
- **Keep secrets out of the voice channel entirely.** A prompt rule is not enough; the keypad design is what makes PIN exclusion real.

## Repository

```
backend/sahayak/   config, guards (Scam Shield + secret filter), tools, prompt, live bridge, server, store, seed data
backend/tests/     unit + server tests
backend/scripts/   live_hello.py (day-0 check)
web/               user app, operator console, metrics, recorder, audio worklets, PWA files
evals/             labelled scam/normal scripts, offline + live runners, results
docs/              test log, user-testing protocol
demo_video/tools/  recorder (real app + Gemini Live, synthetic user voice) and video editor
```
