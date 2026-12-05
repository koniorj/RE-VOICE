"""Kontrakt NLU: z tekstu z ASR (i krótkiego stanu rozmowy) do {intent, topic, slots}.

LLM tylko rozpoznaje zamiar i parametry. Nie wykonuje operacji i nie mówi, co się stało:
to robi menedżer dialogu na podstawie wyników z banku (bank/service.py).
"""
from __future__ import annotations

from dataclasses import dataclass, field

OPERATION_INTENTS = [
    "get_balance",
    "get_transactions",
    "get_atm_limit",
    "change_atm_limit",
    "block_card",
    "unblock_card",
    "pay_bill",
]
DIALOG_INTENTS = ["confirm", "deny", "cancel_last", "repeat", "faq", "unknown"]
INTENTS = OPERATION_INTENTS + DIALOG_INTENTS

FAQ_TOPICS = [
    "abroad",
    "address",
    "app_error",
    "business_loan",
    "card_issues",
    "cash_deposit",
    "direct_debit",
    "high_value_payment",
    "joint_account",
]
SLOT_KEYS = ["card", "new_limit_pln", "bill", "n"]
_INT_SLOTS = {"new_limit_pln", "n"}

# Etykiety z data/ground_truth.json (MInDS-14) -> (intent, topic) w naszym kontrakcie.
_LABEL_TO_INTENT = {
    "balance": "get_balance",
    "latest_transactions": "get_transactions",
    "atm_limit": "get_atm_limit",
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
    slots: dict = field(default_factory=dict)


SYSTEM_PROMPT = f"""Jesteś modułem rozumienia języka w asystencie głosowym banku. \
Tekst pochodzi z rozpoznawania mowy i może zawierać błędy, przejęzyczenia i urwane zdania.
Zwróć WYŁĄCZNIE jeden obiekt JSON w formacie:
{{"intent": "...", "topic": null, "slots": {{}}}}

Dozwolone wartości intent: {", ".join(INTENTS)}.
Gdy intent to faq, pole topic musi być jednym z: {", ".join(FAQ_TOPICS)}. W pozostałych przypadkach topic to null.
Dozwolone klucze w slots: card (końcówka numeru karty, np. "4417"), new_limit_pln (liczba złotych), \
bill (nazwa rachunku), n (liczba transakcji do podania).

Zasady:
- Gdy w stanie rozmowy jest operacja oczekująca na potwierdzenie: "tak", "potwierdzam", "dobrze" to confirm; \
"nie", "anuluj", "jednak nie", "zostaw" to deny.
- "Anuluj", "cofnij to" bez operacji oczekującej to cancel_last.
- Jeśli klient zmienił zdanie, wybierz jego OSTATNI zamiar.
- Nie zgaduj. Gdy wypowiedź jest niejasna lub nie dotyczy banku, zwróć intent unknown.

Przykłady:
Wypowiedź: "ile mam teraz pieniędzy na koncie" -> {{"intent": "get_balance", "topic": null, "slots": {{}}}}
Wypowiedź: "zgubiłem kartę, zablokuj ją" -> {{"intent": "block_card", "topic": null, "slots": {{}}}}
Wypowiedź: "ustaw limit w bankomacie na 2000 złotych" -> {{"intent": "change_atm_limit", "topic": null, "slots": {{"new_limit_pln": 2000}}}}
Wypowiedź: "chcę założyć konto z partnerem" -> {{"intent": "faq", "topic": "joint_account", "slots": {{}}}}
"""


def build_messages(
    utterance: str,
    *,
    pending_summary: str | None = None,
    last_operation_summary: str | None = None,
    history: list[tuple[str, str]] | None = None,
) -> list[dict]:
    """history: ostatnie pary (wypowiedź klienta, odpowiedź asystenta), od najstarszej."""
    past = ""
    if history:
        lines = [f'- klient: "{u}" / asystent: "{a[:200]}"' for u, a in history]
        past = "Poprzednie wymiany (od najstarszej):\n" + "\n".join(lines) + "\n"
    state = (
        past
        + "Stan rozmowy:\n"
        f"- operacja oczekująca na potwierdzenie: {pending_summary or 'brak'}\n"
        f"- ostatnia operacja: {last_operation_summary or 'brak'}\n"
        f'Wypowiedź klienta: "{utterance}"'
    )
    return [
        {"role": "system", "content": SYSTEM_PROMPT},
        {"role": "user", "content": state},
    ]


def parse_nlu(obj: dict) -> Nlu:
    """Waliduje JSON z modelu. Rzuca ValueError przy niepoprawnym kształcie."""
    if not isinstance(obj, dict):
        raise ValueError("NLU: oczekiwano obiektu JSON.")
    intent = obj.get("intent")
    if intent not in INTENTS:
        raise ValueError(f"NLU: niedozwolony intent {intent!r}.")
    topic = obj.get("topic")
    if intent == "faq":
        if topic not in FAQ_TOPICS:
            raise ValueError(f"NLU: niedozwolony temat faq {topic!r}.")
    else:
        topic = None
    raw_slots = obj.get("slots") or {}
    if not isinstance(raw_slots, dict):
        raise ValueError("NLU: slots musi być obiektem.")
    slots: dict = {}
    for key, value in raw_slots.items():
        if key not in SLOT_KEYS or value is None:
            continue
        if key in _INT_SLOTS:
            try:
                slots[key] = int(value)
            except (TypeError, ValueError):
                continue
        else:
            slots[key] = str(value)
    return Nlu(intent=intent, topic=topic, slots=slots)
