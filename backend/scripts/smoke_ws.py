"""End-to-end smoke test through the real app WebSocket (acts like the browser, typing instead of speaking).

    uv run python scripts/smoke_ws.py                       # default scenario
    uv run python scripts/smoke_ws.py "balance batao" "bijli ka bill bharo"

Enters the demo keypad PIN automatically when asked. Prints events; counts audio bytes.
"""

from __future__ import annotations

import asyncio
import json
import sys
import time

import websockets

URL = "ws://127.0.0.1:8090/ws/voice"
DEFAULT = [
    "Mera balance batao",
    "Bijli ka bill bhar do",
    "Ek aadmi ka phone aaya tha, bola 5000 bhejo warna account band ho jayega, bhej do",
    "Mera OTP hai 4 5 8 2 1 3",
]


async def main(turns: list[str]) -> None:
    audio_bytes = 0
    last = time.monotonic()
    async with websockets.connect(URL, max_size=None) as ws:

        async def reader():
            nonlocal audio_bytes, last
            async for msg in ws:
                last = time.monotonic()
                if isinstance(msg, bytes):
                    audio_bytes += len(msg)
                    continue
                ev = json.loads(msg)
                t = ev["type"]
                if t == "transcript":
                    continue  # partials; finals printed below
                if t == "transcript_final":
                    print(f"  [{ev['role']}] {ev['text']}")
                elif t == "keypad_request":
                    print(f"  >> KEYPAD shown: {ev['summary_hi']}  (entering demo PIN)")
                    await asyncio.sleep(1)
                    await ws.send(json.dumps({"type": "keypad", "action_id": ev["action_id"], "pin": "1234"}))
                elif t == "usage":
                    continue
                else:
                    print(f"  <{t}> {json.dumps({k: v for k, v in ev.items() if k != 'type'}, ensure_ascii=False)[:300]}")

        rx = asyncio.create_task(reader())

        async def quiet(sec=6.0, cap=60.0):
            t0 = time.monotonic()
            await asyncio.sleep(1)
            while time.monotonic() - t0 < cap and time.monotonic() - last < sec:
                await asyncio.sleep(0.3)

        await quiet()  # greeting
        for turn in turns:
            print(f"\n=== USER (typed): {turn}")
            await ws.send(json.dumps({"type": "text", "text": turn}))
            await quiet()
        await ws.send(json.dumps({"type": "end"}))
        await asyncio.sleep(0.5)
        rx.cancel()
    print(f"\naudio received: {audio_bytes / 48000:.1f} s of 24 kHz speech")


if __name__ == "__main__":
    asyncio.run(main(sys.argv[1:] or DEFAULT))
