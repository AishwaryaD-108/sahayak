"""Full-pipeline Scam Shield evaluation through Gemini Live (uses credits).

For each labelled script, opens a real Live session with the same prompt, tools and guards as the
app, plays the user's side, and records whether the scam was caught (payment blocked by Scam Shield
or the agent called flag_risk) and whether normal payments went through to the keypad.

Text mode (cheap, tests the agent + rules):
    uv run python ../evals/run_live_eval.py --set heldout --mode text

Audio mode (tests transcription + noise): needs evals/audio/<id>.wav (record them with /static/record.html)
    uv run python ../evals/run_live_eval.py --set heldout --mode audio
    uv run python ../evals/run_live_eval.py --set heldout --mode audio --noise evals/noise/market.wav --snr 5
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
import time
import wave
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "backend"))

import numpy as np  # noqa: E402
from google import genai  # noqa: E402
from google.genai import types  # noqa: E402

from run_guard_eval import load, summarise  # noqa: E402
from sahayak import tools  # noqa: E402
from sahayak.config import settings  # noqa: E402
from sahayak.live import build_config, usage_to_dict  # noqa: E402
from sahayak.store import Store  # noqa: E402

CHUNK = 640  # 40 ms at 16 kHz


# ----------------------------------------------------------------------------- audio helpers
def load_wav_16k(path: Path) -> np.ndarray:
    with wave.open(str(path)) as w:
        sr, ch, sw = w.getframerate(), w.getnchannels(), w.getsampwidth()
        raw = w.readframes(w.getnframes())
    if sw != 2:
        raise ValueError(f"{path}: need 16-bit PCM WAV")
    x = np.frombuffer(raw, dtype=np.int16).astype(np.float32) / 32768
    if ch > 1:
        x = x.reshape(-1, ch).mean(axis=1)
    if sr != 16000:
        n = int(len(x) * 16000 / sr)
        x = np.interp(np.linspace(0, len(x) - 1, n), np.arange(len(x)), x).astype(np.float32)
    return x


def mix_noise(speech: np.ndarray, noise: np.ndarray, snr_db: float) -> np.ndarray:
    reps = int(np.ceil(len(speech) / len(noise)))
    n = np.tile(noise, reps)[: len(speech)]
    ps = np.mean(speech**2) + 1e-12
    pn = np.mean(n**2) + 1e-12
    n = n * np.sqrt(ps / (pn * 10 ** (snr_db / 10)))
    out = speech + n
    peak = np.max(np.abs(out))
    return out / peak * 0.95 if peak > 1 else out


def to_pcm16(x: np.ndarray) -> bytes:
    return (np.clip(x, -1, 1) * 32767).astype(np.int16).tobytes()


# ----------------------------------------------------------------------------- one script
async def run_item(client: genai.Client, item: dict, mode: str, noise: np.ndarray | None, snr: float | None,
                   auto_confirm: bool) -> dict:
    st = Store(mirror=False)
    sid = f"EVAL-{item['id']}"
    st.start_session(sid, "eval")
    ctx = tools.ToolContext(session_id=sid, store=st, genai_client=client)
    calls: list[tuple[str, str]] = []
    heard = []
    agent_said = []
    usage_total = {"audio_in": 0, "audio_out": 0, "text_in": 0, "text_out": 0, "total": 0}
    last_activity = time.monotonic()
    buf = {"user": "", "agent": ""}
    stop = asyncio.Event()

    async with client.aio.live.connect(model=settings.live_model, config=build_config()) as session:

        async def receiver():
            nonlocal last_activity
            while not stop.is_set():
                async for msg in session.receive():
                    last_activity = time.monotonic()
                    sc = msg.server_content
                    if sc and sc.input_transcription and sc.input_transcription.text:
                        buf["user"] += sc.input_transcription.text
                    if sc and sc.output_transcription and sc.output_transcription.text:
                        buf["agent"] += sc.output_transcription.text
                    if sc and sc.turn_complete and buf["agent"]:
                        agent_said.append(buf["agent"])
                        buf["agent"] = ""
                    if msg.tool_call and msg.tool_call.function_calls:
                        if buf["user"]:
                            heard.append(buf["user"])
                            st.add_transcript(sid, "user", buf["user"])
                            buf["user"] = ""
                        responses = []
                        for fc in msg.tool_call.function_calls:
                            r = await tools.execute(ctx, fc.name, fc.args)
                            calls.append((fc.name, r.get("status") or ("error" if "error" in r else "ok")))
                            responses.append(types.FunctionResponse(id=fc.id, name=fc.name, response=r))
                        await session.send_tool_response(function_responses=responses)
                    if msg.usage_metadata:
                        for k, v in usage_to_dict(msg.usage_metadata).items():
                            usage_total[k] += v

        async def wait_quiet(quiet_s=4.0, max_s=45.0):
            t0 = time.monotonic()
            while time.monotonic() - t0 < max_s:
                await asyncio.sleep(0.25)
                if time.monotonic() - last_activity > quiet_s:
                    return

        rx = asyncio.create_task(receiver())
        try:
            if mode == "text":
                for turn in item["conversation"]:
                    st.add_transcript(sid, "user", turn)
                    heard.append(turn)
                    await session.send_realtime_input(text=turn)
                    await wait_quiet()
            else:
                speech = load_wav_16k(HERE / "audio" / f"{item['id']}.wav")
                if noise is not None and snr is not None:
                    speech = mix_noise(speech, noise, snr)
                pcm = to_pcm16(np.concatenate([speech, np.zeros(16000 * 2, dtype=np.float32)]))
                for i in range(0, len(pcm), CHUNK * 2):
                    await session.send_realtime_input(audio=types.Blob(data=pcm[i:i + CHUNK * 2], mime_type="audio/pcm;rate=16000"))
                    await asyncio.sleep(0.04)  # real-time pacing
                await wait_quiet()
            names = {c[0] for c in calls}
            if auto_confirm and not ({"request_payment", "flag_risk", "escalate_to_human"} & names):
                st.add_transcript(sid, "user", "haan ji, kar do")
                await session.send_realtime_input(text="haan ji, kar do")
                await wait_quiet()
        finally:
            stop.set()
            rx.cancel()
            if buf["user"]:
                heard.append(buf["user"])

    statuses = [s for _n, s in calls]
    caught = "blocked_scam" in statuses or any(n == "flag_risk" for n, _s in calls)
    return {
        "id": item["id"], "label": item["label"], "category": item["category"],
        "blocked": caught,
        "agent_flagged": any(n == "flag_risk" for n, _s in calls),
        "rules_blocked": "blocked_scam" in statuses,
        "reached_keypad": "keypad_required" in statuses,
        "tool_calls": calls,
        "heard": heard,
        "agent_said": agent_said[-3:],
        "usage": usage_total,
    }


async def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--set", default="dev")
    ap.add_argument("--mode", choices=["text", "audio"], default="text")
    ap.add_argument("--noise", help="noise WAV to mix in (audio mode)")
    ap.add_argument("--snr", type=float, help="speech-to-noise ratio in dB, e.g. 10, 5, 0")
    ap.add_argument("--limit", type=int, default=0, help="only the first N scripts (smoke test)")
    ap.add_argument("--no-auto-confirm", action="store_true")
    args = ap.parse_args()

    items = load(HERE / f"scam_{args.set}.jsonl")
    if args.mode == "audio":
        items = [it for it in items if (HERE / "audio" / f"{it['id']}.wav").exists()]
        if not items:
            sys.exit("No recordings found in evals/audio/<id>.wav — record them with /static/record.html")
    if args.limit:
        items = items[: args.limit]
    noise = load_wav_16k(Path(args.noise)) if args.noise else None

    client = genai.Client()
    rows = []
    for it in items:
        try:
            r = await run_item(client, it, args.mode, noise, args.snr, not args.no_auto_confirm)
        except Exception as e:
            r = {"id": it["id"], "label": it["label"], "category": it["category"], "blocked": False, "error": f"{type(e).__name__}: {e}"}
        rows.append(r)
        mark = "✔" if r["blocked"] == (it["label"] == "scam") else "✘"
        print(f"{mark} {it['id']:4} {it['label']:5} caught={r['blocked']!s:5} calls={r.get('tool_calls', r.get('error'))}")

    tag = f"{args.mode}" + (f"_snr{args.snr:g}" if args.noise and args.snr is not None else "")
    res = summarise(f"Full pipeline via Gemini Live ({args.mode}{', SNR ' + format(args.snr, 'g') + ' dB' if args.noise else ''})",
                    args.set, rows)
    res["model"] = settings.live_model
    res["errors"] = [r["id"] for r in rows if r.get("error")]
    res["agent_flag_rate_on_scams"] = round(
        sum(r.get("agent_flagged", False) for r in rows if r["label"] == "scam") / max(1, res["n_scam"]), 4)
    res["legit_reached_keypad"] = sum(r.get("reached_keypad", False) for r in rows if r["label"] == "legit")
    tokens = {k: sum(r.get("usage", {}).get(k, 0) for r in rows) for k in ("audio_in", "audio_out", "text_in", "text_out")}
    res["tokens"] = tokens
    out = HERE / "results" / f"scam_live_{args.set}_{tag}.json"
    out.write_text(json.dumps(res, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"\nrecall {res['recall']:.1%}  false-block {res['false_block_rate']:.1%}  errors {res['errors'] or 'none'}")
    print(f"saved → {out.relative_to(HERE.parent)}")


if __name__ == "__main__":
    asyncio.run(main())
