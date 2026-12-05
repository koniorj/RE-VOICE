"""Kontrakt NLU + generowanie odpowiedzi kontekstowej."""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from typing import Any

OPERATION_INTENTS = [
    "get_balance",
    "get_transactions",
    "get_limit",
    "set_limit",
    "get_card_status",
    "block_card",
    "unblock_card",
    "get_bills",
    "pay_bill",
    "transfer",
]

DIALOG_INTENTS = [
    "confirm",
    "deny",
    "cancel_last",
    "repeat",
    "faq",
    "answer_from_context",  # pytania o dane użytkownika/konta (np. nazwisko, suma rachunków) lub naturalna rozmowa
    "greeting",
    "goodbye",
    "handover",
    "out_of_scope",
    "unknown",
]

INTENTS = OPERATION_INTENTS + DIALOG_INTENTS

FAQ_TOPICS = {
    "abroad": "płatności i używanie karty za granicą, waluty obce, przewalutowanie",
    "address": "zmiana adresu zamieszkania lub korespondencyjnego, aktualizacja danych",
    "app_error": "błędy logowania, awarie aplikacji lub bankowości internetowej",
    "business_loan": "kredyty i pożyczki dla firm",
    "card_issues": "zgubiona lub uszkodzona karta, PIN, odrzucona płatność kartą",
    "cash_deposit": "wpłata gotówki we wpłatomacie lub oddziale",
    "direct_debit": "polecenie zapłaty i cykliczne opłacanie rachunków",
    "high_value_payment": "wysoka kwota transakcji i wymagane potwierdzenia",
    "joint_account": "konto wspólne, współwłaściciel rachunku, konto z partnerem",
}

SLOT_KEYS = ["card", "limit_type", "new_limit_pln", "amount_pln", "recipient", "bill", "n"]
LIMIT_TYPES = ("ATM", "CARD", "ONLINE")

# Stare nazwy intencji (limit wypłat z bankomatu) działają dalej jako aliasy nowych.
_INTENT_ALIASES = {"get_atm_limit": ("get_limit", "ATM"), "change_atm_limit": ("set_limit", "ATM")}
_INT_SLOTS = {"new_limit_pln", "n"}
_FLOAT_SLOTS = {"amount_pln"}

_LABEL_TO_INTENT = {
    "balance": "get_balance",
    "latest_transactions": "get_transactions",
    "atm_limit": "get_limit",
    "freeze": "block_card",
    "pay_bill": "pay_bill",
}


def from_ground_truth(label: str) -> tuple[str, str | None]:
    if label in _LABEL_TO_INTENT:
        return _LABEL_TO_INTENT[label], None
    if label in FAQ_TOPICS:
        return "faq", label
    raise KeyError(f"Nieznana etykieta intencji: {label}")


@dataclass
class Nlu:
    intent: str
    topic: str | None = None
    slots: dict[str, Any] = field(default_factory=dict)
    reply: str | None = None  # Naturalna odpowiedź wygenerowana przez LLM na bazie kontekstu


