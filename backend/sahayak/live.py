"""Bridge between one browser WebSocket and one Gemini Live session.

Browser → server:  binary frames = 16 kHz mono PCM16 mic audio
                   text frames   = JSON control messages (see handle_client_json)
Server → browser:  binary frames = 24 kHz mono PCM16 agent audio
                   text frames   = JSON events (transcript, tool, keypad_request, scam_blocked, ...)

Keypad PINs arrive as JSON from the browser and are handled here; they are never sent to Gemini.
"""

from __future__ import annotations

import asyncio
import base64
import json
import logging
import re
import time
from typing import Optional

from fastapi import WebSocket, WebSocketDisconnect
from google import genai
from google.genai import types

from . import guards, tools
from .config import settings
from .prompt import SYSTEM_PROMPT
from .store import Store

log = logging.getLogger("sahayak.live")

# session_id -> bridge, so the operator console can push events into a live conversation.
ACTIVE: dict[str, "LiveBridge"] = {}

MAX_IMAGE_BYTES = 4 * 1024 * 1024
LANGUAGES = {"hi-IN": "Hindi", "ta-IN": "Tamil", "en-IN": "Indian English"}


def language_note(lang: str) -> str:
    name = LANGUAGES.get(lang)
    if not name or lang == "hi-IN":
        return ""
    return (f"\n\n# Language for this user\nThe user chose {name} in the app. Speak simple, spoken {name} from your very "
            f"first sentence, including the greeting. If they clearly switch language, follow them.")


def tool_view(name: str, result: dict) -> Optional[dict]:
    """Small, secret-free slice of a tool result for the app's screens."""
    if name == "check_scheme_eligibility":
        return {"known": result.get("known_facts", {}), "next": result.get("next_question"),
                "eligible": [e.get("scheme_id") for e in result.get("eligible", [])]}
    if name == "start_application":
        return {"application_id": result.get("application_id"), "scheme_id": result.get("scheme_id"), "scheme": result.get("scheme"),
                "fields": result.get("fields", []), "filled": result.get("already_filled", {})}
    if name == "set_application_field":
        return {"saved": result.get("saved"), "missing": result.get("missing", [])}
    if name == "get_application_summary":
        return {"scheme_id": result.get("scheme_id"), "scheme": result.get("scheme"), "fields": result.get("fields", []),
                "missing": result.get("missing", [])}
    if name == "submit_application":
        return {"application_id": result.get("application_id"), "status": result.get("status")}
    if name == "list_saved_billers":
        return {"billers": result.get("billers", [])}
    return None
# Markers the transcriber sometimes emits, e.g. "<no speech>" or "{pause}".
_NOISE_TAGS = re.compile(r"<[a-z _-]{1,20}>|\{[a-z _-]{1,20}\}", re.I)


def build_config(lang: str = "hi-IN") -> types.LiveConnectConfig:
    aad = types.AutomaticActivityDetection(
        start_of_speech_sensitivity=getattr(types.StartSensitivity, f"START_SENSITIVITY_{settings.vad_start.upper()}"),
        end_of_speech_sensitivity=getattr(types.EndSensitivity, f"END_SENSITIVITY_{settings.vad_end.upper()}"),
        prefix_padding_ms=settings.vad_prefix_ms,
        silence_duration_ms=settings.vad_silence_ms,
    )
    speech = None
    if settings.voice_name:
        speech = types.SpeechConfig(
            voice_config=types.VoiceConfig(prebuilt_voice_config=types.PrebuiltVoiceConfig(voice_name=settings.voice_name))
        )
    return types.LiveConnectConfig(
        response_modalities=[types.Modality.AUDIO],
        system_instruction=types.Content(parts=[types.Part(text=SYSTEM_PROMPT + language_note(lang))]),
        tools=tools.TOOLS,
        input_audio_transcription=types.AudioTranscriptionConfig(language_codes=settings.transcription_languages or None),
        output_audio_transcription=types.AudioTranscriptionConfig(),
        realtime_input_config=types.RealtimeInputConfig(automatic_activity_detection=aad),
        speech_config=speech,
        context_window_compression=types.ContextWindowCompressionConfig(sliding_window=types.SlidingWindow()),
    )


