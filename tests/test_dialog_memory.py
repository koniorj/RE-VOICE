"""Pamięć rozmówcy, powitanie jednorazowe i odwołania do historii."""

from revoice.bank.demo import DEMO_CUSTOMER_ID, create_demo_bank
from revoice.clients import llm
from revoice.dialog.demo_dialog import DemoDialog
from revoice.dialog.nlu import Nlu


def _dialog(monkeypatch, intent="answer_from_context"):
    class ModelResult:
        model = "memory-fake"

    monkeypatch.setattr(llm, "chat_json", lambda *a, **k: (Nlu(intent), ModelResult()))
    bank = create_demo_bank()
    return DemoDialog(bank, DEMO_CUSTOMER_ID)


def test_assistant_introduces_itself_only_on_first_nonempty_turn(monkeypatch):
    dialog = _dialog(monkeypatch)
    empty = dialog.respond("   ")
    assert "asystentem AI" not in empty.reply
    first = dialog.respond("Cześć")
    second = dialog.respond("Co możesz zrobić?")
    assert "asystentem AI" in first.reply
    assert "asystentem AI" not in second.reply


def test_explicit_user_name_is_recalled_separately_from_account_owner(monkeypatch):
    dialog = _dialog(monkeypatch)
    dialog.respond("Jestem Justyna")
    answer = dialog.respond("Jak mam na imię?").reply
    assert "Justyna" in answer
    assert "Ewa Kowalska" not in answer


def test_missing_user_name_is_not_guessed_from_account_owner(monkeypatch):
    dialog = _dialog(monkeypatch)
    answer = dialog.respond("Jak mam na imię?").reply
    assert "Ewa Kowalska" in answer
    assert dialog.user_name is None


def test_english_name_introduction_is_remembered(monkeypatch):
    dialog = _dialog(monkeypatch)
    dialog.respond("My name is Alex")
    answer = dialog.respond("What is my name?").reply
    assert "Alex" in answer


def test_recall_question_uses_previous_user_question_not_assistant_text(monkeypatch):
    dialog = _dialog(monkeypatch)
    dialog.respond("Ile mam lat?")
    answer = dialog.respond("O co zapytałam przed chwilą?").reply
    assert "Ile mam lat?" in answer
    assert "asystent" not in answer.lower()


def test_recall_previous_utterance_returns_user_words(monkeypatch):
    dialog = _dialog(monkeypatch)
    dialog.respond("Proszę pokazać moje rachunki")
    answer = dialog.respond("Co powiedziałam przed chwilą?").reply
    assert "Proszę pokazać moje rachunki" in answer