SYSTEM_PROMPT = f"""Jesteś inteligentnym mózgiem głosowego asystenta bankowego (rodzaj żeński).
Klient mówi po polsku lub po angielsku. Pole `reply` pisz w języku podanym w `response_language` ("pl" lub "en"); nazwy intencji, tematów i slotów zawsze zostają takie, jak poniżej.
Tekst pochodzi z ASR (może zawierać błędy fonetyczne, np. "popłacz rachunek" = "opłać rachunek", "opać wszystko" = "opłać wszystko").

Zwróć WYŁĄCZNIE obiekt JSON:
{{"intent": "...", "topic": null, "slots": {{}}, "reply": "..."}}

### DOZWOLONE INTENCJE (`intent`):
- get_balance, get_transactions, get_limit, set_limit, get_card_status, block_card, unblock_card, get_bills, pay_bill, transfer
- confirm, deny, cancel_last, repeat, faq, answer_from_context, greeting, goodbye, handover, out_of_scope, unknown

### TEMATY FAQ (`topic` gdy `intent == "faq"`):
{chr(10).join(f"- {k}: {v}" for k, v in FAQ_TOPICS.items())}

### Wybór intencji:
- Najpierw ustal, czego chce klient. Powitanie na początku i wzmianka o rodzaju karty to tło.
- Jeżeli temat jest na liście FAQ, zwróć "faq" i dokładną nazwę tematu. Problem z użyciem karty lub odrzucane płatności to card_issues. Pytanie, czy karta jest aktywna, to get_card_status. Wyraźne żądanie zablokowania to block_card.
- Wpłacanie gotówki na własne konto to cash_deposit, także gdy ASR przekręci słowo „wpłatomat”. Duże płatności i wysokie kwoty to high_value_payment. Gdy klient chce poznać swój konkretny limit, wybierz get_limit.
- Pytanie o historię operacji to get_transactions. Prośba o opłacenie rachunku, także kartą, to pay_bill. Jeśli nie wiadomo którego, pomiń slot bill. Pytanie o mechanizm płatności cyklicznych to faq i direct_debit.

### ZASADY AUTONOMII I INTELIGENCJI:
1. **Korzystaj z kontekstu i historii**: W wiadomości użytkownika dostajesz stan konta, stan dialogu oraz do 12 ostatnich wymian rozmowy. Bieżąca wypowiedź jest podana osobno.
2. **Pole `reply` (odpowiedź głosowa pod TTS)**:
   - Zawsze generuj naturalną, krótką odpowiedź po polsku (1-2 zdania, bez znaków specjalnych i list, kwoty słownie).
   - Rozróżniaj rozmówcę od właściciela konta. `owner` to właściciel konta demonstracyjnego; `conversation_user_name` zawiera imię rozmówcy tylko wtedy, gdy sam je podał. Nigdy nie wywnioskuj imienia rozmówcy z pola `owner`.
   - Jeśli klient pyta o właściciela konta, odpowiadaj z pola `owner`. Jeśli pyta o własne imię, użyj wyłącznie `conversation_user_name`; gdy jest null, powiedz, że rozmówca go nie podał.
   - Inne pytania o dane konta (np. saldo rachunków razem) odpowiadaj wyłącznie na podstawie przekazanych danych.
   - Jeśli klient pyta o prywatną informację, której nie ma w danych konta ani historii (np. wiek), powiedz krótko, że jej nie znasz. Nie zastępuj tego ogólną odmową obsługi tematów pozabankowych.
   - Przy pytaniach odnoszących się do rozmowy (np. "co powiedziałam przed chwilą?", "o co pytałem?", "dlaczego tak mało?") ustal, czy chodzi o wypowiedź klienta czy asystenta. Odpowiadaj wyłącznie na podstawie historii; nie przypisuj klientowi wypowiedzi asystenta ani odwrotnie. Gdy historia nie zawiera potrzebnej informacji, powiedz to wprost.
   - Krótkie potwierdzenia (np. "dobrze", "okej") interpretuj w kontekście ostatniej wypowiedzi asystenta. Ustaw `confirm` tylko wtedy, gdy istnieje oczekująca operacja bankowa i klient jednoznacznie ją zatwierdza; w pozostałych sytuacjach odpowiedz kontekstowo albo dopytaj.
   - Jeśli klient prowadzi luźną rozmowę lub pyta o pojęcie bankowe poza listą tematów FAQ, wybierz `answer_from_context` i odpowiedz w `reply`.
   - NIGDY nie pisz w `reply`, że operacja zmieniająca stan (blokada karty, przelew, zmiana limitu, opłacenie rachunku) została już wykonana — od tego jest kod banku po potwierdzeniu.
2a. **Limity kart (`get_limit`, `set_limit`)**: karty mają dzienne limity trzech rodzajów. Slot `limit_type` ma wartość "ATM" (wypłaty z bankomatu), "CARD" (płatności kartą) albo "ONLINE" (płatności internetowe). Slot `card` to "debit" / "credit" albo cztery ostatnie cyfry. Przy `set_limit` kwotę w złotych podaj jako liczbę w `new_limit_pln` (np. "dwa tysiące" -> 2000). Pytanie o limit bez rodzaju to `get_limit` bez `limit_type`. Nie zgaduj brakujących slotów.
3. **Opłacanie wielu rachunków (`pay_bill`)**:
   - Jeśli klient mówi "opłać wszystkie rachunki", "opłać wszystko", "zapłać oba" -> ustaw `intent: "pay_bill"`, `slots: {{"bill": "ALL"}}`.
   - Jeśli wskazuje konkretny rachunek (np. "Tauron", "prąd", "Orange", "internet") -> ustaw dopasowaną nazwę w `slots: {{"bill": "..."}}`.
4. **Kontekst dopytania (`parametr, o który asystent dopytuje`)**:
   - Jeśli asystent przed chwilą zapytał "Który rachunek opłacić?", a klient odpowiada "wszystkie" lub "ten pierwszy" -> to nadal `pay_bill` z odpowiednim slotem `bill`!
5. **Błędy ASR**: Interpretuj wypowiedzi fonetycznie w kontekście bankowym ("popłacz" -> opłać, "opać" -> opłać). `unknown` używaj TYLKO dla całkowitego bełkotu bez sensu.
"""


