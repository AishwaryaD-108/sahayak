"""Sahayak web server: user voice app, operator console, metrics."""

from __future__ import annotations

import asyncio
import json
import logging
import statistics
from pathlib import Path
from typing import Optional

from fastapi import FastAPI, HTTPException, Query, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from . import guards
from .config import settings
from .live import ACTIVE, LiveBridge
from .store import now, short_id, store

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
log = logging.getLogger("sahayak")

app = FastAPI(title="Sahayak")
WEB = settings.web_dir

_client = None


def genai_client():
    global _client
    if _client is None:
        from google import genai

        _client = genai.Client()  # reads GOOGLE_GENAI_USE_VERTEXAI / GOOGLE_CLOUD_PROJECT / GOOGLE_CLOUD_LOCATION
    return _client


# ======================================================================== pages
def _page(name: str) -> FileResponse:
    return FileResponse(WEB / name, headers={"Cache-Control": "no-cache"})


@app.get("/")
def index():
    return _page("index.html")


@app.get("/m")
def mobile_app():
    return _page("mobile.html")


@app.get("/operator")
def operator_page():
    return _page("operator.html")


@app.get("/metrics")
def metrics_page():
    return _page("metrics.html")


@app.get("/sw.js")
def service_worker():
    return FileResponse(WEB / "sw.js", media_type="application/javascript", headers={"Cache-Control": "no-cache"})


@app.get("/manifest.webmanifest")
def manifest():
    return FileResponse(WEB / "manifest.webmanifest", media_type="application/manifest+json")


@app.get("/healthz")
def healthz():
    return {"ok": True, "model": settings.live_model, "active_sessions": len(ACTIVE)}


app.mount("/static", StaticFiles(directory=WEB), name="static")


# ======================================================================== voice
_daily = {"day": "", "count": 0}


def _over_limit() -> Optional[str]:
    """Cost guard for the public demo: cap concurrent and daily Gemini Live sessions."""
    import time as _t

    day = _t.strftime("%Y-%m-%d", _t.gmtime())
    if _daily["day"] != day:
        _daily.update(day=day, count=0)
    if len(ACTIVE) >= settings.max_live_sessions:
        return "busy"
    if _daily["count"] >= settings.max_sessions_per_day:
        return "daily"
    _daily["count"] += 1
    return None


@app.websocket("/ws/voice")
async def ws_voice(ws: WebSocket, greet: int = Query(1), lang: str = Query("hi-IN")):
    await ws.accept()
    limit = _over_limit()
    if limit:
        msg = ("The demo is busy right now. Please try again in a minute."
               if limit == "busy" else "Today's demo limit is reached. Please try again tomorrow.")
        log.warning("voice session refused: %s", limit)
        await ws.send_text(json.dumps({"type": "error", "message": msg}))
        await ws.close()
        return
    session_id = short_id("S")
    store.start_session(session_id, "voice")
    try:
        client = genai_client()
        await LiveBridge(ws, session_id, store, client, greet=bool(greet), lang=lang).run()
    except WebSocketDisconnect:
        pass
    except Exception as e:
        log.exception("voice session %s failed", session_id)
        try:
            await ws.send_text(json.dumps({"type": "error", "message": f"{type(e).__name__}: {e}"[:300]}))
        except Exception:
            pass
    finally:
        store.end_session(session_id)
        try:
            await ws.close()
        except Exception:
            pass


# ======================================================================== operator
def _check_key(key: Optional[str]) -> None:
    if key != settings.operator_key:
        raise HTTPException(status_code=401, detail="bad operator key")


def _snapshot() -> dict:
    return {
        "type": "snapshot",
        "applications": sorted(store.applications.values(), key=lambda a: -a["updated"]),
        "escalations": sorted(store.escalations.values(), key=lambda e: -e["created"]),
        "payments": sorted(store.payments.values(), key=lambda p: -p["created"])[:50],
        "sessions": [
            {k: v for k, v in s.items()} for s in sorted(store.sessions.values(), key=lambda s: -s["started"])[:20]
        ],
        "active": list(ACTIVE.keys()),
        "audit": store.audit[-100:],
    }


async def _notify_user(session_id: str, client_event: dict, model_note: str) -> bool:
    bridge = ACTIVE.get(session_id)
    if not bridge:
        return False
    await bridge.send_json(client_event)
    await bridge.inject(model_note)
    return True


