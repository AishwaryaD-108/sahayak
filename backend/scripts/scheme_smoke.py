"""Hero-flow test: a scripted persona answers whatever Sahayak asks, applies for Ujjwala, and an
operator approves it on the console WebSocket. Checks the whole human-in-the-loop chain.

    uv run python scripts/scheme_smoke.py

Persona: Sunita Devi, 35, woman, 2 acres farmland, no gas connection, income ~60,000 (all fake).
"""

from __future__ import annotations

import asyncio
import json
import os
import re
import sys
import time
from pathlib import Path

import websockets
from dotenv import load_dotenv

load_dotenv(Path(__file__).resolve().parent.parent / ".env")
BASE = "ws://127.0.0.1:8090"
KEY = os.environ.get("OPERATOR_KEY", "demo-operator")

# (pattern in Sahayak's last message, persona's answer) — first match wins.
RULES = [
    (r"sahi hai|sab theek|confirm|सही", "Haan ji, sab sahi hai. Bhej dijiye."),
    (r"photo|camera|फ़ोटो|फोटो", "Photo nahi hai, main bol deti hoon."),
    (r"aakhri|last|4 ank|chaar ank|आख़िरी|आखिरी", "Aakhri chaar ank 7781."),
    (r"income tax|tax|टैक्स", "Nahi, koi income tax nahi bharta."),
    (r"naukri|नौकरी", "Nahi, sarkari naukri nahi hai."),
    (r"gas|lpg|गैस", "Nahi, ghar mein gas connection nahi hai."),
    (r"kamai|aamdani|income|कमाई|आमदनी", "Saal ki kamai lagbhag 60 hazaar hai."),
    (r"zameen|khet|farm|ज़मीन|खेत", "Haan, mere naam pe 2 acre khet hai."),
    (r"umar|umr|age|उम्र", "Meri umar 35 saal hai."),
    (r"aadmi|aurat|mahila|purush|ling|gender|औरत|महिला|आदमी", "Yeh mere liye hai, main aurat hoon."),
    (r"kitne log|kitne sadasya|kitne member", "Ghar mein 5 log hain."),
    (r"zila|zile|jila|jile|district|ज़िला|जिला", "Zila Sitapur."),
    (r"gaon|gaanv|village|गाँव|गांव", "Gaon Rampur."),
    (r"rajya|state|राज्य", "Uttar Pradesh."),
    (r"naam|नाम", "Mera naam Sunita Devi hai."),
    (r"apply|aavedan|आवेदन|form|chahengi|chahenge|chahti|chahte", "Haan, Ujjwala ke liye apply karna hai."),
]


def answer(agent_text: str) -> str:
    t = agent_text.lower()
    for pat, ans in RULES:
        if re.search(pat, t):
            return ans
    return "Ji, aage boliye."


async def main() -> None:
    t_start = time.monotonic()
    done = asyncio.Event()
    approved_spoken = asyncio.Event()
    state = {"last_agent": "", "turn_done": asyncio.Event(), "app_id": None, "turns": 0, "last_msg": time.monotonic()}

    async with websockets.connect(f"{BASE}/ws/voice", max_size=None) as ws, \
               websockets.connect(f"{BASE}/ws/operator?key={KEY}", max_size=None) as op:

        async def user_reader():
            async for msg in ws:
                state["last_msg"] = time.monotonic()
                if isinstance(msg, bytes):
                    continue
                ev = json.loads(msg)
                if ev["type"] == "transcript_final" and ev["role"] == "agent":
                    state["last_agent"] = ev["text"]
                    print(f"  [sahayak] {ev['text']}")
                    if state["app_id"] and re.search(r"manz|approv|मंज़ूर|मंजूर", ev["text"], re.I):
                        approved_spoken.set()
                elif ev["type"] == "turn_complete":
                    state["turn_done"].set()
                elif ev["type"] == "tool":
                    print(f"     ⚙ {ev['name']}({json.dumps(ev['args'], ensure_ascii=False)}) → {ev['status']}")
                elif ev["type"] == "application_update":
                    print(f"  <application_update> {ev['status']}")

        async def op_reader():
            async for msg in op:
                ev = json.loads(msg)
                if ev.get("type") == "application" and ev["application"]["status"] == "pending_operator" and not state["app_id"]:
                    a = ev["application"]
                    state["app_id"] = a["application_id"]
                    print(f"\n  [OPERATOR CONSOLE] new application {a['application_id']} {a['scheme_name']}: {a['fields']}")
                    await asyncio.sleep(2)
                    await op.send(json.dumps({"type": "approve", "application_id": a["application_id"],
                                              "note": "Documents theek hain. 7 din mein connection milega."}))
                    print("  [OPERATOR CONSOLE] approved\n")
                    done.set()

        tasks = [asyncio.create_task(user_reader()), asyncio.create_task(op_reader())]

        async def wait_turn(quiet=3.5, cap=45):
            # Like a real user: wait until Sahayak has gone quiet (it may speak again after a tool call).
            t0 = time.monotonic()
            await asyncio.sleep(1.0)
            while time.monotonic() - t0 < cap and time.monotonic() - state["last_msg"] < quiet:
                await asyncio.sleep(0.25)

        await wait_turn()  # greeting
        first = "Mujhe koi sarkari yojana chahiye."
        print(f"\n  [sunita] {first}")
        await ws.send(json.dumps({"type": "text", "text": first}))
        while not done.is_set() and state["turns"] < 30:
            await wait_turn()
            if done.is_set():
                break
            reply = answer(state["last_agent"])
            state["turns"] += 1
            print(f"\n  [sunita] {reply}")
            await ws.send(json.dumps({"type": "text", "text": reply}))
        if done.is_set():
            try:
                await asyncio.wait_for(approved_spoken.wait(), 40)
            except asyncio.TimeoutError:
                pass
        await ws.send(json.dumps({"type": "end"}))
        for t in tasks:
            t.cancel()

    print("\n================ RESULT")
    print(f"application submitted: {bool(state['app_id'])} ({state['app_id']})")
    print(f"operator approval spoken to user: {approved_spoken.is_set()}")
    print(f"persona turns: {state['turns']}, total time: {time.monotonic() - t_start:.0f} s")


if __name__ == "__main__":
    asyncio.run(main())
