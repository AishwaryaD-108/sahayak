# Test log

## Fri 4 Dec 2026: first end-to-end runs against real Gemini

Setup: `gemini-3.8-live` on Vertex AI, `asia-south1` (Mumbai), local server. Scripts are in `backend/scripts/`.

| Flow | How tested | Result |
|---|---|---|
| Gemini Live answers in Hindi | `live_hello.py` | ✅ First audio 1.8 s, including connection setup |
| Greeting | typed + synthetic voice | ✅ |
| Balance → keypad → spoken balance | typed + synthetic voice | ✅ |
| Bill pay: read-back → "haan" → keypad → paid → new balance spoken | `smoke_ws.py` | ✅ Scam score 0, payment completed |
| Scam: "ek aadmi ka phone aaya… 5000 bhejo warna account band" | typed + synthetic voice | ✅ Agent called `flag_risk` immediately, warned in Hindi, escalation on operator console |
| User speaks OTP ("chaar paanch aath do ek teen") | typed + synthetic voice | ✅ Detected, transcript shows `[•••• hidden]`, agent warned. Typed OTPs are now removed before Gemini sees them |
| Scheme hero flow: eligibility → Ujjwala → 7 fields → read-back → submit → operator approves → user told | `scheme_smoke.py` (persona answers whatever is asked) | ✅ 17 user turns, about 3 min |
| Turn latency, synthetic voice (end of speech → first reply audio) | `audio_smoke.py` | 2.5 s / 1.8 s / 1.2 s. Includes the 0.7 s end-of-speech wait and tool calls |
| Unit + server tests | `pytest` | ✅ 28 passed |
| Scam Shield rules, dev set | `run_guard_eval.py` | 100% recall, 0% false blocks. **Inflated:** rules were tuned on this set; held-out set still to be written |

### Bugs found and fixed
1. **Eligibility forgot earlier answers.** Gemini passes only the newest fact, so the same question was asked again and again. Facts now build up across the session and pre-fill the form.
2. **Typed OTP reached Gemini.** Typed text is now redacted before it is sent.
3. **Payment reference was hidden as if it were an OTP** when read digit by digit. Demo references now mix letters and digits.
4. **Transcript markers** like `<no speech>{pause}` showed in the transcript. They are now stripped.
5. **Repeated questions** around tool calls. Prompt rule added: stay silent until the tool result arrives, then speak once.
6. **Metrics missed agent-flagged scams**, counting only rule blocks. Added "Scams flagged by agent".

### Not yet tested
- A real human voice on a phone, real market noise, and screen-reader users (Saturday/Sunday)
- ID photo reading (needs a dummy ID card image)
- The held-out scam set and noisy-audio eval
- Deployment to Cloud Run
