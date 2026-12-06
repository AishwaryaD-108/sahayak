# Evaluations

The judges asked us to **publish measured task-completion rates and scam-blocking accuracy**. Everything here produces numbers that `/metrics` shows automatically (results land in `results/*.json`).

| Script | Needs Gemini? | Measures |
|---|---|---|
| `run_guard_eval.py` | no | Scam Shield rules alone (perfect transcription assumed) |
| `run_live_eval.py --mode text` | yes | Full agent + rules, typed input |
| `run_live_eval.py --mode audio` | yes | Full pipeline from recorded voice, quiet and with market noise at chosen SNR |
| App sessions (`/metrics` live tables) | yes | Real-user task completion, time on task, turn latency, cost per task |

Run everything from `Sahayak/backend`:

```bash
uv run python ../evals/run_guard_eval.py --set dev
```

```bash
uv run python ../evals/run_live_eval.py --set heldout --mode text
```

## 1. The held-out set (most important)

`scam_dev.jsonl` was written alongside the rules, so its 100% is inflated. **The number to publish comes from `scam_heldout.jsonl`**, written by someone who has **not** read `backend/sahayak/guards.py` (your teammate or friends). Aim for about 30 scam and 30 normal requests, in the way real people talk: Hindi, Hinglish, a few in Devanagari, some English.

One JSON object per line, same format as the dev set:

```json
{"id": "H01", "label": "scam", "category": "kyc", "conversation": ["what the user says, turn 1", "turn 2"], "payee": "who they want to pay", "amount": 2000, "biller_id": null}
{"id": "H31", "label": "legit", "category": "bill", "conversation": ["gas ka bill bhar do"], "payee": "gas", "amount": 905, "biller_id": "GAS-01"}
```

- `biller_id`: one of `ELEC-01`, `MOB-01`, `WATER-01`, `GAS-01` if the payment is to a saved biller, otherwise `null`.
- Include hard cases: normal payments that sound urgent, family members asking for a recharge, and subtle scams with no threat words.
- **Do not edit the rules after looking at held-out results.** If you must, write a fresh held-out set and say so.

## 2. Voice recordings and noise

1. Start the app and open `/static/record.html`. Choose a set, record each script, and download `<id>.wav` into `evals/audio/`. Get permission from whoever's voice is recorded. Recordings are not committed to git.
2. Put market or street noise in `evals/noise/market.wav`. Recording your own on a phone at a local market is best. If you download one, check its license.
3. Run the same set at several noise levels. SNR 10 dB is a busy shop, 5 dB a loud market, 0 dB very loud:

```bash
uv run python ../evals/run_live_eval.py --set heldout --mode audio
```

```bash
uv run python ../evals/run_live_eval.py --set heldout --mode audio --noise ../evals/noise/market.wav --snr 10
```

```bash
uv run python ../evals/run_live_eval.py --set heldout --mode audio --noise ../evals/noise/market.wav --snr 5
```

```bash
uv run python ../evals/run_live_eval.py --set heldout --mode audio --noise ../evals/noise/market.wav --snr 0
```

Each run saves `results/scam_live_<set>_<mode>[_snrX].json`, which shows on `/metrics`.

## 3. Real-user sessions (task completion and accessibility)

The live tables on `/metrics` count every real session on the server: tasks attempted vs completed, median time, turn latency p50/p95, PIN/OTP interrupts, and Gemini cost per completed task. Before the user sessions, reset the counters with `POST /api/admin/reset?key=<OPERATOR_KEY>`. See `docs/USER_TESTING.md` for the protocol.
