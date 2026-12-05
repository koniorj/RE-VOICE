"""Dialog manager: coordinates NLU, bank operations, and short conversation history."""
from __future__ import annotations

import re
import time
import unicodedata
from dataclasses import dataclass
from typing import Any

from ..audio.normalize import digits_to_words, grosze_to_words
from ..clients import llm
from ..clients._http import ApiError
from ..config import ConfigError
from . import responses
from .nlu import Nlu, build_messages, parse_nlu
from ..bank.service import BankingService

FAQ = {
    "abroad": "Kartą można płacić za granicą. Przed wyjazdem warto włączyć płatności zagraniczne w aplikacji bankowej i sprawdzić dzienny limit.",
    "address": "Adres zamieszkania można zmienić w aplikacji bankowej, w ustawieniach profilu, albo w placówce z dokumentem tożsamości.",
    "app_error": "Przy problemach z logowaniem do aplikacji warto ją zaktualizować i zalogować się ponownie. Jeśli to nie pomoże, trzeba zresetować dostęp na infolinii.",
    "business_loan": "Pożyczki dla firm obsługują doradcy biznesowi. Szczegóły i warunki ustala się indywidualnie.",
    "card_issues": "Gdy karta nie działa, warto sprawdzić, czy nie jest zablokowana i czy nie przekroczono limitu.",
    "cash_deposit": "Gotówkę można wpłacić na własne konto we wpłatomacie, używając karty i kodu PIN.",
    "direct_debit": "Polecenie zapłaty pozwala automatycznie opłacać stałe rachunki z konta. Ustawia się je w aplikacji albo u dostawcy usługi.",
    "high_value_payment": "Płatności na wysokie kwoty mogą wymagać dodatkowego potwierdzenia, a ich wysokość ogranicza dzienny limit.",
    "joint_account": "Konto wspólne mogą założyć dwie pełnoletnie osoby. Obie mają dostęp do środków, a zakres uprawnień ustala się przy otwarciu konta.",
}

_CARD_WORDS = {
    "debit": ("karta debetowa", "karty debetowej", "debetowej"),
    "credit": ("karta kredytowa", "karty kredytowej", "kredytowej"),
}

_YES_RE = re.compile(r"^(tak|potwierdzam|zgadzam się|zgoda|dawaj|wykonaj|ok|okej|dobrze|jasne)\b", re.I)
_NO_RE = re.compile(r"^(nie|anuluj|cofnij|rezygnuję|stop|przerwij|wycofaj|zostaw)\b", re.I)
_UNDO_RE = re.compile(r"\b(anuluj|cofnij|wycofaj|odwróć)\b", re.I)

_UNKNOWN_REPLY = "Nie jestem pewna, czy dobrze zrozumiałam. Mogę podać saldo, ostatnie operacje, limity albo zablokować kartę."
_ERROR_REPLY = "Przepraszam, mam chwilowy problem z połączeniem. Spróbuj za moment."


@dataclass
class DialogResult:
    reply: str
    intent: str
    llm_ms: int = 0
    model: str | None = None
    note: str | None = None


def _grosze(value: Any) -> int:
    return int(round(float(value) * 100))


def _cards(state: dict) -> list[dict]:
    out = []
    for key, card in ((state or {}).get("cards") or {}).items():
        if isinstance(card, dict):
            out.append(
                {
                    "key": key,
                    "last4": str(card.get("last4", "")),
                    "status": str(card.get("status", "")).upper(),
                }
            )
    return out


def _card_forms(card: dict) -> tuple[str, str, str]:
    nom, gen, adj = _CARD_WORDS.get(card["key"], ("karta", "karty", f"o numerze {digits_to_words(card['last4'])}"))
    tail = digits_to_words(card["last4"])
    if tail and card["key"] in _CARD_WORDS:
        return f"{nom} kończąca się na {tail}", f"{gen} kończącej się na {tail}", adj
    if tail:
        return f"karta kończąca się na {tail}", f"karty kończącej się na {tail}", adj
    return nom, gen, adj


def _match_card(text: str, cards: list[dict]) -> dict | None:
    t = (text or "").lower()
    numbers = re.findall(r"\d{4}", t)
    hits = []
    for card in cards:
        if card["last4"] and card["last4"] in numbers:
            hits.append(card)
        elif card["key"] == "debit" and "debet" in t:
            hits.append(card)
        elif card["key"] == "credit" and "kredyt" in t:
            hits.append(card)
    return hits[0] if len(hits) == 1 else None


