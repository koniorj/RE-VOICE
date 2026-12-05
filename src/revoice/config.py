"""Konfiguracja aplikacji (pydantic-settings): zmienne środowiskowe oraz plik .env w katalogu głównym repo.

- ASR_URL i TTS_URL mogą być pełnym endpointem albo samym adresem bazowym.
- LLM_URL i LLM_MODEL to równoległe nazwy dla LLM_BASE_URL i DEFAULT_LLM_MODEL (obie działają).
- Małe nazwy (asr_url, llm_model, ...) to adresy bazowe i ustawienia używane przez clients/ i scripts/.
"""
from __future__ import annotations

from pathlib import Path

from pydantic import AliasChoices, Field
from pydantic_settings import BaseSettings, SettingsConfigDict

ROOT = Path(__file__).resolve().parents[2]


class ConfigError(RuntimeError):
    """Brakuje wymaganej wartości konfiguracji."""


def require(value: str, name: str) -> str:
    if not value:
        raise ConfigError(f"Brak {name}. Uzupełnij plik .env (wzór: .env.example).")
    return value


def _base(url: str, endpoint: str) -> str:
    url = url.strip().rstrip("/")
    return url[: -len(endpoint)] if url.endswith(endpoint) else url


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=str(ROOT / ".env"), env_file_encoding="utf-8", extra="ignore")

    ASR_URL: str = "https://para-manga-tapes-graphical.trycloudflare.com/asr/transcribe"
    TTS_URL: str = "https://alternative-beneath-restaurants-barrel.trycloudflare.com/tts"
    ANTISPOOF_URL: str = "https://seeking-collections-roland-licensed.trycloudflare.com/antispoof/predict"
    LLM_BASE_URL: str = Field(
        "https://shower-disco-fraction-hunting.trycloudflare.com/v1",
        validation_alias=AliasChoices("LLM_BASE_URL", "LLM_URL"),
    )
    LLM_API_KEY: str = "reengineer"
    # Główny model do rozumienia wypowiedzi i zapas na wypadek błędu lub przeciążenia.
    DEFAULT_LLM_MODEL: str = Field("bielik-4.5b", validation_alias=AliasChoices("DEFAULT_LLM_MODEL", "LLM_MODEL"))
    LLM_FALLBACK_MODEL: str = "gpt-oss-local"

    ASR_LANGUAGE: str = "pl"
    ASR_AUDIO_MODE: str = "raw"
    TTS_LANGUAGE: str = "pl"
    TTS_VOICE: str = "dagmara_3"
    TTS_STYLE: str = "natural"
    HTTP_TIMEOUT: float = 60.0

    @property
    def asr_url(self) -> str:
        return _base(self.ASR_URL, "/asr/transcribe")

    @property
    def tts_url(self) -> str:
        return _base(self.TTS_URL, "/tts")

    @property
    def llm_url(self) -> str:
        return self.LLM_BASE_URL.strip().rstrip("/")

    @property
    def llm_model(self) -> str:
        return self.DEFAULT_LLM_MODEL

    @property
    def llm_fallback_model(self) -> str:
        return self.LLM_FALLBACK_MODEL

    @property
    def asr_language(self) -> str:
        return self.ASR_LANGUAGE

    @property
    def asr_audio_mode(self) -> str:
        return self.ASR_AUDIO_MODE

    @property
    def tts_language(self) -> str:
        return self.TTS_LANGUAGE

    @property
    def tts_voice(self) -> str:
        return self.TTS_VOICE

    @property
    def tts_style(self) -> str:
        return self.TTS_STYLE

    @property
    def http_timeout(self) -> float:
        return self.HTTP_TIMEOUT


settings = Settings()


def load_settings() -> Settings:
    return settings
