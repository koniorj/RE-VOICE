"""Klient ASR (Faster-Whisper large v3 turbo). Wejście: WAV PCM16, do 120 s i 16 MiB."""
from __future__ import annotations

import time
from dataclasses import dataclass, field
from pathlib import Path

from ..config import Settings, load_settings, require
from ._http import post_with_retry


@dataclass
class AsrResult:
    text: str
    language: str | None
    language_probability: float | None
    segments: list[dict] = field(default_factory=list)
    reason: str | None = None  # np. przy ciszy: model może zwrócić pusty tekst i powód
    latency_s: float = 0.0


def transcribe(
    audio: bytes | str | Path,
    *,
    settings: Settings | None = None,
    language: str | None = None,
    audio_mode: str | None = None,
) -> AsrResult:
    s = settings or load_settings()
    url = require(s.asr_url, "ASR_URL") + "/asr/transcribe"
    data = bytes(audio) if isinstance(audio, (bytes, bytearray)) else Path(audio).read_bytes()
    t0 = time.perf_counter()
    resp = post_with_retry(
        url,
        timeout=s.http_timeout,
        files={"file": ("audio.wav", data, "audio/wav")},
        data={"audio_mode": audio_mode or s.asr_audio_mode, "language": language or s.asr_language},
    )
    latency = time.perf_counter() - t0
    body = resp.json()
    return AsrResult(
        text=(body.get("text") or "").strip(),
        language=body.get("language"),
        language_probability=body.get("language_probability"),
        segments=body.get("segments") or [],
        reason=body.get("reason"),
        latency_s=latency,
    )
