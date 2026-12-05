"""Klient TTS (Chatterbox Multilingual v3, głos dagmara_3).

API zwraca cały plik WAV (PCM16, mono, 24 kHz), bez streamingu, a tekst ma 1-500 znaków,
więc dłuższe odpowiedzi dzielimy na zdania (audio/chunking.py): synthesize_text() syntezuje
fragmenty równolegle (najwyżej 2, limit współdzielonego API) i skleja je w jeden WAV.
"""
from __future__ import annotations

import io
import threading
import time
import wave
from collections import OrderedDict
from concurrent.futures import Future, ThreadPoolExecutor
from dataclasses import dataclass

from ..audio.chunking import split_for_streaming, split_sentences
from ..audio.normalize import clean_for_tts
from ..config import Settings, load_settings, require
from ._http import ApiError, post_with_retry

MAX_CHARS = 500
CACHE_SIZE = 256

# Wspólna pula: API pozwala na 2 równoległe żądania, więcej tylko stoi w kolejce po stronie serwera.
_POOL = ThreadPoolExecutor(max_workers=2)
_CACHE: OrderedDict[tuple[str, str], bytes] = OrderedDict()
_LOCK = threading.Lock()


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
        raise ValueError(f"Tekst ma {len(text)} znaków, limit TTS to {MAX_CHARS}. Użyj synthesize_text().")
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


def concat_wavs(parts: list[bytes], gap_s: float = 0.08) -> bytes:
    """Skleja WAV-y o tych samych parametrach, z krótką przerwą między fragmentami."""
    if len(parts) == 1:
        return parts[0]
    frames: list[bytes] = []
    params: tuple[int, int, int] | None = None
    for data in parts:
        with wave.open(io.BytesIO(data)) as w:
            current = (w.getnchannels(), w.getsampwidth(), w.getframerate())
            if params is None:
                params = current
            elif current != params:
                raise ApiError("Fragmenty TTS mają różne parametry audio.")
            frames.append(w.readframes(w.getnframes()))
    assert params is not None
    channels, width, rate = params
    gap = b"\x00" * (int(rate * gap_s) * channels * width)
    out = io.BytesIO()
    with wave.open(out, "wb") as w:
        w.setnchannels(channels)
        w.setsampwidth(width)
        w.setframerate(rate)
        w.writeframes(gap.join(frames))
    return out.getvalue()


def synth_chunk(chunk: str, lang: str | None = None, settings: Settings | None = None) -> bytes:
    """Jeden fragment z pamięcią podręczną: powtarzalne zdania (powitanie, potwierdzenia) są natychmiast."""
    key = (lang or "", chunk)
    with _LOCK:
        if key in _CACHE:
            _CACHE.move_to_end(key)
            return _CACHE[key]
    wav = synthesize(chunk, settings=settings, language=lang).wav
    with _LOCK:
        _CACHE[key] = wav
        while len(_CACHE) > CACHE_SIZE:
            _CACHE.popitem(last=False)
    return wav


def is_cached(chunk: str, lang: str | None = None) -> bool:
    with _LOCK:
        return (lang or "", chunk) in _CACHE


def start_speech(text: str, lang: str = "pl", settings: Settings | None = None) -> list[Future]:
    """Zleca syntezę wszystkich fragmentów od razu i zwraca przyszłe wyniki w kolejności odtwarzania.
    Pierwszy fragment to samo pierwsze zdanie, więc dźwięk startuje, zanim reszta jest gotowa."""
    chunks = split_for_streaming(clean_for_tts(text, lang))
    if not chunks:
        raise ValueError("Pusty tekst do syntezy.")
    return [_POOL.submit(synth_chunk, c, lang, settings) for c in chunks]


def synthesize_text(text: str, *, settings: Settings | None = None, lang: str = "pl", max_workers: int = 2) -> TtsResult:
    """Czyści tekst, dzieli na fragmenty, syntezuje (równolegle) i skleja w jeden WAV."""
    chunks = split_sentences(clean_for_tts(text, lang))
    if not chunks:
        raise ValueError("Pusty tekst do syntezy.")
    t0 = time.perf_counter()
    futures = [_POOL.submit(synth_chunk, c, lang, settings) for c in chunks]
    wav = concat_wavs([f.result() for f in futures])
    return TtsResult(wav=wav, duration_s=wav_duration_s(wav), latency_s=time.perf_counter() - t0)
