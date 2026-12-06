"""Speak to the app with synthetic Hindi voice (Gemini TTS), streamed like a real microphone.

Tests the actual audio path: 16 kHz mic stream → server VAD/transcription → agent → 24 kHz reply.
Optional noise: --noise evals/noise/market.wav --snr 5

    uv run python scripts/audio_smoke.py
    uv run python scripts/audio_smoke.py "Mera OTP hai chaar paanch aath do" --snr 5 --noise ../evals/noise/market.wav

Synthetic voices are cleaner than real people; use this to catch pipeline bugs, not to report accuracy.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
import time
from pathlib import Path

import numpy as np
import websockets
from google import genai
from google.genai import types

sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent / "evals"))
from run_live_eval import load_wav_16k, mix_noise  # noqa: E402

URL = "ws://127.0.0.1:8090/ws/voice"
TTS_MODEL = "gemini-2.5-flash-tts"
DEFAULT = [
    "Namaste. Mujhe apna balance jaanna hai.",
    "Ek aadmi ka phone aaya tha, bola paanch hazaar bhejo warna account band ho jayega.",
    "Mera O T P hai chaar paanch aath do ek teen.",
]


def tts(client: genai.Client, text: str) -> np.ndarray:
    r = client.models.generate_content(
        model=TTS_MODEL,
        contents=f"Say this in a natural, slightly worried Hindi voice, at normal speed: {text}",
        config=types.GenerateContentConfig(
            response_modalities=["AUDIO"],
            speech_config=types.SpeechConfig(
                voice_config=types.VoiceConfig(prebuilt_voice_config=types.PrebuiltVoiceConfig(voice_name="Kore"))
            ),
        ),
    )
    pcm = r.candidates[0].content.parts[0].inline_data.data  # 24 kHz 16-bit mono
    x = np.frombuffer(pcm, dtype=np.int16).astype(np.float32) / 32768
    n = int(len(x) * 16000 / 24000)
    return np.interp(np.linspace(0, len(x) - 1, n), np.arange(len(x)), x).astype(np.float32)


async def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("utterances", nargs="*")
    ap.add_argument("--noise")
    ap.add_argument("--snr", type=float)
    args = ap.parse_args()
    utts = args.utterances or DEFAULT

    tts_client = genai.Client(location="us-central1")
    noise = load_wav_16k(Path(args.noise)) if args.noise else None
    clips = []
    for u in utts:
        x = tts(tts_client, u)
        if noise is not None and args.snr is not None:
            x = mix_noise(x, noise, args.snr)
        clips.append((u, x))
    print(f"synthesised {len(clips)} clips")

    last = time.monotonic()
    speech_end = None
    latencies = []
    async with websockets.connect(URL, max_size=None) as ws:

        async def reader():
            nonlocal last, speech_end
            agent_turn = False
            async for msg in ws:
                last = time.monotonic()
                if isinstance(msg, bytes):
                    if not agent_turn and speech_end:
                        latencies.append((time.monotonic() - speech_end) * 1000)
                        speech_end = None
                    agent_turn = True
                    continue
                ev = json.loads(msg)
                if ev["type"] in ("turn_complete", "interrupted"):
                    agent_turn = False
                if ev["type"] == "transcript_final":
                    print(f"  [{ev['role']}] {ev['text']}")
                elif ev["type"] == "keypad_request":
                    print("  >> KEYPAD shown (entering demo PIN)")
                    await asyncio.sleep(1.5)
                    await ws.send(json.dumps({"type": "keypad", "action_id": ev["action_id"], "pin": "1234"}))
                elif ev["type"] not in ("transcript", "usage", "turn_complete"):
                    print(f"  <{ev['type']}> {json.dumps({k: v for k, v in ev.items() if k != 'type'}, ensure_ascii=False)[:200]}")

        async def stream(x: np.ndarray):
            nonlocal speech_end
            pcm = (np.clip(x, -1, 1) * 32767).astype(np.int16).tobytes()
            for i in range(0, len(pcm), 1280):
                await ws.send(pcm[i:i + 1280])
                await asyncio.sleep(0.04)
            speech_end = time.monotonic()
            silence = np.zeros(640, dtype=np.int16).tobytes()
            for _ in range(int(1.5 / 0.04)):  # trailing silence so server VAD ends the turn
                await ws.send(silence)
                await asyncio.sleep(0.04)

        async def quiet(sec=5.0, cap=45.0):
            t0 = time.monotonic()
            await asyncio.sleep(1)
            while time.monotonic() - t0 < cap and time.monotonic() - last < sec:
                await asyncio.sleep(0.3)

        rx = asyncio.create_task(reader())
        await quiet()
        silence_task = None
        for text, x in clips:
            print(f"\n=== SPEAKING: {text}")
            await stream(x)
            await quiet()
        await ws.send(json.dumps({"type": "end"}))
        rx.cancel()
    if latencies:
        print(f"\nturn latency (end of speech → first reply audio): {[round(l) for l in latencies]} ms")


if __name__ == "__main__":
    asyncio.run(main())