def build_messages(
    utterance: str,
    *,
    pending_summary: str | None = None,
    last_operation_summary: str | None = None,
    history: list[dict[str, str]] | None = None,
    awaiting_summary: str | None = None,
    state: dict[str, Any] | None = None,
    lang: str = "pl",
) -> list[dict[str, str]]:
    # Do 12 ostatnich pełnych wymian (24 wiadomości: klient + asystent).
    recent_history = (history or [])[-24:]
    history_lines = []
    for msg in recent_history:
        role = "Klient" if msg.get("role") == "user" else "Asystent"
        history_lines.append(f"{role}: {msg.get('content', '')}")
    history_block = "\n".join(history_lines) if history_lines else "brak"

    # Pełny kontekst konta dla modelu (w tym imię i nazwisko właściciela, rachunki, karty)
    # Keep conversational recall grounded in the supplied, role-labelled history.
    safe_state = {
        "owner": (state or {}).get("user"),
        "conversation_user_name": (state or {}).get("conversation_user_name"),
        "balance_pln": (state or {}).get("balance"),
        "cards": (state or {}).get("cards"),  # każda karta ma też dzienne limity w złotych
        "bills": (state or {}).get("bills"),
        "recent_transactions": ((state or {}).get("transactions") or [])[:5],
    }

    # ASR czasem zapisuje polskie „kw” fonetycznie jako „kv”.
    utterance = re.sub(r"\bkvot(?=a\b|y\b|ę\b|ą\b|ach\b|om\b)", "kwot", utterance, flags=re.I)
    user_prompt = (
        f"### DANE KONTA KLIENTA:\n{json.dumps(safe_state, ensure_ascii=False)}\n\n"
        f"### HISTORIA ROZMOWY (do 12 ostatnich wymian; bieżąca wypowiedź jest poniżej):\n{history_block}\n\n"
        f"### STAN DIALOGU:\n"
        f"- response_language: {lang}\n"
        f"- operacja oczekująca na potwierdzenie: {pending_summary or 'brak'}\n"
        f"- parametr, o który asystent dopytuje: {awaiting_summary or 'brak'}\n"
        f"- ostatnio wykonana operacja: {last_operation_summary or 'brak'}\n\n"
        f'### BIEŻĄCA WYPOWIEDŹ KLIENTA:\n"{utterance}"'
    )
    return [
        {"role": "system", "content": SYSTEM_PROMPT},
        {"role": "user", "content": user_prompt},
    ]


def parse_nlu(obj: dict) -> Nlu:
    if not isinstance(obj, dict):
        raise ValueError("NLU: oczekiwano obiektu JSON.")
    intent = obj.get("intent")
    topic = obj.get("topic")
    if intent in FAQ_TOPICS:
        intent, topic = "faq", intent
    alias_type = None
    if intent in _INTENT_ALIASES:
        intent, alias_type = _INTENT_ALIASES[intent]
    if intent not in INTENTS:
        # Zamiast wywalać błąd lub wpadać w unknown, traktujemy jako odpowiedź kontekstową
        intent = "answer_from_context"

    if intent == "faq" and topic not in FAQ_TOPICS:
        intent = "answer_from_context"
        topic = None
    elif intent != "faq":
        topic = None

    raw_slots = obj.get("slots") or {}
    slots: dict[str, Any] = {}
    if isinstance(raw_slots, dict):
        for key, value in raw_slots.items():
            if key not in SLOT_KEYS or value is None:
                continue
            if key in _INT_SLOTS:
                m = re.search(r"-?\d+", str(value).replace(" ", ""))
                if m:
                    slots[key] = int(m.group())
            elif key in _FLOAT_SLOTS:
                m = re.search(r"-?\d+(?:[.,]\d+)?", str(value).replace(" ", ""))
                if m:
                    slots[key] = float(m.group().replace(",", "."))
            elif key == "limit_type":
                val = str(value).strip().upper()
                if val in LIMIT_TYPES:
                    slots[key] = val
            else:
                val = str(value).strip()
                if val:
                    slots[key] = val
    if alias_type and "limit_type" not in slots:
        slots["limit_type"] = alias_type

    reply = obj.get("reply")
    reply_str = (str(reply).strip() or None) if reply is not None else None
    return Nlu(intent=intent, topic=topic, slots=slots, reply=reply_str)
