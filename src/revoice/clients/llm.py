"""Klient LLM (API zgodne z OpenAI /v1/chat/completions, bez streamingu i bez narzędzi).

Struktura wyniku wymuszana jest przez response_format=json_object, a poprawność JSON
sprawdzamy sami; przy błędzie albo przeciążeniu próbujemy kolejnego modelu z listy.
"""
from __future__ import annotations

import json
import re
import time
from dataclasses import dataclass
from typing import Any, Callable

from ..config import Settings, load_settings, require
from ._http import ApiError, post_with_retry


class LlmJsonError(ApiError):
    """Żaden z modeli nie zwrócił poprawnego JSON."""


@dataclass
class LlmResult:
    text: str
    model: str
    latency_s: float
    finish_reason: str | None = None
    prompt_tokens: int | None = None
    completion_tokens: int | None = None


def _budget(model: str, max_tokens: int) -> int:
    # GPT-OSS wlicza tokeny rozumowania do limitu; przy małym limicie odpowiedź bywa pusta.
    return max(max_tokens, 512) if model.startswith("gpt-oss") else max_tokens


def chat(
    messages: list[dict],
    *,
    settings: Settings | None = None,
    model: str | None = None,
    max_tokens: int = 200,
    temperature: float = 0.0,
    json_mode: bool = False,
    retries: int = 1,
) -> LlmResult:
    s = settings or load_settings()
    url = require(s.llm_url, "LLM_URL") + "/chat/completions"
    model = model or s.llm_model
    payload: dict[str, Any] = {
        "model": model,
        "messages": messages,
        "stream": False,
        "max_tokens": _budget(model, max_tokens),
        "temperature": temperature,
    }
    if json_mode:
        payload["response_format"] = {"type": "json_object"}
    t0 = time.perf_counter()
    resp = post_with_retry(url, timeout=s.http_timeout, retries=retries, json=payload)
    latency = time.perf_counter() - t0
    body = resp.json()
    choice = body["choices"][0]
    usage = body.get("usage") or {}
    return LlmResult(
        text=((choice.get("message") or {}).get("content") or "").strip(),
        model=model,
        latency_s=latency,
        finish_reason=choice.get("finish_reason"),
        prompt_tokens=usage.get("prompt_tokens"),
        completion_tokens=usage.get("completion_tokens"),
    )


def extract_json(text: str) -> dict:
    """Wyciąga obiekt JSON z odpowiedzi (toleruje ogrodzenia ``` i tekst wokół)."""
    cleaned = re.sub(r"```(?:json)?", "", text).strip()
    start, end = cleaned.find("{"), cleaned.rfind("}")
    if start == -1 or end <= start:
        raise ValueError("W odpowiedzi nie ma obiektu JSON.")
    obj = json.loads(cleaned[start : end + 1])
    if not isinstance(obj, dict):
        raise ValueError("JSON nie jest obiektem.")
    return obj


def chat_json(
    messages: list[dict],
    *,
    settings: Settings | None = None,
    models: list[str] | None = None,
    max_tokens: int = 200,
    validate: Callable[[dict], Any] | None = None,
) -> tuple[Any, LlmResult]:
    """Próbuje kolejno modeli, aż któryś zwróci poprawny (i zwalidowany) JSON."""
    s = settings or load_settings()
    order = models or [s.llm_model, s.llm_fallback_model]
    errors: list[str] = []
    for model in order:
        try:
            result = chat(messages, settings=s, model=model, max_tokens=max_tokens, json_mode=True)
            parsed: Any = extract_json(result.text)
            if validate is not None:
                parsed = validate(parsed)
            return parsed, result
        except (ApiError, ValueError) as exc:
            errors.append(f"{model}: {exc}")
    raise LlmJsonError("; ".join(errors))
