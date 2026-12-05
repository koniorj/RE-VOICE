import copy
import io
import wave

from fastapi.testclient import TestClient

from revoice import server
from revoice.clients import llm, tts as tts_client
from revoice.dialog.nlu import Nlu


def _wav(seconds=1.0, rate=16000):
    b = io.BytesIO()
    with wave.open(b, "wb") as w:
        w.setnchannels(1); w.setsampwidth(2); w.setframerate(rate)
        w.writeframes(b"\x00\x00" * int(rate * seconds))
    return b.getvalue()


def test_text_and_audio_turn(monkeypatch):
    class R:
        model = "fake"

    monkeypatch.setattr(llm, "chat_json", lambda *a, **k: (Nlu("get_balance", None, {}), R()))
    monkeypatch.setattr(tts_client, "synth_chunk", lambda c, lang=None, settings=None: _wav(0.5))

    class A:
        text = "ile mam na koncie"

    monkeypatch.setattr(server.asr_client, "transcribe", lambda wav: A())
    c = TestClient(server.app)
    before = copy.deepcopy(server.current_state())

    r = c.post("/api/turn-text", json={"text": "saldo"}).json()
    assert "złotych" in r["reply"] and r["audio_base64"]

    r = c.post("/api/turn-audio", files={"file": ("a.wav", _wav(), "audio/wav")}).json()
    assert r["transcript"] == "ile mam na koncie" and "asr_ms" in r["timings"]
    assert server.current_state() == before


def test_tts_failure_falls_back_to_text(monkeypatch):
    def boom(c, lang=None, settings=None):
        raise RuntimeError("down")

    monkeypatch.setattr(tts_client, "synth_chunk", boom)
    r = TestClient(server.app).post("/api/turn-text", json={"text": "dzień dobry"}).json()
    assert r["audio_base64"] is None and r["warnings"]


def test_card_complaint_reaches_nlu_and_exposes_topic(monkeypatch):
    monkeypatch.setattr(llm, "chat_json", lambda *a, **k: (
        Nlu("faq", "card_issues"), type("Result", (), {"model": "fake"})()))
    client = TestClient(server.app)
    r = client.post("/api/turn-text", json={
        "text": "My credit card keeps getting declined.", "speak": False,
    }).json()
    assert (r["intent"], r["topic"]) == ("faq", "card_issues")
    client.post("/api/reset")


def test_repeated_asr_syllables_retry_once(monkeypatch):
    replies = iter(["lalala" * 10, "ile mam na koncie"])
    calls = []

    def transcribe(wav, language=None):
        calls.append(language)
        return type("Result", (), {"text": next(replies), "language": "pl"})()

    monkeypatch.setattr(server.asr_client, "transcribe", transcribe)
    monkeypatch.setattr(server, "_speak", lambda *args: (None, None))
    result = server._process_audio(_wav())
    assert calls == [None, "pl"]
    assert (result["intent"], result["topic"]) == ("get_balance", None)
    assert result["warnings"]
    server.reset_state()


def test_block_via_api_changes_real_bank(monkeypatch):
    class R:
        model = "fake"

    monkeypatch.setattr(llm, "chat_json", lambda *a, **k: (Nlu("block_card", None, {"card": "4321"}), R()))
    monkeypatch.setattr(tts_client, "synth_chunk", lambda c, lang=None, settings=None: _wav(0.5))
    c = TestClient(server.app)
    c.post("/api/reset")
    r = c.post("/api/turn-text", json={"text": "zablokuj kartę 4321"}).json()
    assert r["state"]["pending_operation"] and not r["state"]["accounts"][0]["cards"][0]["status"] == "BLOCKED"
    r = c.post("/api/turn-text", json={"text": "tak"}).json()
    assert r["state"]["accounts"][0]["cards"][0]["status"] == "BLOCKED"
    r = c.post("/api/reset").json()
    assert r["state"]["accounts"][0]["cards"][0]["status"] == "ACTIVE"


def test_operation_log_records_turns_and_resets(monkeypatch):
    class R:
        model = "fake"

    monkeypatch.setattr(llm, "chat_json", lambda *a, **k: (Nlu("get_balance", None, {}), R()))
    c = TestClient(server.app)
    c.post("/api/reset")
    c.post("/api/turn-text", json={"text": "saldo", "speak": False})
    log = c.get("/api/state").json()["log"]
    assert len(log) == 1 and log[0]["function"] == "get_balance" and "złotych" in log[0]["result"]
    c.post("/api/reset")
    assert c.get("/api/state").json()["log"] == []


def test_pin_endpoint_flow(monkeypatch):
    monkeypatch.setattr(tts_client, "synth_chunk", lambda c, lang=None, settings=None: _wav(0.3))
    c = TestClient(server.app)
    c.post("/api/reset")
    bill = [b for b in server.bank.bills.values() if not b.is_paid()][0]
    card = server.dialog.customer.get_cards()[0]
    server.dialog._propose_bill(bill, card)
    assert server.current_state()["pin_required"]["attempts_left"] == 3

    assert c.post("/api/pin", json={"pin": "12"}).status_code == 422  # tylko 4 cyfry
    r = c.post("/api/pin", json={"pin": "0000"}).json()
    assert not r["pin_ok"] and r["audio_base64"] is None and r["state"]["pin_required"]["attempts_left"] == 2
    assert not bill.is_paid()

    r = c.post("/api/pin", json={"pin": "1234"}).json()
    assert r["pin_ok"] and r["state"]["pin_required"] is None and bill.is_paid()
    assert "0000" not in str(server.chat_history) and "1234" not in str(server.operation_log)


def test_pin_cancel(monkeypatch):
    monkeypatch.setattr(tts_client, "synth_chunk", lambda c, lang=None, settings=None: _wav(0.3))
    c = TestClient(server.app)
    c.post("/api/reset")
    bill = [b for b in server.bank.bills.values() if not b.is_paid()][0]
    server.dialog._propose_bill(bill, server.dialog.customer.get_cards()[0])
    r = c.post("/api/pin", json={"cancel": True}).json()
    assert r["state"]["pin_required"] is None and not bill.is_paid()