def _smalltalk_reply(text: str) -> tuple[str, str] | None:
    """Rozpoznaje krótkie, jednoznaczne zwroty, których nie warto wysyłać do LLM."""
    normalized = unicodedata.normalize("NFD", (text or "").lower())
    normalized = "".join(ch for ch in normalized if unicodedata.category(ch) != "Mn")
    normalized = re.sub(r"[^a-z0-9 ]", " ", normalized)
    phrase = " ".join(normalized.split())
    replies = {
        "dzien dobry": ("Dzień dobry! W czym mogę pomóc?", "greeting"),
        "dobry dzien": ("Dzień dobry! W czym mogę pomóc?", "greeting"),
        "dobry wieczor": ("Dobry wieczór! W czym mogę pomóc?", "greeting"),
        "czesc": ("Cześć! W czym mogę pomóc?", "greeting"),
        "witam": ("Dzień dobry! W czym mogę pomóc?", "greeting"),
        "hej": ("Cześć! W czym mogę pomóc?", "greeting"),
        "halo": ("Dzień dobry! W czym mogę pomóc?", "greeting"),
        "dziekuje": ("Proszę bardzo. Czy mogę jeszcze w czymś pomóc?", "gratitude"),
        "dzieki": ("Proszę bardzo. Czy mogę jeszcze w czymś pomóc?", "gratitude"),
        "dzieki bardzo": ("Proszę bardzo. Czy mogę jeszcze w czymś pomóc?", "gratitude"),
        "do widzenia": ("Do widzenia! Miłego dnia.", "goodbye"),
        "na razie": ("Do widzenia! Miłego dnia.", "goodbye"),
        "pa": ("Do widzenia! Miłego dnia.", "goodbye"),
        "dobra": ("Jasne. W czym mogę pomóc?", "acknowledgement"),
        "okej": ("Jasne. W czym mogę pomóc?", "acknowledgement"),
        "ok": ("Jasne. W czym mogę pomóc?", "acknowledgement"),
        "co mozesz zrobic": ("Mogę pomóc w sprawdzeniu salda, transakcji, limitu i statusu karty oraz w opłaceniu rachunku.", "help"),
        "w czym mozesz pomoc": ("Mogę pomóc w sprawdzeniu salda, transakcji, limitu i statusu karty oraz w opłaceniu rachunku.", "help"),
    }
    return replies.get(phrase)


def _fold_polish(text: str) -> str:
    normalized = unicodedata.normalize("NFD", (text or "").lower())
    normalized = "".join(ch for ch in normalized if unicodedata.category(ch) != "Mn")
    return " ".join(re.sub(r"[^a-z0-9 ]", " ", normalized).split())