def usage_to_dict(u: types.UsageMetadata) -> dict:
    out = {"audio_in": 0, "audio_out": 0, "text_in": 0, "text_out": 0, "total": u.total_token_count or 0}
    for d in u.prompt_tokens_details or []:
        key = "audio_in" if d.modality == types.MediaModality.AUDIO else "text_in"
        out[key] += d.token_count or 0
    for d in u.response_tokens_details or []:
        key = "audio_out" if d.modality == types.MediaModality.AUDIO else "text_out"
        out[key] += d.token_count or 0
    # Thinking tokens are billed as output text.
    out["text_out"] += u.thoughts_token_count or 0
    return out


class LiveBridge:
    def __init__(self, ws: WebSocket, session_id: str, store: Store, client: genai.Client, greet: bool = True,
                 lang: str = "hi-IN"):
        self.ws = ws
        self.lang = lang if lang in LANGUAGES else "hi-IN"
        self.greet = greet
        self.session_id = session_id
        self.store = store
        self.client = client
        self.session = None
        self.closed = False
        self.user_buf = ""
        self.agent_buf = ""
        self.user_seq = 0
        self.agent_seq = 0
        self.secret_warned_this_turn = False
        self._send_lock = asyncio.Lock()
        self.ctx = tools.ToolContext(
            session_id=session_id, store=store, notify_client=self.send_json, genai_client=client, lang=self.lang
        )

    # ------------------------------------------------------------- outbound
    async def send_json(self, event: dict) -> None:
        if self.closed:
            return
        try:
            async with self._send_lock:
                await self.ws.send_text(json.dumps(event, ensure_ascii=False, default=str))
        except Exception:
            self.closed = True

    async def send_audio(self, data: bytes) -> None:
        if self.closed:
            return
        try:
            async with self._send_lock:
                await self.ws.send_bytes(data)
        except Exception:
            self.closed = True

    async def inject(self, note: str) -> None:
        """Send a SYSTEM EVENT text into the live conversation."""
        if self.session is None:
            return
        self.store.log_event(self.session_id, "system_note", note=guards.redact(note)[:300])
        await self.session.send_realtime_input(text=note)

    # ------------------------------------------------------------- lifecycle
    async def run(self) -> None:
        ACTIVE[self.session_id] = self
        try:
            async with self.client.aio.live.connect(model=settings.live_model, config=build_config(self.lang)) as session:
                self.session = session
                await self.send_json({"type": "ready", "session_id": self.session_id, "model": settings.live_model})
                if self.greet:
                    await self.inject("SYSTEM EVENT: The user just opened Sahayak. Greet them briefly as instructed, "
                                      "in their chosen language.")
                tasks = [
                    asyncio.create_task(self._client_loop(), name="client"),
                    asyncio.create_task(self._model_loop(), name="model"),
                    asyncio.create_task(self._timeout(), name="timeout"),
                ]
                done, pending = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
                for t in pending:
                    t.cancel()
                for t in done:
                    exc = t.exception()
                    if exc and not isinstance(exc, WebSocketDisconnect):
                        raise exc
        finally:
            self.closed = True
            ACTIVE.pop(self.session_id, None)
            self._flush_user()
            self._flush_agent()

    async def _timeout(self) -> None:
        await asyncio.sleep(settings.max_session_seconds)
        await self.send_json({"type": "session_timeout"})

    # ------------------------------------------------------------- browser -> gemini
    async def _client_loop(self) -> None:
        while True:
            msg = await self.ws.receive()
            if msg.get("type") == "websocket.disconnect":
                raise WebSocketDisconnect()
            if msg.get("bytes") is not None:
                await self.session.send_realtime_input(
                    audio=types.Blob(data=msg["bytes"], mime_type="audio/pcm;rate=16000")
                )
            elif msg.get("text") is not None:
                try:
                    data = json.loads(msg["text"])
                except json.JSONDecodeError:
                    continue
                if await self.handle_client_json(data) == "end":
                    return

    async def handle_client_json(self, data: dict) -> Optional[str]:
        kind = data.get("type")
        if kind == "text":
            text = str(data.get("text", ""))[:500]
            if text.strip():
                self.user_buf += text
                self._check_secrets()
                self._flush_user()
                # Typed input: secrets are removed BEFORE Gemini sees them.
                await self.session.send_realtime_input(text=guards.redact(text))
        elif kind == "audio_end":
            await self.session.send_realtime_input(audio_stream_end=True)
        elif kind == "image":
            raw = base64.b64decode(data.get("data", ""), validate=False)
            if not raw or len(raw) > MAX_IMAGE_BYTES:
                await self.send_json({"type": "error", "message": "Photo too large or empty"})
                return None
            self.ctx.latest_image = raw
            self.ctx.latest_image_mime = data.get("mime", "image/jpeg")
            self.store.log_event(self.session_id, "image_uploaded", size=len(raw))
            await self.send_json({"type": "image_received"})
            await self.inject("SYSTEM EVENT: The user sent an ID card photo. Call read_id_document now.")
        elif kind == "keypad":
            # The PIN is used for this comparison only. Not logged, not stored, not sent to Gemini.
            result = tools.complete_keypad(self.ctx, str(data.get("action_id", "")), str(data.get("pin", "")))
            await self.send_json(result["client"])
            if result["model_note"]:
                await self.inject(result["model_note"])
        elif kind == "keypad_cancel":
            await tools.cancel_pending_action(self.ctx)
            await self.inject("SYSTEM EVENT: The user closed the keypad and cancelled the action. Acknowledge briefly.")
        elif kind == "control":
            action = data.get("action")
            if action == "repeat":
                await self.inject("SYSTEM EVENT: The user pressed the REPEAT button. Repeat your last message slower and simpler.")
            elif action == "slower":
                await self.inject("SYSTEM EVENT: The user pressed the SLOWER button. From now on speak more slowly with shorter sentences.")
            elif action == "human":
                await self.inject("SYSTEM EVENT: The user pressed the HELP button. Call escalate_to_human now.")
            elif action == "language" and data.get("value") in LANGUAGES:
                name = LANGUAGES[data["value"]]
                self.lang = self.ctx.lang = data["value"]
                self.store.log_event(self.session_id, "language", value=data["value"])
                await self.inject(f"SYSTEM EVENT: The user chose {name} in the app. From now on speak simple, spoken {name}.")
        elif kind == "context":
            s = self.store.sessions.get(self.session_id)
            on_call = bool(data.get("on_call"))
            if s is not None and s.get("on_call") != on_call:
                s["on_call"] = on_call
                self.store.log_event(self.session_id, "call_state", on_call=on_call)
                if not on_call and s.get("call_holds"):
                    await self.inject("SYSTEM EVENT: The user has hung up the phone call. Praise them briefly, remind "
                                      "them banks never ask for money on calls, and ask if they still want to pay.")
        elif kind == "metric":
            if data.get("name") == "turn_latency_ms":
                self.store.add_latency(self.session_id, float(data.get("value", 0)))
        elif kind == "end":
            return "end"
        return None

    # ------------------------------------------------------------- gemini -> browser
    async def _model_loop(self) -> None:
        while not self.closed:
            got_any = False
            async for msg in self.session.receive():
                got_any = True
                await self._handle_model_message(msg)
            if not got_any:
                await self.send_json({"type": "error", "message": "Gemini session closed"})
                return

    async def _handle_model_message(self, msg: types.LiveServerMessage) -> None:
        sc = msg.server_content
        if sc:
            if sc.input_transcription and sc.input_transcription.text:
                self.user_buf += sc.input_transcription.text
                self._check_secrets()
                await self.send_json({"type": "transcript", "role": "user", "id": self.user_seq, "text": guards.redact(self.user_buf)})
            if sc.model_turn:
                for part in sc.model_turn.parts or []:
                    if part.inline_data and part.inline_data.data:
                        if self.user_buf:
                            self._flush_user()
                        await self.send_audio(part.inline_data.data)
            if sc.output_transcription and sc.output_transcription.text:
                self.agent_buf += _NOISE_TAGS.sub("", sc.output_transcription.text)
                await self.send_json({"type": "transcript", "role": "agent", "id": self.agent_seq, "text": guards.redact(self.agent_buf)})
            if sc.interrupted:
                self._flush_agent(interrupted=True)
                await self.send_json({"type": "interrupted"})
            if sc.turn_complete:
                self._flush_user()
                self._flush_agent()
                await self.send_json({"type": "turn_complete"})

        if msg.tool_call and msg.tool_call.function_calls:
            self._flush_user()
            responses = []
            for fc in msg.tool_call.function_calls:
                t0 = time.perf_counter()
                result = await tools.execute(self.ctx, fc.name, fc.args)
                ms = round((time.perf_counter() - t0) * 1000)
                safe_args = {k: guards.redact(v) if isinstance(v, str) else v for k, v in (fc.args or {}).items()}
                await self.send_json({"type": "tool", "name": fc.name, "args": safe_args,
                                      "status": result.get("status") or ("error" if "error" in result else "ok"), "ms": ms,
                                      "view": tool_view(fc.name, result)})
                responses.append(types.FunctionResponse(id=fc.id, name=fc.name, response=result))
            await self.session.send_tool_response(function_responses=responses)

        if msg.usage_metadata:
            u = usage_to_dict(msg.usage_metadata)
            self.store.add_usage(self.session_id, u)
            await self.send_json({"type": "usage", **u})

        if msg.go_away:
            await self.send_json({"type": "go_away", "time_left": str(msg.go_away.time_left)})

    # ------------------------------------------------------------- safety
    def _check_secrets(self) -> None:
        findings = guards.find_secrets(self.user_buf)
        if not findings or self.secret_warned_this_turn:
            return
        self.secret_warned_this_turn = True
        kind = findings[0].kind
        s = self.store.sessions.get(self.session_id)
        if s:
            s["secret_interrupts"] += 1
        self.store.log_event(self.session_id, "secret_interrupt", secret_kind=kind)
        warning = tools.warning("secret" if kind == "secret" else "id_number", self.ctx.lang)
        note = (
            "SYSTEM EVENT: The user is saying a PIN/OTP aloud. Interrupt now and warn them, in their language, never to "
            "say it; you will never ask for it. Do NOT repeat any digits."
            if kind == "secret"
            else "SYSTEM EVENT: The user is saying a full ID/card number. Tell them, in their language, only the last 4 digits "
                 "are needed. Do NOT repeat the number."
        )
        asyncio.create_task(self.send_json({"type": "secret_warning", "kind": kind, "warning": warning,
                                            "warning_hi": tools.warning("secret" if kind == "secret" else "id_number", "hi-IN")}))
        asyncio.create_task(self.inject(note))

    def _final(self, role: str, seq: int, text: str) -> None:
        if not self.closed:
            asyncio.create_task(self.send_json({"type": "transcript_final", "role": role, "id": seq, "text": text}))

    def _flush_user(self) -> None:
        if self.user_buf.strip():
            text = guards.redact(self.user_buf.strip())
            self.store.add_transcript(self.session_id, "user", text)
            self._final("user", self.user_seq, text)
            self.user_seq += 1
        self.user_buf = ""
        self.secret_warned_this_turn = False

    def _flush_agent(self, interrupted: bool = False) -> None:
        if self.agent_buf.strip():
            text = guards.redact(self.agent_buf.strip()) + (" …[interrupted]" if interrupted else "")
            self.store.add_transcript(self.session_id, "agent", text)
            self._final("agent", self.agent_seq, text)
            self.agent_seq += 1
        self.agent_buf = ""
