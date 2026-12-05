"""Wieloturowe scenariusze API z prawdziwym dialogiem i symulowanym bankiem.

LLM jest mockowany, aby scenariusze logiki były deterministyczne. Odpowiedzi,
stan dialogu, PIN i skutki bankowe przechodzą przez normalne endpointy.
"""

from collections import deque

from fastapi.testclient import TestClient

from revoice import server
from revoice.clients import llm
from revoice.dialog.nlu import Nlu


def _client(monkeypatch, nlu_steps):
    steps = deque(nlu_steps)

    class ModelResult:
        model = "scenario-fake"

    def fake_chat(*args, **kwargs):
        assert steps, "Dialog wywołał NLU więcej razy, niż przewidywał scenariusz"
        intent, slots = steps.popleft()
        return Nlu(intent, None, slots), ModelResult()

    monkeypatch.setattr(llm, "chat_json", fake_chat)
    monkeypatch.setattr(server, "_speak", lambda *args: (None, None))
    client = TestClient(server.app)
    reset = client.post("/api/reset")
    assert reset.status_code == 200
    return client, steps


def _turn(client, text):
    response = client.post("/api/turn-text", json={"text": text, "speak": False})
    assert response.status_code == 200
    return response.json()


def _pin(client, value):
    response = client.post("/api/pin", json={"pin": value})
    assert response.status_code == 200
    return response.json()


def test_scenario_change_intent_then_cancel_pending_card_block(monkeypatch):
    """Zmiana tematu nie wykonuje oczekującej blokady; odmowa ją anuluje."""
    client, steps = _client(monkeypatch, [
        ("block_card", {"card": "debit"}),
        ("get_transactions", {}),
    ])
    try:
        proposal = _turn(client, "Zablokuj kartę debetową")
        assert proposal["state"]["pending_operation"]
        assert server.bank.cards["debit-4321"].is_active()

        changed_topic = _turn(client, "Pokaż ostatnie operacje")
        assert changed_topic["intent"] == "get_transactions"
        assert changed_topic["reply"]
        assert server.bank.cards["debit-4321"].is_active()
        assert changed_topic["state"]["pending_operation"]

        cancelled = _turn(client, "Nie, anuluj")
        assert cancelled["state"]["pending_operation"] is None
        assert server.bank.cards["debit-4321"].is_active()
        assert "zablokowana" not in cancelled["reply"].lower()
        assert not steps
    finally:
        client.post("/api/reset")


def test_scenario_bill_payment_requires_card_and_pin_then_retries(monkeypatch):
    """Płatność wymaga wyboru karty i poprawnego PIN-u; błędny PIN nic nie zmienia."""
    client, steps = _client(monkeypatch, [("pay_bill", {"bill": "Tauron"})])
    try:
        choose_card = _turn(client, "Opłać rachunek Tauron")
        assert "kartą" in choose_card["reply"].lower()
        assert not server.bank.bills["bill-001"].is_paid()

        ask_pin = _turn(client, "debetową")
        assert ask_pin["state"]["pin_required"]
        assert not server.bank.bills["bill-001"].is_paid()

        # Wypowiedzenie „tak” nie zastępuje PIN-u i nie wykonuje płatności.
        confirm_by_voice = _turn(client, "tak")
        assert confirm_by_voice["state"]["pin_required"]
        assert not server.bank.bills["bill-001"].is_paid()

        wrong_pin = _pin(client, "0000")
        assert wrong_pin["pin_ok"] is False
        assert wrong_pin["state"]["pin_required"]["attempts_left"] == 2
        assert not server.bank.bills["bill-001"].is_paid()

        correct_pin = _pin(client, "1234")
        assert correct_pin["pin_ok"] is True
        assert correct_pin["state"]["pin_required"] is None
        assert server.bank.bills["bill-001"].is_paid()
        assert server.bank.cards["debit-4321"].is_active()
        assert not steps
    finally:
        client.post("/api/reset")


def test_scenario_cancel_payment_at_pin_prompt(monkeypatch):
    """Anulowanie z okna PIN pozostawia rachunek i kartę bez zmian."""
    client, steps = _client(monkeypatch, [("pay_bill", {"bill": "Tauron"})])
    try:
        _turn(client, "Opłać rachunek Tauron")
        pending = _turn(client, "kredytową")
        assert pending["state"]["pin_required"]
        assert not server.bank.bills["bill-001"].is_paid()

        cancelled = client.post("/api/pin", json={"cancel": True})
        assert cancelled.status_code == 200
        state = cancelled.json()["state"]
        assert state["pin_required"] is None
        assert state["pending_operation"] is None
        assert not server.bank.bills["bill-001"].is_paid()
        assert server.bank.cards["credit-8765"].credit_used == 0
        assert not steps
    finally:
        client.post("/api/reset")


def test_scenario_bank_failure_after_pin_is_not_reported_as_success(monkeypatch):
    """Błąd BankService po poprawnym PIN-ie nie daje fałszywego potwierdzenia."""
    client, steps = _client(monkeypatch, [("pay_bill", {"bill": "Tauron"})])
    try:
        _turn(client, "Opłać rachunek Tauron")
        _turn(client, "kredytową")

        def fail_payment(card_id, bill_id):
            raise ValueError("Bill already paid")

        monkeypatch.setattr(server.bank, "pay_bill_with_card", fail_payment)
        result = _pin(client, "1234")
        assert result["pin_ok"] is True
        assert result["state"]["pending_operation"] is None
        assert not server.bank.bills["bill-001"].is_paid()
        assert "gotowe" not in result["reply"].lower()
        assert not steps
    finally:
        client.post("/api/reset")
