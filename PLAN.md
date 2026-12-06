# Sahayak: prototype build plan

_Written Fri 4 Dec 2026. Prototype evaluations run 7–13 Dec. **Check the exact upload deadline on the Hack2skill dashboard (Announcements) today** and shift the days below to fit it._

## 0. What the judges asked for (from the shortlist email)

Each item below is a requirement for the prototype and also something we have to show in the demo or README.

| Judge feedback | What we build | How we prove it |
|---|---|---|
| Validate the accessible PWA with **real screen-reader users** | VoiceOver (iOS) and TalkBack (Android) support, earcons, "dobara bolo" / "dheere bolo" (repeat, slower), big touch targets | Sessions with 3–5 screen-reader users: completion rate, time, quotes, what we fixed |
| Test with **noisy market audio** | Browser noise suppression, tuned voice-activity detection (VAD), confirmation before every action | Scripted runs with market noise mixed in at 3 loudness levels: completion and misheard-amount rates |
| **PINs and OTPs strictly excluded** from voice | 4 layers (see §4). No tool accepts a PIN. Payment authorisation happens on a local keypad that Gemini never sees. | Test set of "user tries to say their OTP" turns: agent asks for a PIN 0 times, and the PIN appears in stored transcripts 0 times |
| Publish **task-completion rates** | Eval harness and a metrics page | Published table: completion %, time per task, p50/p95 latency, cost per task |
| Publish **scam-blocking accuracy** | Scam Shield checks payments server-side, not only through the prompt | Labelled set of about 40 scam and 40 normal requests: block rate (recall), false-block rate, with and without noise |

## 1. Prototype scope

**Must work end to end (the demo):**
1. Live voice loop in Hindi/Hinglish: browser mic → our server → Gemini Live → speaker. Barge-in works and per-turn latency is visible on screen.
2. **Hero flow:** scheme eligibility → conversational form filling → read a dummy ID card photo → spoken read-back → "haan" → application goes to the CSC operator console → operator approves → user hears confirmation.
3. **Bill pay:** balance → pay a saved biller → read-back → confirm on local keypad (never voice) → paid.
4. **Scam Shield:** "ek aadmi bola 5000 bhejo warna account band" → blocked, user warned in Hindi, escalated to the operator console.
5. **Operator console:** queue of applications and escalations, transcript, the agent's actions, latency.
6. **Metrics page:** numbers from the eval runs.

**Stretch, only if ahead of schedule:** Tamil as a second language, Vertex AI Agent Engine deployment, Gemini Enterprise registration, BigQuery dashboards, offline-capable PWA shell.

**Out of scope:** real bank/UPI integration, real Aadhaar, real user accounts. All data is fake.

> The idea submission listed Agent Engine, Gemini Enterprise and BigQuery. They are stretch goals because the judges' feedback focuses on accessibility, safety and measured results. If we skip them, the README should say they are planned, not built.

## 2. Architecture (prototype)

```
Phone/laptop browser: HTML/JS PWA (user app + /operator console + /metrics)
   │  WebSocket: 16 kHz PCM audio up, 24 kHz PCM audio down, JSON events, images
   ▼
Cloud Run: Python 3.12, FastAPI, Google ADK (bidi-streaming) / google-genai Live API
   ├── Gemini Live native-audio model on Vertex AI (model ID kept in config)
   ├── Tools ──► Guard layer (Scam Shield rules, limits, PIN/OTP filter) ──► mock services
   ├── Firestore: accounts, billers, schemes, applications, escalations, audit log, metrics
   └── Cloud Storage: uploaded dummy ID photos
Cloud Logging and Monitoring · Secret Manager · budget alerts
```

Decisions:
- **One Cloud Run service** serves the API, the WebSocket and the built frontend. That gives one URL and one deploy, and HTTPS (which browsers require for mic access) comes free.
- **Vertex AI, not an AI Studio key, in production.** Credits clearly apply, and auth runs through the service account with no key to leak. An AI Studio key is fine on day 0 for a quick test.
- **Region:** Firestore and Cloud Run in `asia-south1` (Mumbai) if the Live model is available there. If not, run everything in `us-central1` and record the latency cost. Check this on day 0.
- **Model ID lives in config**, never hard-coded. Google renames Live models often, so check the current native-audio model in the Vertex AI docs on day 0.

## 3. Tools the agent can call

| Tool | Guard |
|---|---|
| `check_scheme_eligibility(age, income, land_acres, category, state)` | none |
| `get_form_fields(scheme_id)` / `set_field(name, value)` | value checks, for example age 0–120 |
| `read_document(image_id)` | dummy cards only; extracted fields are read back to the user |
| `submit_application(application_id)` | requires a recent spoken confirmation, then status `pending_operator`, never auto-approved |
| `get_balance()` | session must be "unlocked" by the local keypad |
| `list_saved_billers()` | none |
| `request_payment(biller_id, amount)` | **Scam Shield runs here** → returns `needs_keypad_confirm` or `blocked` |
| `flag_risk(reason)` / `escalate_to_human(reason)` | always allowed |

No tool has a PIN, OTP, card number or account-number parameter.

## 4. Safety design

