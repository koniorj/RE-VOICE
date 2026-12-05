"""Klient TTS (Chatterbox Multilingual v3, głos dagmara_3).

API zwraca cały plik WAV (PCM16, mono, 24 kHz), bez streamingu, a tekst ma 1-500 znaków,
więc dłuższe odpowiedzi trzeba wcześniej podzielić na zdania (audio/chunking.py).
"""
from __future__ import annotations

import io
import time
import wave
from dataclasses import dataclass

from ..config import Settings, load_settings, require
from ._http import ApiError, post_with_retry

MAX_CHARS = 500


@dataclass
class TtsResult:
    wav: bytes
    duration_s: float
    latency_s: float


def wav_duration_s(data: bytes) -> float:
    with wave.open(io.BytesIO(data)) as w:
        return w.getnframes() / float(w.getframerate())


def synthesize(
    text: str,
    *,
    settings: Settings | None = None,
    language: str | None = None,
    style: str | None = None,
    voice: str | None = None,
) -> TtsResult:
    s = settings or load_settings()
    url = require(s.tts_url, "TTS_URL") + "/tts"
    text = text.strip()
    if not text:
        raise ValueError("Pusty tekst do syntezy.")
    if len(text) > MAX_CHARS:
        raise ValueError(f"Tekst ma {len(text)} znaków, limit TTS to {MAX_CHARS}. Podziel na zdania.")
    t0 = time.perf_counter()
    resp = post_with_retry(
        url,
        timeout=s.http_timeout,
        json={
            "text": text,
            "language": language or s.tts_language,
            "voice": voice or s.tts_voice,
            "style": style or s.tts_style,
        },
    )
    latency = time.perf_counter() - t0
    if not resp.content.startswith(b"RIFF"):
        raise ApiError("Odpowiedź TTS nie jest plikiem WAV.", resp.status_code)
    return TtsResult(wav=resp.content, duration_s=wav_duration_s(resp.content), latency_s=latency)
