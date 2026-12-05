"""Konfiguracja: zmienne środowiskowe oraz opcjonalny plik .env w katalogu głównym repo."""
from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


class ConfigError(RuntimeError):
    """Brakuje wymaganej wartości konfiguracji."""


def _load_dotenv(path: Path) -> None:
    """Wczytuje KEY=VALUE z pliku; zmienne już ustawione w środowisku mają pierwszeństwo."""
    if not path.is_file():
        return
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))


def require(value: str, name: str) -> str:
    if not value:
        raise ConfigError(f"Brak {name}. Uzupełnij plik .env (wzór: .env.example).")
    return value


@dataclass(frozen=True)
class Settings:
    asr_url: str
    tts_url: str
    llm_url: str
    llm_model: str
    llm_fallback_model: str
    asr_language: str
    asr_audio_mode: str
    tts_language: str
    tts_voice: str
    tts_style: str
    http_timeout: float


def load_settings() -> Settings:
    _load_dotenv(ROOT / ".env")
    e = os.environ.get
    return Settings(
        asr_url=e("ASR_URL", "").rstrip("/"),
        tts_url=e("TTS_URL", "").rstrip("/"),
        llm_url=e("LLM_URL", "").rstrip("/"),
        llm_model=e("LLM_MODEL", "bielik-4.5b"),
        llm_fallback_model=e("LLM_FALLBACK_MODEL", "gpt-oss-local"),
        asr_language=e("ASR_LANGUAGE", "pl"),
        asr_audio_mode=e("ASR_AUDIO_MODE", "raw"),
        tts_language=e("TTS_LANGUAGE", "pl"),
        tts_voice=e("TTS_VOICE", "dagmara_3"),
        tts_style=e("TTS_STYLE", "natural"),
        http_timeout=float(e("HTTP_TIMEOUT", "60")),
    )
