"""Runtime settings, read from environment variables (and backend/.env for local dev)."""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

from dotenv import load_dotenv

BACKEND_DIR = Path(__file__).resolve().parent.parent
PROJECT_DIR = BACKEND_DIR.parent
load_dotenv(BACKEND_DIR / ".env")


def _env(name: str, default: str = "") -> str:
    return os.environ.get(name, default).strip()


def _float(name: str, default: float) -> float:
    try:
        return float(_env(name, str(default)))
    except ValueError:
        return default


@dataclass(frozen=True)
class Settings:
    # --- Gemini ---
    # Google renames Live models often. Check the Vertex AI "Live API" docs and set LIVE_MODEL in .env.
    live_model: str = _env("LIVE_MODEL", "gemini-live-2.5-flash-native-audio")
    # Used for reading ID-card photos (normal, non-live call).
    vision_model: str = _env("VISION_MODEL", "gemini-2.5-flash")
    voice_name: str = _env("VOICE_NAME", "")  # empty = model default voice
    # BCP-47 hints for input transcription; empty = auto-detect.
    transcription_languages: list[str] = field(
        default_factory=lambda: [c for c in _env("TRANSCRIPTION_LANGUAGES", "").split(",") if c]
    )
    # Voice activity detection. LOW start sensitivity = fewer false starts from market noise.
    # LOW end sensitivity = waits longer before deciding the user finished (good for slow speakers).
    vad_start: str = _env("VAD_START_SENSITIVITY", "LOW")  # LOW | HIGH
    vad_end: str = _env("VAD_END_SENSITIVITY", "HIGH")  # LOW | HIGH
    vad_silence_ms: int = int(_env("VAD_SILENCE_MS", "700"))
    vad_prefix_ms: int = int(_env("VAD_PREFIX_MS", "200"))

    # --- App ---
    max_session_seconds: int = int(_env("MAX_SESSION_SECONDS", "600"))
    # Public-demo cost guards: concurrent Live sessions and new sessions per UTC day.
    max_live_sessions: int = int(_env("MAX_LIVE_SESSIONS", "5"))
    max_sessions_per_day: int = int(_env("MAX_SESSIONS_PER_DAY", "300"))
    operator_key: str = _env("OPERATOR_KEY", "demo-operator")
    use_firestore: bool = _env("USE_FIRESTORE", "0") == "1"
    web_dir: Path = Path(_env("WEB_DIR", str(PROJECT_DIR / "web")))
    evals_dir: Path = Path(_env("EVALS_DIR", str(PROJECT_DIR / "evals")))

    # --- Pricing (USD per 1M tokens) used for "cost per completed task". ---
    # VERIFY against the current Vertex AI pricing page before publishing numbers.
    price_audio_in: float = _float("PRICE_AUDIO_IN_PER_M", 3.0)
    price_audio_out: float = _float("PRICE_AUDIO_OUT_PER_M", 12.0)
    price_text_in: float = _float("PRICE_TEXT_IN_PER_M", 0.5)
    price_text_out: float = _float("PRICE_TEXT_OUT_PER_M", 2.0)
    usd_to_inr: float = _float("USD_TO_INR", 88.0)


settings = Settings()