class DialogManager:
    def __init__(self, bank: BankingService | None = None) -> None:
        self.bank = bank or BankingService()
        self.reset()

    def reset(self) -> None:
        self.bank.cancel()
        self.history: list[dict[str, str]] = []
        self.user_facts: dict[str, str] = {}
        self.awaiting_slot: dict[str, Any] | None = None  # np. {"intent": "block_card"}
        self.pending_op: dict[str, Any] | None = None     # np. {"intent": "block_card", "card_key": "debit", "summary": "..."}
        self.last_executed: dict[str, Any] | None = None  # np. {"intent": "block_card", "card_key": "debit", "summary": "..."}
        self.last_reply: str | None = None

    def initial_greeting(self) -> str:
        """Pierwsza wypowiedź asystenta przed rozpoczęciem nasłuchiwania."""
        msg = responses.greeting()
        if not self.history:
            self.history.append({"role": "assistant", "content": msg})
        self.last_reply = msg
        return msg

    def respond(self, text: str, state: dict) -> DialogResult:
        cleaned = (text or "").strip()
        if not cleaned:
            reply = "Przepraszam, nie usłyszałam wypowiedzi. Czy możesz powtórzyć?"
            self.last_reply = reply
            return DialogResult(reply, "asr_empty")

        self.history.append({"role": "user", "content": cleaned})
        self._remember_user_facts(cleaned)
        result = self._respond(cleaned, state)
        self.history.append({"role": "assistant", "content": result.reply})
        # 12 ostatnich wypowiedzi klienta wraz z odpowiedziami asystenta.
        if len(self.history) > 24:
            self.history = self.history[-24:]
        self.last_reply = result.reply
        return result

    def _respond(self, text: str, state: dict) -> DialogResult:
        cards = _cards(state)

        # 1. Reguły dla operacji oczekującej na potwierdzenie (bez wołania LLM)
        if self.pending_op:
            if _YES_RE.search(text):
                op, self.pending_op = self.pending_op, None
                reply = self._execute(op, state)
                return DialogResult(reply, "confirm")
            if _NO_RE.search(text):
                self.pending_op = None
                self.bank.cancel()
                return DialogResult("Dobrze, anulowałam tę operację. W czym jeszcze mogę pomóc?", "deny")

        # 2. Dopytanie o brakujący parametr z poprzedniej tury (np. którą kartę lub jaka kwota limitu)
        if self.awaiting_slot:
            pending_intent = self.awaiting_slot["intent"]
            if pending_intent in ("block_card", "unblock_card"):
                card = _match_card(text, cards)
                if card:
                    self.awaiting_slot = None
                    return DialogResult(self._propose_card(pending_intent, card), pending_intent)
            elif pending_intent == "change_atm_limit":
                nums = re.findall(r"\d+", text)
                if nums:
                    self.awaiting_slot = None
                    return DialogResult(self._propose_limit(int(nums[0])), pending_intent)
            # Jeśli user odpowiedział czymś innym (zmienił temat), porzucamy awaiting_slot i idziemy do NLU
            self.awaiting_slot = None

        contextual = self._context_answer(text, state)
        if contextual:
            reply, intent = contextual
            return DialogResult(reply, intent)

        social = _smalltalk_reply(text)
        if social:
            reply, intent = social
            # Powitanie/podziękowanie nie zmienia nierozstrzygniętej operacji.
            return DialogResult(reply, intent)

        # 3. "Anuluj / cofnij" gdy brak operacji oczekującej, ale wcześniej coś wykonano
        if _UNDO_RE.search(text) and not self.pending_op and self.last_executed:
            undo_op = self._build_undo(self.last_executed, state)
            if undo_op:
                self.pending_op = undo_op
                self.bank.propose(undo_op)
                return DialogResult(
                    f"Operacja, czyli {self.last_executed['summary']}, została już wykonana. Czy mam ją teraz cofnąć?",
                    "offer_undo",
                )

        # 4. NLU przez LLM z przekazaniem do 12 ostatnich tur oraz podsumowania stanu
        t0 = time.perf_counter()
        try:
            messages = build_messages(
                text,
                history=self.history[:-1],  # bez bieżącej wypowiedzi, która jest już w `utterance`
                pending_summary=self.pending_op["summary"] if self.pending_op else None,
                last_operation_summary=self.last_executed["summary"] if self.last_executed else None,
            )
            nlu, res = llm.chat_json(messages, validate=parse_nlu, max_tokens=140)
        except (ApiError, ConfigError) as exc:
            return DialogResult(_ERROR_REPLY, "error", int((time.perf_counter() - t0) * 1000), note=str(exc)[:300])
        llm_ms = int((time.perf_counter() - t0) * 1000)

        try:
            reply = self._handle_nlu(nlu, text, state, cards)
        except (KeyError, TypeError, ValueError):
            reply = "Nie mogę teraz odczytać danych konta."
        return DialogResult(reply, nlu.intent, llm_ms, res.model)

    def _remember_user_facts(self, text: str) -> None:
        """Zapamiętuje jawnie podane imię na czas bieżącej sesji dialogowej."""
        match = re.search(
            r"(?i:mam\s+na\s+imi[eę]|nazywam\s+si[eę]|jestem)\s+([A-ZĄĆĘŁŃÓŚŹŻ][a-ząćęłńóśźż-]{1,30})",
            text,
        )
        if match:
            self.user_facts["name"] = match.group(1)

    def _context_answer(self, text: str, state: dict) -> tuple[str, str] | None:
        phrase = _fold_polish(text)

        if re.search(r"\b(jak mam na imie|jak sie nazywam|pamietasz moje imie)\b", phrase):
            name = self.user_facts.get("name")
            if name:
                return f"Powiedziałaś, że masz na imię {name}.", "recall_name"
            return "Nie podałaś mi jeszcze swojego imienia.", "recall_name"

        if re.search(r"\b(jaka byla moja poprzednia wypowiedz|co powiedzialam przed chwila|co powiedzialem przed chwila|jaka byla moja ostatnia wypowiedz)\b", phrase):
            previous = next(
                (item["content"] for item in reversed(self.history[:-1]) if item.get("role") == "user"),
                None,
            )
            if previous:
                return f"Twoja poprzednia wypowiedź brzmiała: {previous}", "recall_previous"
            return "To była Twoja pierwsza wypowiedź w tej rozmowie.", "recall_previous"

        if "walut" in phrase and any(word in phrase for word in ("jaka", "jakiej", "konto", "pieniadze", "srodki")):
            currency = state.get("currency", "PLN")
            currency_names = {"PLN": "złotych polskich", "EUR": "euro", "USD": "dolarach amerykańskich"}
            return f"Konto jest prowadzone w {currency_names.get(currency, currency)}.", "get_currency"

        if re.search(r"\b(jakim uzytkownikiem jestem|jakim userem jestem|kim jestem w tej aplikacji)\b", phrase):
            name = self.user_facts.get("name")
            if name:
                return f"W tej rozmowie podałaś, że masz na imię {name}. Korzystasz z demonstracyjnego asystenta bankowego.", "identity"
            return "Korzystasz z demonstracyjnego asystenta bankowego. Nie podałaś mi jeszcze swojego imienia.", "identity"
        return None

    def _handle_nlu(self, nlu: Nlu, text: str, state: dict, cards: list[dict]) -> str:
        intent = nlu.intent

        # Jeśli user podał nową intencję, porzucamy starą operację oczekującą
        if intent not in ("confirm", "deny", "repeat", "unknown"):
            self.pending_op = None
            self.bank.cancel()

        if intent == "out_of_scope":
            return responses.out_of_scope()

        if intent == "greeting":
            return "Dzień dobry! W czym mogę pomóc?"
        if intent == "gratitude":
            return "Proszę bardzo. Czy mogę jeszcze w czymś pomóc?"
        if intent == "goodbye":
            return "Do widzenia! Miłego dnia."
        if intent == "help":
            return "Mogę pomóc w sprawdzeniu salda, transakcji, limitu i statusu karty oraz w opłaceniu rachunku."
        if intent == "acknowledgement":
            return "Jasne. W czym mogę pomóc?"
        if intent == "recall_name":
            name = self.user_facts.get("name")
            return f"Powiedziałaś, że masz na imię {name}." if name else "Nie podałaś mi jeszcze swojego imienia."
        if intent == "recall_previous":
            previous = next((item["content"] for item in reversed(self.history[:-1]) if item.get("role") == "user"), None)
            return f"Twoja poprzednia wypowiedź brzmiała: {previous}" if previous else "To była Twoja pierwsza wypowiedź w tej rozmowie."
        if intent == "get_currency":
            currency = state.get("currency", "PLN")
            return f"Konto jest prowadzone w {currency}."
        if intent == "identity":
            return "Korzystasz z demonstracyjnego asystenta bankowego."

        if intent == "get_balance":
            return f"Aktualne saldo konta to {grosze_to_words(_grosze(state['balance']))}."

        if intent == "get_transactions":
            items = state.get("transactions") or []
            if not items:
                return "Na koncie nie ma jeszcze żadnych operacji."
            n = min(max(int(nlu.slots.get("n", 3)), 1), 5)
            lines = []
            for t in items[:n]:
                amount = _grosze(t["amount"])
                kind = "wydatek" if amount < 0 else "wpływ"
                lines.append(f"{t['title']}, {kind} {grosze_to_words(abs(amount))}.")
            return "Ostatnie operacje na koncie. " + " ".join(lines)

        if intent == "get_atm_limit":
            limit_val = state.get("atm_limit", 2000)
            return f"Twój obecny dzienny limit wypłat z bankomatu wynosi {grosze_to_words(_grosze(limit_val))}."

        if intent in ("block_card", "unblock_card"):
            card = _match_card(f"{nlu.slots.get('card', '')} {text}", cards)
            if card is None and len(cards) == 1:
                card = cards[0]
            if card is None and not cards:
                return "Na tym koncie nie widzę żadnych kart."
            if card is None:
                self.awaiting_slot = {"intent": intent}
                names = " czy ".join(_card_forms(c)[2] for c in cards)
                return f"Której karty to dotyczy: {names}?"
            return self._propose_card(intent, card)

        if intent == "change_atm_limit":
            amount = nlu.slots.get("new_limit_pln")
            if not amount or amount <= 0:
                self.awaiting_slot = {"intent": "change_atm_limit"}
                return "Na jaką kwotę w złotych mam ustawić nowy dzienny limit w bankomacie?"
            return self._propose_limit(int(amount))

        if intent == "pay_bill":
            bill_obj = self.bank.bill_match(nlu.slots.get("bill"))
            if bill_obj is None:
                return "Nie mogę jednoznacznie ustalić, który rachunek opłacić. Podaj nazwę rachunku."
            bill = bill_obj.recipient
            amount = bill_obj.amount / 100
            self.pending_op = {
                "intent": "pay_bill",
                "bill": bill,
                "bill_id": bill_obj.bill_id,
                "amount": amount,
                "summary": f"opłacenie rachunku {bill} na kwotę {grosze_to_words(_grosze(amount))}",
            }
            self.bank.propose(self.pending_op)
            return f"Czy potwierdzasz {self.pending_op['summary']}?"

        if intent == "confirm":
            return "Nie mam obecnie żadnej operacji oczekującej na potwierdzenie."

        if intent == "deny":
            return "Dobrze, niczego nie zmieniam."

        if intent == "cancel_last":
            if self.last_executed:
                undo_op = self._build_undo(self.last_executed, state)
                if undo_op:
                    self.pending_op = undo_op
                    self.bank.propose(undo_op)
                    return f"Operacja, czyli {self.last_executed['summary']}, została już wykonana. Czy mam ją teraz cofnąć?"
            return "Nie wykonałam jeszcze żadnej operacji, którą można by anulować."

        if intent == "repeat":
            return self.last_reply or "Nie mam jeszcze nic do powtórzenia."

        if intent == "faq":
            answer = FAQ[nlu.topic]
            if nlu.topic == "card_issues" and cards:
                statuses = " ".join(
                    f"{_card_forms(c)[0].split(' kończąca')[0].capitalize()} jest {'zablokowana' if c['status'] == 'BLOCKED' else 'aktywna'}."
                    for c in cards
                )
                answer += " " + statuses
            return answer

        return _UNKNOWN_REPLY

    # ---- Propozycje i wykonywanie operacji na stanie banku ----

    def _propose_card(self, intent: str, card: dict) -> str:
        _, gen, _ = _card_forms(card)
        blocked = card["status"] == "BLOCKED"
        if intent == "block_card":
            if blocked:
                return "Ta karta jest już zablokowana, więc nie ma czego blokować."
            self.pending_op = {
                "intent": "block_card",
                "card_key": card["key"],
                "card_id": self.bank.card_id(card["key"]),
                "summary": f"blokada {gen}",
            }
            self.bank.propose(self.pending_op)
            return f"Czy na pewno chcesz zablokować {gen}?"
        if not blocked:
            return "Ta karta jest aktywna, więc nie ma czego odblokowywać."
        self.pending_op = {
            "intent": "unblock_card",
            "card_key": card["key"],
            "card_id": self.bank.card_id(card["key"]),
            "summary": f"odblokowanie {gen}",
        }
        self.bank.propose(self.pending_op)
        return f"Czy na pewno chcesz odblokować {gen}?"

    def _propose_limit(self, new_limit_pln: int) -> str:
        words = grosze_to_words(new_limit_pln * 100)
        self.pending_op = {
            "intent": "change_atm_limit",
            "new_limit_pln": new_limit_pln,
            "summary": f"zmiana limitu w bankomacie na {words}",
        }
        self.bank.propose(self.pending_op)
        return f"Czy potwierdzasz zmianę dziennego limitu wypłat z bankomatu na {words}?"

    def _execute(self, op: dict, state: dict) -> str:
        previous_limit = state.get("atm_limit") if op.get("intent") == "change_atm_limit" else None
        try:
            result = self.bank.confirm()
        except (ValueError, KeyError) as exc:
            return f"Operacja nie powiodła się: {exc}"
        if result.get("status") == "executed":
            self.last_executed = {**op, **({"prev_limit_pln": previous_limit} if previous_limit is not None else {})}
        return result["message"]

    def _build_undo(self, last_op: dict, state: dict) -> dict | None:
        intent = last_op["intent"]
        if intent == "block_card":
            key = last_op["card_key"]
            return {"intent": "unblock_card", "card_key": key, "card_id": self.bank.card_id(key), "summary": "odblokowanie karty"}
        if intent == "unblock_card":
            key = last_op["card_key"]
            return {"intent": "block_card", "card_key": key, "card_id": self.bank.card_id(key), "summary": "ponowna blokada karty"}
        if intent == "change_atm_limit" and "prev_limit_pln" in last_op:
            prev = last_op["prev_limit_pln"]
            return {"intent": "change_atm_limit", "new_limit_pln": prev, "summary": f"przywrócenie limitu {prev} złotych"}
        return None