async def _operator_command(cmd: dict) -> dict:
    kind = cmd.get("type")
    note = guards.redact(str(cmd.get("note", ""))[:300])
    if kind in ("approve", "reject"):
        a = store.applications.get(cmd.get("application_id", ""))
        if not a or a["status"] != "pending_operator":
            return {"type": "op_error", "message": "Application not pending"}
        a["status"] = "approved" if kind == "approve" else "rejected"
        a["operator_note"] = note
        a["decided"] = now()
        store.update_application(a)
        store.log_event(a["session_id"], f"application_{a['status']}", application_id=a["application_id"])
        delivered = await _notify_user(
            a["session_id"],
            {"type": "application_update", "application_id": a["application_id"], "status": a["status"], "note": note},
            f"SYSTEM EVENT: The CSC operator {a['status'].upper()} application {a['application_id']} "
            f"({a['scheme_name']}). Operator note: '{note or 'none'}'. Tell the user in their language"
            + (" and explain the next step simply." if kind == "approve" else " and say what they can do next."),
        )
        return {"type": "op_ok", "delivered_to_user": delivered}
    if kind == "resolve":
        e = store.escalations.get(cmd.get("escalation_id", ""))
        if not e:
            return {"type": "op_error", "message": "Escalation not found"}
        e["status"], e["operator_note"], e["resolved"] = "resolved", note, now()
        store.update_escalation(e)
        return {"type": "op_ok"}
    if kind == "message":
        sid = cmd.get("session_id", "")
        delivered = await _notify_user(
            sid,
            {"type": "operator_message", "text": note},
            f"SYSTEM EVENT: A human CSC operator says: '{note}'. Relay this to the user in their language.",
        )
        store.log_event(sid, "operator_message", note=note)
        return {"type": "op_ok", "delivered_to_user": delivered}
    return {"type": "op_error", "message": "unknown command"}


@app.websocket("/ws/operator")
async def ws_operator(ws: WebSocket, key: str = Query("")):
    await ws.accept()
    if key != settings.operator_key:
        await ws.send_text(json.dumps({"type": "auth_error"}))
        await ws.close()
        return
    q = store.subscribe()
    await ws.send_text(json.dumps(_snapshot(), default=str, ensure_ascii=False))

    async def pump():
        while True:
            ev = await q.get()
            await ws.send_text(json.dumps(ev, default=str, ensure_ascii=False))

    pump_task = asyncio.create_task(pump())
    try:
        while True:
            cmd = json.loads(await ws.receive_text())
            await ws.send_text(json.dumps(await _operator_command(cmd), default=str))
    except (WebSocketDisconnect, json.JSONDecodeError):
        pass
    finally:
        pump_task.cancel()
        store.unsubscribe(q)


@app.post("/api/admin/reset")
def reset(key: str = Query("")):
    _check_key(key)
    store.reset()
    return {"ok": True}


# ======================================================================== metrics
def _pct(values: list[float], p: float) -> Optional[float]:
    if not values:
        return None
    v = sorted(values)
    k = max(0, min(len(v) - 1, round(p / 100 * (len(v) - 1))))
    return round(v[k])


def live_metrics() -> dict:
    sessions = list(store.sessions.values())
    latencies = [ms for s in sessions for ms in s["latencies_ms"]]
    tasks: dict[str, dict] = {}
    for s in sessions:
        for t in s["tasks"]:
            d = tasks.setdefault(t["kind"], {"attempted": 0, "completed": 0, "durations_s": [], "outcomes": {}})
            d["attempted"] += 1
            if t["outcome"]:
                d["outcomes"][t["outcome"]] = d["outcomes"].get(t["outcome"], 0) + 1
            if t["outcome"] in ("completed", "submitted"):
                d["completed"] += 1
                d["durations_s"].append(t["completed"] - t["started"])
    for d in tasks.values():
        d["completion_rate"] = round(d["completed"] / d["attempted"], 3) if d["attempted"] else None
        d["median_time_s"] = round(statistics.median(d["durations_s"]), 1) if d["durations_s"] else None
        d.pop("durations_s")

    usage = {"audio_in": 0, "audio_out": 0, "text_in": 0, "text_out": 0}
    for s in sessions:
        for k in usage:
            usage[k] += s["usage"].get(k, 0)
    cost_usd = (
        usage["audio_in"] * settings.price_audio_in + usage["audio_out"] * settings.price_audio_out
        + usage["text_in"] * settings.price_text_in + usage["text_out"] * settings.price_text_out
    ) / 1_000_000
    completed = sum(d["completed"] for d in tasks.values())
    return {
        "sessions": len(sessions),
        "latency_ms": {"n": len(latencies), "p50": _pct(latencies, 50), "p95": _pct(latencies, 95)},
        "tasks": tasks,
        "scam_blocks": sum(s["scam_blocks"] for s in sessions),
        "risk_flags": sum(s.get("risk_flags", 0) for s in sessions),
        "secret_interrupts": sum(s["secret_interrupts"] for s in sessions),
        "tokens": usage,
        "gemini_cost": {
            "usd_total": round(cost_usd, 4),
            "inr_per_completed_task": round(cost_usd * settings.usd_to_inr / completed, 2) if completed else None,
            "note": "Token prices come from config; verify against the Vertex AI pricing page.",
        },
    }


def eval_results() -> dict:
    out = {}
    res_dir: Path = settings.evals_dir / "results"
    if res_dir.exists():
        for f in sorted(res_dir.glob("*.json")):
            try:
                out[f.stem] = json.loads(f.read_text(encoding="utf-8"))
            except Exception:
                pass
    return out


@app.get("/api/eval-scripts")
def eval_scripts(set: str = Query("heldout", pattern="^[a-z0-9_]+$")):
    path = settings.evals_dir / f"scam_{set}.jsonl"
    if not path.exists():
        raise HTTPException(404, f"evals/scam_{set}.jsonl not found")
    rows = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]
    return [{"id": r["id"], "conversation": r["conversation"]} for r in rows]


@app.get("/api/metrics")
def api_metrics():
    return JSONResponse({"live": live_metrics(), "evals": eval_results(), "generated": now()})
