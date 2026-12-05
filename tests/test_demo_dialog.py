import json

import pytest

from revoice.bank.demo import DEMO_CUSTOMER_ID, create_demo_bank, snapshot

from revoice.audio.chunking import split_sentences
from revoice.audio.normalize import clean_for_tts, grosze_to_words
from revoice.clients import llm
from revoice.dialog.demo_dialog import DemoDialog
from revoice.dialog.nlu import Nlu

BANK_ID = DEMO_CUSTOMER_ID


def make():
    bank = create_demo_bank()
    return bank, DemoDialog(bank, DEMO_CUSTOMER_ID)


def fake_nlu(monkeypatch, intent, topic=None, slots=None):
    class R:
        model = "fake"

    monkeypatch.setattr(llm, "chat_json", lambda *a, **k: (Nlu(intent, topic, slots or {}), R()))


READ_INTENTS = [
    ("get_balance", None), ("get_transactions", None), ("get_limit", None), ("get_card_status", None), ("get_bills", None),
    ("confirm", None), ("deny", None), ("cancel_last", None), ("repeat", None), ("faq", "card_issues"), ("unknown", None),
]


@pytest.mark.parametrize("intent,topic", READ_INTENTS)
def test_read_and_dialog_intents_never_change_bank(monkeypatch, intent, topic):
    fake_nlu(monkeypatch, intent, topic)
    bank, d = make()
    before = json.dumps(snapshot(bank), sort_keys=True)
    assert d.respond("cokolwiek").reply
    assert json.dumps(snapshot(bank), sort_keys=True) == before


def test_balance_from_bank_in_words(monkeypatch):
    fake_nlu(monkeypatch, "get_balance")
    _, d = make()
    assert "cztery tysiące pięćset złotych pięćdziesiąt groszy" in d.respond("ile mam").reply


def test_transactions_newest_first(monkeypatch):
    fake_nlu(monkeypatch, "get_transactions")
    _, d = make()
    reply = d.respond("ostatnie operacje").reply
    assert reply.index("Sklep spożywczy") < reply.index("Wynagrodzenie")
    assert "wydatek" in reply and "wpływ" in reply


def test_block_card_two_phase(monkeypatch):
    fake_nlu(monkeypatch, "block_card")
    bank, d = make()
    r = d.respond("zablokuj kartę")
    assert "Której karty" in r.reply
    r = d.respond("debetową")
    assert "Czy na pewno zablokować" in r.reply
    assert bank.cards["debit-4321"].is_active()  # jeszcze nic się nie stało
    r = d.respond("tak")
    assert r.intent == "confirm" and "została zablokowana" in r.reply
    assert bank.cards["debit-4321"].is_blocked()


def test_deny_keeps_card_active(monkeypatch):
    fake_nlu(monkeypatch, "block_card", slots={"card": "4321"})
    bank, d = make()
    assert "Czy na pewno" in d.respond("zablokuj kartę 4321").reply
    assert "Niczego nie zmieniłam" in d.respond("nie").reply
    assert bank.cards["debit-4321"].is_active()


def test_cancel_last_proposes_undo(monkeypatch):
    fake_nlu(monkeypatch, "block_card", slots={"card": "4321"})
    bank, d = make()
    d.respond("zablokuj kartę 4321")
    d.respond("tak")
    fake_nlu(monkeypatch, "cancel_last")
    assert "odblokować" in d.respond("cofnij to").reply
    assert bank.cards["debit-4321"].is_blocked()
    d.respond("tak")
    assert bank.cards["debit-4321"].is_active()


def test_pay_bill_asks_which_then_pays(monkeypatch):
    fake_nlu(monkeypatch, "pay_bill")
    bank, d = make()
    assert "Który rachunek" in d.respond("zapłać rachunek").reply
    assert "Tauron" in d.respond("ten od Taurona").reply
    d.respond("tak")
    assert bank.bills["bill-001"].is_paid() and not bank.bills["bill-002"].is_paid()
    assert bank.get_balance("acc-001") == 450_050 - 18_900


def test_confirm_without_pending(monkeypatch):
    fake_nlu(monkeypatch, "confirm")
    _, d = make()
    assert "Nie mam żadnej operacji" in d.respond("potwierdzam").reply


def test_llm_error(monkeypatch):
    from revoice.clients._http import ApiError

    def boom(*a, **k):
        raise ApiError("x", 503)

    monkeypatch.setattr(llm, "chat_json", boom)
    assert make()[1].respond("saldo").intent == "error"


def test_greeting_is_classified_by_nlu(monkeypatch):
    fake_nlu(monkeypatch, "greeting")
    assert "Dzień dobry" in make()[1].respond("Dzień dobry").reply


def test_text_helpers():
    assert grosze_to_words(100) == "jeden złoty"
    assert "złote" in grosze_to_words(300)
    assert not any(c.isdigit() for c in clean_for_tts("Masz 25 zł *tyle*"))
    parts = split_sentences("Ala ma kota. " * 40, max_chars=100)
    assert all(len(p) <= 100 for p in parts) and len(parts) > 1


def test_history_keeps_last_twelve_turns_and_reaches_llm(monkeypatch):
    seen = []

    class R:
        model = "fake"

    def fake(messages, **k):
        seen.append(messages[-1]["content"])
        return Nlu("get_balance", None, {}), R()

    monkeypatch.setattr(llm, "chat_json", fake)
    _, d = make()
    for i in range(15):
        d.respond(f"pytanie numer {i}")
    history = seen[-1].split("### HISTORIA ROZMOWY", 1)[1].split("### STAN DIALOGU", 1)[0]
    assert len(d.history) == 12
    assert "pytanie numer 1\n" not in history
    assert "pytanie numer 2" in history and "pytanie numer 13" in history
    assert "pytanie numer 14" not in history
