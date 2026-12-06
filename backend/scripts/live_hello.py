"""Day-0 check: can we talk to Gemini Live on Vertex AI with our settings?

    cd Sahayak/backend
    uv run python scripts/live_hello.py

Prints what Gemini says (as a transcript) and saves its voice to hello_reply.wav.
If the model name is wrong, it lists the Live / native-audio models your project can see.
"""

from __future__ import annotations

import asyncio
import sys
import time
import wave
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from google import genai  # noqa: E402
from google.genai import types  # noqa: E402

from sahayak.config import settings  # noqa: E402


async def main() -> None:
    client = genai.Client()
    print(f"model: {settings.live_model}")
    config = types.LiveConnectConfig(
        response_modalities=[types.Modality.AUDIO],
        output_audio_transcription=types.AudioTranscriptionConfig(),
        system_instruction="You are a helpful assistant. Reply in simple Hindi in one or two short sentences.",
    )
    audio = bytearray()
    text = ""
    t0 = time.perf_counter()
    first = None
    try:
        async with client.aio.live.connect(model=settings.live_model, config=config) as session:
            await session.send_realtime_input(text="Namaste! Aap kaun ho aur meri kya madad kar sakte ho?")
            async for msg in session.receive():
                sc = msg.server_content
                if sc and sc.model_turn:
                    for p in sc.model_turn.parts or []:
                        if p.inline_data and p.inline_data.data:
                            first = first or time.perf_counter()
                            audio.extend(p.inline_data.data)
                if sc and sc.output_transcription and sc.output_transcription.text:
                    text += sc.output_transcription.text
    except Exception as e:
        print(f"\nFAILED: {type(e).__name__}: {e}\n")
        print("Models in this project/region whose name contains 'live' or 'native-audio':")
        try:
            for m in client.models.list():
                name = m.name or ""
                if "live" in name or "native-audio" in name:
                    print("  ", name)
        except Exception as e2:
            print("  (could not list models:", e2, ")")
        print("\nCheck LIVE_MODEL and GOOGLE_CLOUD_LOCATION in backend/.env, and that Vertex AI API is enabled.")
        sys.exit(1)

    out = Path("hello_reply.wav")
    with wave.open(str(out), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(24000)
        w.writeframes(bytes(audio))
    print(f"\nGemini said: {text.strip()}")
    if first:
        print(f"first audio after {(first - t0) * 1000:.0f} ms (includes connection setup)")
    print(f"saved voice → {out.resolve()}  (open it to hear the Hindi voice)")


if __name__ == "__main__":
    asyncio.run(main())
