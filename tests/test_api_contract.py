"""Walidacja granicy HTTP, błędów wejścia i resetu sesji."""

import io
import wave

import pytest
from fastapi.testclient import TestClient

from revoice import server


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setattr(server, "_speak", lambda *args: (None, None))
    test_client = TestClient(server.app)
    test_client.post("/api/reset")
    yield test_client
    test_client.post("/api/reset")


def _wav():
    buffer = io.BytesIO()
    with wave.open(buffer, "wb") as out:
        out.setnchannels(1)
        out.setsampwidth(2)
        out.setframerate(16_000)
        out.writeframes(b"\x00\x00" * 8_000)
    return buffer.getvalue()


def test_text_endpoint_rejects_missing_or_wrongly_typed_text(client):
    for body in ({}, {"text": None}, {"text": 42}):
        response = client.post("/api/turn-text", json=body)
        assert response.status_code == 422


def test_pin_endpoint_rejects_malformed_pin_without_creating_operation(client):
    for body in ({"pin": "12"}, {"pin": "abcd"}, {"pin": "12345"}):
        response = client.post("/api/pin", json=body)
        assert response.status_code == 422
    assert client.get("/api/state").json()["state"]["pin_required"] is None


def test_pin_endpoint_without_pending_operation_is_safe(client):
    response = client.post("/api/pin", json={"pin": "1234"})
    assert response.status_code == 200
    result = response.json()
    assert result["intent"] == "pin_none"
    assert result["pin_ok"] is False
    assert client.get("/api/state").json()["state"]["pin_required"] is None


def test_invalid_audio_returns_no_speech_and_does_not_change_bank(client):
    before = client.get("/api/state").json()["state"]
    response = client.post("/api/turn-audio", files={"file": ("bad.wav", b"not audio", "audio/wav")})
    assert response.status_code == 200
    result = response.json()
    assert result["intent"] == "no_speech"
    assert result["transcript"] == ""
    assert client.get("/api/state").json()["state"]["accounts"] == before["accounts"]


def test_empty_asr_transcript_does_not_call_llm(client, monkeypatch):
    monkeypatch.setattr(
        server.asr_client,
        "transcribe",
        lambda audio: type("AsrResult", (), {"text": "", "language": "pl"})(),
    )
    response = client.post("/api/turn-audio", files={"file": ("quiet.wav", _wav(), "audio/wav")})
    assert response.status_code == 200
    assert response.json()["intent"] == "no_speech"


def test_asr_provider_error_is_returned_as_user_facing_error(client, monkeypatch):
    def fail(audio):
        raise RuntimeError("ASR unavailable")

    monkeypatch.setattr(server.asr_client, "transcribe", fail)
    response = client.post("/api/turn-audio", files={"file": ("valid.wav", _wav(), "audio/wav")})
    assert response.status_code == 200
    result = response.json()
    assert result["intent"] == "error"
    assert any("ASR" in warning for warning in result["warnings"])


def test_reset_clears_conversation_history_log_and_pending_operation(client, monkeypatch):
    from revoice.clients import llm
    from revoice.dialog.nlu import Nlu

    class ModelResult:
        model = "api-test"

    monkeypatch.setattr(llm, "chat_json", lambda *a, **k: (Nlu("block_card", slots={"card": "debit"}), ModelResult()))
    client.post("/api/turn-text", json={"text": "block debit card", "speak": False})
    assert client.get("/api/state").json()["history"]
    reset = client.post("/api/reset")
    state = reset.json()["state"]
    assert state["pending_operation"] is None
    assert client.get("/api/state").json()["history"] == []
    assert client.get("/api/state").json()["log"] == []


def test_unknown_tts_chunk_job_returns_not_found(client):
    response = client.get("/api/tts-chunk/missing-job/1")
    assert response.status_code == 404
