"""In-memory demo state with an optional write-through mirror to Firestore.

Memory is the source of truth (so the demo runs on one Cloud Run instance with
--max-instances 1). With USE_FIRESTORE=1 every application, escalation, payment,
audit event and session metric is also written to Firestore for durability.
"""

from __future__ import annotations

import asyncio
import copy
import json
import logging
import time
import uuid
from pathlib import Path
from typing import Any, Optional

from .config import settings

log = logging.getLogger("sahayak.store")
SEED_PATH = Path(__file__).parent / "data" / "seed.json"


def now() -> float:
    return time.time()


def short_id(prefix: str) -> str:
    return f"{prefix}-{uuid.uuid4().hex[:6].upper()}"


class Store:
    def __init__(self, mirror: bool = False):
        self._seed = json.loads(SEED_PATH.read_text(encoding="utf-8"))
        self._mirror_enabled = mirror
        self._fs = None
        self._subscribers: set[asyncio.Queue] = set()
        self.reset()

    # ------------------------------------------------------------------ state
    def reset(self) -> None:
        self.account: dict = copy.deepcopy(self._seed["account"])
        self.account["spent_today"] = 0.0
        self.billers: dict[str, dict] = {b["biller_id"]: copy.deepcopy(b) for b in self._seed["billers"]}
        self.schemes: dict[str, dict] = {s["scheme_id"]: copy.deepcopy(s) for s in self._seed["schemes"]}
        self.applications: dict[str, dict] = {}
        self.escalations: dict[str, dict] = {}
        self.payments: dict[str, dict] = {}
        self.pending_auth: dict[str, dict] = {}
        self.sessions: dict[str, dict] = {}
        self.audit: list[dict] = []

    # ---------------------------------------------------------------- pub/sub
    def subscribe(self) -> asyncio.Queue:
        q: asyncio.Queue = asyncio.Queue(maxsize=500)
        self._subscribers.add(q)
        return q

    def unsubscribe(self, q: asyncio.Queue) -> None:
        self._subscribers.discard(q)

    def publish(self, event: dict) -> None:
        for q in list(self._subscribers):
            try:
                q.put_nowait(event)
            except asyncio.QueueFull:
                pass

    # ----------------------------------------------------------------- mirror
    def _mirror(self, collection: str, doc_id: str, data: dict) -> None:
        if not self._mirror_enabled:
            return
        try:
            if self._fs is None:
                from google.cloud import firestore  # lazy: optional dependency

                self._fs = firestore.Client()
            payload = json.loads(json.dumps(data, default=str))
            loop = asyncio.get_running_loop()
            loop.run_in_executor(None, lambda: self._fs.collection(collection).document(doc_id).set(payload))
        except RuntimeError:
            # No running loop (e.g. in a script): write synchronously.
            self._fs.collection(collection).document(doc_id).set(json.loads(json.dumps(data, default=str)))
        except Exception as e:  # never let the mirror break the conversation
            log.warning("firestore mirror failed: %s", e)

    # ------------------------------------------------------------------ audit
    def log_event(self, session_id: str, kind: str, **data: Any) -> dict:
        ev = {"id": short_id("EV"), "ts": now(), "session_id": session_id, "kind": kind, **data}
        self.audit.append(ev)
        if len(self.audit) > 5000:
            self.audit = self.audit[-4000:]
        self._mirror("audit", ev["id"], ev)
        self.publish({"type": "audit", "event": ev})
        return ev

    # ---------------------------------------------------------------- sessions
    def start_session(self, session_id: str, channel: str = "voice") -> dict:
        s = {
            "session_id": session_id,
            "channel": channel,
            "started": now(),
            "ended": None,
            "latencies_ms": [],
            "tasks": [],
            "usage": {"audio_in": 0, "audio_out": 0, "text_in": 0, "text_out": 0, "total": 0},
            "scam_blocks": 0,
            "risk_flags": 0,
            "on_call": False,
            "call_holds": 0,
            "secret_interrupts": 0,
            "model_flagged": False,
            "transcript": [],
        }
        self.sessions[session_id] = s
        self.publish({"type": "session_started", "session": self._session_public(s)})
        return s

    def end_session(self, session_id: str) -> None:
        s = self.sessions.get(session_id)
        if not s:
            return
        s["ended"] = now()
        self._mirror("sessions", session_id, s)
        self.publish({"type": "session_ended", "session_id": session_id})

    def add_transcript(self, session_id: str, role: str, text: str) -> None:
        """`text` must already be redacted."""
        s = self.sessions.get(session_id)
        if not s or not text.strip():
            return
        entry = {"ts": now(), "role": role, "text": text}
        s["transcript"].append(entry)
        self.publish({"type": "transcript", "session_id": session_id, "entry": entry})

    def recent_user_text(self, session_id: str, turns: int = 8) -> str:
        s = self.sessions.get(session_id)
        if not s:
            return ""
        user = [t["text"] for t in s["transcript"] if t["role"] == "user"]
        return "\n".join(user[-turns:])

    def task_started(self, session_id: str, kind: str, ref: str = "") -> None:
        s = self.sessions.get(session_id)
        if not s:
            return
        if any(t["kind"] == kind and t["ref"] == ref and t["completed"] is None for t in s["tasks"]):
            return
        s["tasks"].append({"kind": kind, "ref": ref, "started": now(), "completed": None, "outcome": None})

    def task_finished(self, session_id: str, kind: str, outcome: str, ref: str = "") -> None:
        s = self.sessions.get(session_id)
        if not s:
            return
        for t in reversed(s["tasks"]):
            if t["kind"] == kind and t["completed"] is None and (not ref or t["ref"] in ("", ref)):
                t["completed"], t["outcome"], t["ref"] = now(), outcome, ref or t["ref"]
                break
        else:
            s["tasks"].append({"kind": kind, "ref": ref, "started": s["started"], "completed": now(), "outcome": outcome})
        self.publish({"type": "task", "session_id": session_id, "kind": kind, "outcome": outcome})

    def _session_public(self, s: dict) -> dict:
        return {k: v for k, v in s.items() if k != "transcript"}

    # ------------------------------------------------------------- applications
    def create_application(self, session_id: str, scheme_id: str) -> dict:
        app = {
            "application_id": short_id("APP"),
            "session_id": session_id,
            "scheme_id": scheme_id,
            "scheme_name": self.schemes[scheme_id]["name"],
            "fields": {},
            "status": "draft",
            "created": now(),
            "updated": now(),
            "summary_read_at": 0.0,
            "operator_note": "",
            "document_used": False,
        }
        self.applications[app["application_id"]] = app
        self._save_application(app)
        return app

    def _save_application(self, app: dict) -> None:
        app["updated"] = now()
        self._mirror("applications", app["application_id"], app)
        self.publish({"type": "application", "application": app})

    def update_application(self, app: dict) -> None:
        self._save_application(app)

    # -------------------------------------------------------------- escalations
    def create_escalation(self, session_id: str, kind: str, reason: str, details: Optional[dict] = None) -> dict:
        esc = {
            "escalation_id": short_id("ESC"),
            "session_id": session_id,
            "kind": kind,
            "reason": reason,
            "details": details or {},
            "transcript_excerpt": self.recent_user_text(session_id, 6),
            "status": "open",
            "created": now(),
            "operator_note": "",
        }
        self.escalations[esc["escalation_id"]] = esc
        self._mirror("escalations", esc["escalation_id"], esc)
        self.publish({"type": "escalation", "escalation": esc})
        return esc

    def update_escalation(self, esc: dict) -> None:
        self._mirror("escalations", esc["escalation_id"], esc)
        self.publish({"type": "escalation", "escalation": esc})

    # ----------------------------------------------------------------- payments
    def save_payment(self, p: dict) -> None:
        self.payments[p["payment_id"]] = p
        self._mirror("payments", p["payment_id"], p)
        self.publish({"type": "payment", "payment": p})

    # ------------------------------------------------------------------ metrics
    def add_latency(self, session_id: str, ms: float) -> None:
        s = self.sessions.get(session_id)
        if s and 0 < ms < 60000:
            s["latencies_ms"].append(round(ms))
            self.publish({"type": "latency", "session_id": session_id, "ms": round(ms)})

    def add_usage(self, session_id: str, usage: dict) -> None:
        s = self.sessions.get(session_id)
        if not s:
            return
        for k, v in usage.items():
            s["usage"][k] = s["usage"].get(k, 0) + v


store = Store(mirror=settings.use_firestore)
