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
DIALOG_INTENTS = [
    "confirm", "deny", "cancel_last", "repeat", "faq",
    "greeting", "gratitude", "goodbye", "help", "out_of_scope", "unknown",
    "acknowledgement", "recall_name", "recall_previous", "get_currency", "identity",
]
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
- Krótkie zwroty społeczne klasyfikuj jako greeting, gratitude albo goodbye, nigdy jako out_of_scope.
- Pytanie „co możesz zrobić?” lub „w czym możesz pomóc?” klasyfikuj jako help.
- „Jak mam na imię?” klasyfikuj jako recall_name; pytanie o poprzednią wypowiedź jako recall_previous.
- Pytanie o walutę konta klasyfikuj jako get_currency, a „jakim jestem użytkownikiem?” jako identity.
- Krótkie „dobra”, „okej” lub „ok” bez oczekującej operacji to acknowledgement.
- out_of_scope wybieraj wyłącznie dla jasnych pytań niezwiązanych z bankiem; samo powitanie,
  podziękowanie, krótkie potwierdzenie lub prośba o pomoc nie jest out_of_scope.
- Gdy w stanie rozmowy jest operacja oczekująca na potwierdzenie: "tak", "potwierdzam", "dobrze" to confirm; \
"nie", "anuluj", "jednak nie", "zostaw" to deny.
- "Anuluj", "cofnij to" bez operacji oczekującej to cancel_last.
- Jeśli klient zmienił zdanie, wybierz jego OSTATNI zamiar (uwzględniając historię rozmowy).
- Gdy pytanie jest zrozumiałe, ale zupełnie nie dotyczy bankowości (np. pogoda, sport, żarty, wiedza ogólna), zwróć intent out_of_scope.
- Gdy wypowiedź jest urwana, niezrozumiała lub to błąd rozpoznawania mowy, zwróć intent unknown.

Przykłady:
Wypowiedź: "ile mam teraz pieniędzy na koncie" -> {{"intent": "get_balance", "topic": null, "slots": {{}}}}
Wypowiedź: "zgubiłem kartę, zablokuj ją" -> {{"intent": "block_card", "topic": null, "slots": {{}}}}
Wypowiedź: "ustaw limit w bankomacie na 2000 złotych" -> {{"intent": "change_atm_limit", "topic": null, "slots": {{"new_limit_pln": 2000}}}}
Wypowiedź: "chcę założyć konto z partnerem" -> {{"intent": "faq", "topic": "joint_account", "slots": {{}}}}
Wypowiedź: "Dzień dobry" -> {{"intent": "greeting", "topic": null, "slots": {{}}}}
Wypowiedź: "Dziękuję" -> {{"intent": "gratitude", "topic": null, "slots": {{}}}}
Wypowiedź: "Co możesz zrobić?" -> {{"intent": "help", "topic": null, "slots": {{}}}}
Wypowiedź: "Jak mam na imię?" -> {{"intent": "recall_name", "topic": null, "slots": {{}}}}
Wypowiedź: "Jaka była moja poprzednia wypowiedź?" -> {{"intent": "recall_previous", "topic": null, "slots": {{}}}}
Wypowiedź: "W jakiej walucie jest moje konto?" -> {{"intent": "get_currency", "topic": null, "slots": {{}}}}
"""

def build_messages(
    utterance: str,
    *,
    history: list[dict] | None = None,
    pending_summary: str | None = None,
    last_operation_summary: str | None = None,
) -> list[dict]:
    # Do 12 ostatnich wypowiedzi użytkownika i odpowiedzi asystenta.
    recent = (history or [])[-24:]
    history_lines = "\n".join(
        f"- {'Klient' if m['role'] == 'user' else 'Asystent'}: {m['content']}"
        for m in recent
    ) or "brak"

    state = (
        f"Ostatnie wypowiedzi w rozmowie:\n{history_lines}\n\n"
        "Stan rozmowy:\n"
        f"- operacja oczekująca na potwierdzenie: {pending_summary or 'brak'}\n"
        f"- ostatnia operacja: {last_operation_summary or 'brak'}\n"
        f'Aktualna wypowiedź klienta: "{utterance}"'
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
