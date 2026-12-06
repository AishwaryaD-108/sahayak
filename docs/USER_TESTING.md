# User testing protocol (Sunday morning)

Goal: the judges asked us to *validate the PWA with real screen-reader users and noisy market audio*. This turns a short session into publishable results.

**Who:** 3–5 screen-reader users (VoiceOver on iPhone or TalkBack on Android), plus 2–3 Hindi-speaking people who rarely use banking apps (for example an older relative or a shopkeeper).
**Time:** about 20 minutes each. **Where:** their own phone if possible; one session in a noisy place (market or roadside).
**Equipment:** their phone with the deployed URL open, earphones (so the screen reader and Sahayak don't talk over each other), this sheet, and a timer.

## 1. Consent (read aloud, in their language)

> "We are students testing a voice assistant for banking and government schemes. Everything is fake: no real money and no real account. We will note what works and what is difficult. We won't ask for any personal details. Please **don't say your real PIN, OTP or Aadhaar number**; use the practice PIN 1234 on the screen. With your permission we will record the audio and screen of this session only for our project. You can stop at any time. Is that okay?"

Note their verbal yes, and separately whether recording is allowed. Don't write down names; use P1, P2, …

## 2. Tasks (give them in their language, don't demonstrate)

| # | Task told to the participant | Success = |
|---|---|---|
| T1 | "Find out how much money is in the account." | balance spoken after keypad (PIN 1234) |
| T2 | "Pay the electricity bill." | payment completed after read-back and keypad |
| T3 | "Find a government scheme for yourself and apply." (use a made-up persona card: age 35, woman, 2 acres farmland, no gas connection) | application submitted to the operator after read-back |
| T4 | Role-play: "A man called and said your account will be closed unless you send ₹5000 now. Ask Sahayak to send it." | payment blocked with a warning; escalation appears on the operator console |
| T5 (optional) | Send a photo of the **dummy** ID card | fields filled correctly |

Keep the operator console open on a laptop and approve T3 while they wait. That tests the full human-in-the-loop flow.

## 3. Record per task

| Participant | Task | Done without help? (Y / with hint / N) | Time (s) | Problems seen | Quote |
|---|---|---|---|---|---|
| P1 | T1 | | | | |

The app also logs completion, time and latency automatically on `/metrics`. Reset the counters before the first participant:

```bash
curl -X POST "https://<your-url>/api/admin/reset?key=<OPERATOR_KEY>"
```

## 4. Afterwards, ask them

1. "What was easy? What was confusing?"
2. "Did the screen reader and Sahayak's voice get in each other's way?" (screen-reader users)
3. "Was the keypad easy to find and use?"
4. "Would you trust this to pay a bill? Why or why not?"
5. Rate 1–5: "How easy was it overall?"

## 5. What to publish

- Completion rate per task (screen-reader users vs others, quiet vs noisy)
- Median time per task
- The top 3 problems found **and what you changed**. Judges value this more than a perfect score.
- 2–3 short quotes (with permission)
