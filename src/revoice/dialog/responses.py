"""Odpowiedzi asystenta (krok 3 planu): szablony z wyniku operacji + prompt dla odpowiedzi swobodnych.

Operacje (saldo, blokada karty itd.) odpowiadamy szablonami opartymi o wynik z banku:
szybciej niż drugie wywołanie LLM i bez ryzyka fałszywych potwierdzeń. LLM piszemy tylko
odpowiedzi informacyjne (faq), z poniższym promptem pod syntezę mowy.
"""
from __future__ import annotations

from typing import Any
from revoice.clients.llm import chat, LlmJsonError
from revoice.clients._http import ApiError

# Prompt pod TTS: modele domyślnie piszą długo, z listami i symbolami, które brzmią źle.
SPEECH_STYLE_PROMPT = (
    "Odpowiadaj krótko, maksymalnie 1-2 zdaniami, w naturalnym języku mówionym. "
    "Nie używaj znaków specjalnych, gwiazdek, list ani cyfr zapisanych symbolami: "
    "kwoty i liczby zapisuj słownie. "
    "Mów wyłącznie to, co wynika z przekazanego wyniku operacji. Nie deklaruj niczego, czego nie ma w wyniku."
)

FAQ_KNOWLEDGE_BASE = {
    "abroad": "Płatności kartą za granicą są bezpłatne w strefie euro, a przewalutowanie odbywa się po kursie organizacji płatniczej.",
    "address": "Adres korespondencyjny można zmienić w aplikacji mobilnej lub w dowolnym oddziale banku.",
    "app_error": "W razie błędu aplikacji mobilnej zalecamy jej aktualizację do najnowszej wersji lub ponowne uruchomienie telefonu.",
    "business_loan": "Kredyt firmowy dostępny jest dla firm działających minimum dwanaście miesięcy, do kwoty pięciuset tysięcy złotych.",
    "card_issues": "W przypadku uszkodzenia lub zagubienia karty możesz ją natychmiast zablokować i zamówić nową w aplikacji.",
    "cash_deposit": "Wpłaty gotówki we wpłatomatach naszego banku są darmowe i księgowane natychmiast na koncie.",
    "direct_debit": "Polecenie zapłaty pozwala automatycznie opłacać cykliczne rachunki i można je w każdej chwili odwołać.",
    "high_value_payment": "Przelewy powyżej pięćdziesięciu tysięcy złotych wymagają dodatkowej autoryzacji telefonicznej.",
    "joint_account": "Konto wspólne mogą założyć dwie pełnoletnie osoby, a obie mają pełny dostęp do środków i własne karty.",
}


def greeting() -> str:
    return "Dzień dobry! Jestem asystentem głosowym banku opartym na modelu językowym. W czym mogę Ci dzisiaj pomóc?"


def out_of_scope() -> str:
    return "Nie jestem w stanie odpowiedzieć na to pytanie, bo jestem agentem bankowym. Mogę pomóc w sprawdzeniu salda, kartach lub rachunkach."


def asr_empty() -> str:
    return "Przepraszam, nie dosłyszałem. Czy możesz powtórzyć?"


def unknown_intent() -> str:
    return "Nie do końca zrozumiałem prośbę. Możesz zapytać o saldo, transakcje, limity, opłacenie rachunku lub blokadę karty."


def ask_missing(intent: str, missing_slots: list[str]) -> str:
    if "card" in missing_slots:
        return "O którą kartę chodzi? Podaj końcówkę jej numeru."
    if "new_limit_pln" in missing_slots:
        return "Na jaką kwotę w złotych mam ustawić nowy limit w bankomacie?"
    if "bill" in missing_slots:
        return "Który rachunek chcesz opłacić?"
    return "Brakuje mi kilku informacji, aby wykonać tę operację. Czy możesz doprecyzować?"


def answer_faq(topic: str | None, user_utterance: str) -> str:
    """Generuje krótką, mówioną odpowiedź na pytanie FAQ z użyciem LLM i SPEECH_STYLE_PROMPT."""
    context = FAQ_KNOWLEDGE_BASE.get(topic or "", "Brak szczegółowych danych w bazie wiedzy.")
    messages = [
        {
            "role": "system",
            "content": f"{SPEECH_STYLE_PROMPT}\n\nINFORMACJA BANKOWA DO PRZEKAZANIA:\n{context}",
        },
        {"role": "user", "content": user_utterance},
    ]
    try:
        res = chat(messages, max_tokens=150, temperature=0.2, json_mode=False)
        if res.text:
            return res.text
    except (ApiError, LlmJsonError, Exception):
        pass
    # Fallback deterministyczny, gdyby LLM nie odpowiedział
    return context


def from_bank_result(result: dict[str, Any]) -> str:
    """Buduje odpowiedź głosową wyłącznie na podstawie twardego wyniku z bank/service.py."""
    status = result.get("status")
    op = result.get("op")
    data = result.get("data") or {}

    if status == "error":
        reason = result.get("reason", "Nie udało się wykonać operacji.")
        return f"Niestety, operacja nie powiodła się. {reason}"

    if status == "cancelled":
        return "Dobrze, anulowałem tę operację. W czym jeszcze mogę pomóc?"

    if status == "pending":
        if op == "block_card":
            card = data.get("card", "wybraną")
            return f"Czy na pewno chcesz zablokować kartę o końcówce {card}?"
        if op == "unblock_card":
            card = data.get("card", "wybraną")
            return f"Czy na pewno chcesz odblokować kartę o końcówce {card}?"
        if op == "change_atm_limit":
            limit_val = data.get("new_limit_pln", "")
            return f"Czy potwierdzasz zmianę limitu wypłat w bankomacie na {limit_val} złotych?"
        if op == "pay_bill":
            bill = data.get("bill", "wskazany rachunek")
            amount = data.get("amount", "")
            return f"Czy potwierdzasz opłacenie rachunku {bill} na kwotę {amount} złotych?"
        return "Czy potwierdzasz wykonanie tej operacji?"

    if status == "executed":
        if op == "get_balance":
            bal = data.get("balance", 0)
            return f"Twoje aktualne saldo wynosi {bal} złotych."
        if op == "get_transactions":
            txs = data.get("transactions") or []
            if not txs:
                return "Nie masz jeszcze żadnych zarejestrowanych transakcji."
            opis = ", ".join(f"{t['title']} na {abs(t['amount'])} złotych" for t in txs[:3])
            return f"Ostatnie operacje na koncie to: {opis}."
        if op == "get_atm_limit":
            lim = data.get("atm_limit", 0)
            return f"Twój obecny dzienny limit wypłat z bankomatu wynosi {lim} złotych."
        if op == "change_atm_limit":
            lim = data.get("atm_limit", 0)
            return f"Gotowe. Nowy limit wypłat w bankomacie to {lim} złotych."
        if op == "block_card":
            card = data.get("card", "")
            return f"Karta o końcówce {card} została zablokowana."
        if op == "unblock_card":
            card = data.get("card", "")
            return f"Karta o końcówce {card} została odblokowana."
        if op == "pay_bill":
            bill = data.get("bill", "rachunek")
            bal = data.get("balance", 0)
            return f"Opłaciłem rachunek {bill}. Twoje nowe saldo to {bal} złotych."

    return "Operacja została przetworzona."


def already_executed_offer_undo(last_op: dict[str, Any]) -> str:
    """Gdy użytkownik mówi 'anuluj' po tym, jak operacja została już zatwierdzona."""
    op_name = last_op.get("label", "ostatnia operacja")
    return f"Ta operacja, czyli {op_name}, została już wykonana. Czy chcesz, abym ją teraz cofnął?"