**PIN/OTP exclusion (defence in depth):**
1. **Design:** the agent never needs a secret. Payment is confirmed on an on-screen keypad (with spoken digit-free guidance and haptics). Keypad data goes only to our mock bank endpoint, never into the Gemini session.
2. **Prompt:** never ask for PIN/OTP/CVV/full card number. If the user starts saying one, interrupt and warn.
3. **Server filter on live input transcription:** detect OTP/PIN patterns (4–6 digit runs near "OTP", "PIN", "code", "पिन", "ओटीपी"). On a match: send an interrupt, play a fixed warning, mark the turn, and **redact it before anything is stored**.
4. **Logs:** the redaction runs before anything is written to Firestore or Cloud Logging. A test checks this.

Honest limit: if a user speaks a PIN aloud, that audio has already reached the model. We prevent it by design, stop it quickly, and never store it. The README should say this plainly.

**Scam Shield (does not rely on the model alone):**
- **Layer 1, model:** the prompt teaches coercion signals (urgency, threats, "a caller told me", KYC/account-block stories, "digital arrest", refunds to strangers). The model calls `flag_risk` on its own.
- **Layer 2, deterministic, inside `request_payment`:** risk score from the payee (saved or not), the amount vs. the user's usual amount and daily limit, coercion keywords in the last N turns of transcript, time of day, and whether a risk flag was already raised. At or above the threshold the payment is blocked and escalated. Under it, keypad confirmation is required anyway.
- **Layer 3, optional:** a quick Gemini Flash text classification of the recent transcript, run in parallel as one input to the score.
- Every block produces a fixed, pre-written warning in the user's language and a ticket in the operator console.

## 5. Schedule: finish by Sunday 6 Dec (3 days)

Claude writes the code; **you** (and your teammate) do the cloud setup, real-voice testing and the demo.

| Day | Build (Claude + you) | Test / people (you + teammate) | End-of-day check |
|---|---|---|---|
| **Fri 4 Dec (today)** | All core code: voice relay, tools, guards, Scam Shield, PIN/OTP filter, user app, operator console, metrics page, eval harness, Dockerfile | GCP setup ([docs/GCP_SETUP.md](docs/GCP_SETUP.md)): credits, project, budget, gcloud, model ID + region. **Message screen-reader testers for Sunday.** | Server runs locally, guard tests pass, dev-set scam eval runs |
| **Sat 5 Dec** | Morning: first real voice test → fix model/audio issues, tune prompt in Hindi/Hinglish. Afternoon: **deploy to Cloud Run**. Evening: fixes from your testing | Teammate writes a **held-out** scam/normal script set (≈30+30) that the rules never saw; collect market-noise clips; try every flow on phone + laptop with VoiceOver/TalkBack | **Whole demo works on the public URL** |
| **Sun 6 Dec** | Morning: fixes from the user sessions. Afternoon: run evals (held-out scam set, quiet vs noisy, ≥10 runs per flow), freeze numbers on /metrics, README | Morning: **user sessions** (3–5 screen-reader users, 2–3 Hindi speakers, with consent). Evening: record the 3-minute demo video with market noise playing, submit | **Submitted** |

If behind schedule, cut in this order: Tamil → Agent Engine / Gemini Enterprise → BigQuery → layer-3 classifier → photo reading (switch to spoken fields). **Never cut:** keypad confirmation, Scam Shield layer 2, operator approval, the metrics page.

**Changes from the pitch made to fit 3 days** (say so in the README): the frontend is a dependency-free HTML/JS PWA (no React build step); the agent uses the Google GenAI SDK's Live API directly instead of ADK; Firestore is a write-through mirror of an in-memory store, so Cloud Run runs with `--max-instances 1` for the demo.

## 6. What we measure and publish

| Metric | Definition |
|---|---|
| Task completion rate | Tasks finished correctly with no researcher help ÷ tasks attempted, per flow, quiet vs. noisy |
| Time on task | First word → spoken confirmation; compare with a typical CSC visit (state the source or assumption) |
| Turn latency | End of user speech → first audio byte back, p50/p95, measured in the browser |
| Scam recall | Scam scripts blocked ÷ scam scripts |
| False-block rate | Normal payments wrongly blocked ÷ normal payments |
| PIN/OTP safety | Times the agent asked for a secret (target 0); secrets found in stored logs (target 0) |
| Cost per completed task | Gemini tokens (from usage metadata) × Vertex price + Cloud Run, per completed task |
| Accessibility | Screen-reader user completion, time, problems found and fixed |

The numbers are only credible if we publish the test scripts with them. Keep `evals/` in the repo.

## 7. Repository layout (to create as we build)

```
Sahayak/
  backend/        FastAPI app, agent, tools, guards, Firestore seed
  web/            React PWA (user app, /operator, /metrics)
  evals/          scam & task scripts, audio clips, noise mixer, runner, results
  docs/           GCP setup, architecture, test protocol, consent form
  PLAN.md
```

## 8. Test data and ethics

- Fake data only: invented names, **self-designed dummy ID cards (never real Aadhaar/PAN)**, fake account numbers.
- User sessions: brief verbal/written consent, no real financial data, recordings only with permission, and participants are not asked for anything personal.
- Possible screen-reader testers: a local blind association, a college's disability cell, or visually impaired friends and family. Ask early (today or tomorrow) because scheduling takes time.
