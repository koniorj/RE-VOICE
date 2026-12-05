"""Rozmówca do demo na prawdziwym modelu banku (bank/model.py, bank/service.py).

LLM tylko rozumie wypowiedź (dialog/nlu.py). Odpowiedzi składamy z szablonów i danych
z BankService, więc asystent mówi wyłącznie to, co wynika z banku. Operacje zmieniające
stan (blokada/odblokowanie karty, opłacenie rachunku) są dwufazowe: najpierw pytanie,
a bank dotykamy dopiero po "tak" (dialog/operations.py).
"""
from __future__ import annotations

import re
import time
import unicodedata
from collections import deque
from dataclasses import dataclass

from ..audio.normalize import digits_to_words, grosze_to_words
from ..bank.model import TransactionType
from ..clients import llm
from ..clients._http import ApiError
from ..config import ConfigError
from .nlu import Nlu, build_messages, parse_nlu
from .operations import EXECUTED, Operation, OperationManager

HISTORY_TURNS = 12  # tyle ostatnich par pytanie-odpowiedź widzi LLM

# Treści informacyjne fikcyjnego banku (demo). Krótkie zdania, bez cyfr, gotowe do czytania na głos.
FAQ = {
    "abroad": "Kartą można płacić za granicą. Przed wyjazdem warto włączyć płatności zagraniczne w aplikacji bankowej i sprawdzić dzienny limit.",
    "address": "Adres zamieszkania można zmienić w aplikacji bankowej, w ustawieniach profilu, albo w placówce z dokumentem tożsamości.",
    "app_error": "Przy problemach z logowaniem do aplikacji warto ją zaktualizować i zalogować się ponownie. Jeśli to nie pomoże, trzeba zresetować dostęp na infolinii.",
    "business_loan": "Pożyczki dla firm obsługują doradcy biznesowi. Szczegóły i warunki ustala się indywidualnie.",
    "card_issues": "Gdy karta nie działa, warto sprawdzić, czy nie jest zablokowana i czy nie przekroczono limitu.",
    "cash_deposit": "Gotówkę można wpłacić na własne konto we wpłatomacie, używając karty i kodu PIN.",
    "direct_debit": "Polecenie zapłaty pozwala automatycznie opłacać stałe rachunki z konta. Ustawia się je w aplikacji albo u dostawcy usługi.",
    "high_value_payment": "Płatności na wysokie kwoty mogą wymagać dodatkowego potwierdzenia, a ich wysokość ogranicza dzienny limit.",
    "joint_account": "Konto wspólne mogą założyć dwie osoby. Obie mają dostęp do środków, a zakres uprawnień ustala się przy otwarciu konta.",
}

# przymiotniki (mianownik, dopełniacz, biernik) dla rodzaju karty, rozpoznawanego po card_id
_KIND_ADJ = {
    "debit": ("debetowa", "debetowej", "debetową"),
    "credit": ("kredytowa", "kredytowej", "kredytową"),
}

_UNKNOWN_REPLY = "Nie jestem pewna, czy dobrze zrozumiałam. Mogę podać saldo, ostatnie operacje, status karty albo opłacić rachunek."
_ERROR_REPLY = "Przepraszam, mam chwilowy problem z połączeniem. Spróbuj za moment."
_YES = {"tak", "potwierdzam", "potwierdź", "dobrze", "ok", "okej", "jasne", "zgoda", "wykonaj", "oczywiście", "pewnie"}
_NO = {"nie", "anuluj", "stop", "zostaw", "rezygnuję", "odpuść"}


@dataclass
class DialogResult:
    reply: str
    intent: str
    llm_ms: int = 0
    model: str | None = None
    note: str | None = None


def _card_kind(card) -> str:
    return card.card_id.split("-")[0]


def _card_phrases(card) -> dict:
    """Odmiany opisu karty; końcówka numeru słowami (czytelne dla syntezatora)."""
    adj = _KIND_ADJ.get(_card_kind(card), ("", "", ""))
    tail = digits_to_words(card.get_last_four_digits())
    mid = lambda w: f" {w}" if w else ""  # noqa: E731
    return {
        "nom": f"karta{mid(adj[0])} kończąca się na {tail}",
        "gen": f"karty{mid(adj[1])} kończącej się na {tail}",
        "acc": f"kartę{mid(adj[2])} kończącą się na {tail}",
        "short": adj[1] or f"o numerze {tail}",
        "summary": f"karta {_card_kind(card)} ••{card.get_last_four_digits()}",
    }


def _match_card(text: str, cards: list):
    t = (text or "").lower()
    numbers = re.findall(r"\d{4}", t)
    hits = []
    for card in cards:
        kind = _card_kind(card)
        if card.get_last_four_digits() in numbers or (kind == "debit" and "debet" in t) or (kind == "credit" and "kredyt" in t):
            hits.append(card)
    return hits[0] if len(hits) == 1 else None


def _match_bill(text: str, bills: list):
    t = (text or "").lower()
    hits = [b for b in bills if any(len(w) >= 4 and w in t for w in b.recipient.lower().split())]
    return hits[0] if len(hits) == 1 else None


def _describe(tx) -> str:
    d = tx.description or ""
    if d.startswith("Bill payment: "):
        return "opłata rachunku " + d[len("Bill payment: "):]
    if d == "Cash deposit":
        return "wpłata gotówki"
    if d == "Cash withdrawal":
        return "wypłata gotówki"
    if d.startswith("Transfer to"):
        return "przelew"
    return d


class DemoDialog:
    def __init__(self, bank, customer_id: str, read_only: bool = False) -> None:
        self.bank = bank
        self.customer_id = customer_id
        self.ops = OperationManager(bank, customer_id, read_only)
        self.awaiting: str | None = None  # intencja, dla której dopytaliśmy o kartę lub rachunek
        self.last_reply: str | None = None
        self.user_name: str | None = None  # imię podane przez rozmówcę; nie utożsamiamy go z właścicielem konta
        self.history: deque[tuple[str, str]] = deque(maxlen=HISTORY_TURNS)

    @property
    def customer(self):
        return self.bank.customers[self.customer_id]

    def respond(self, text: str) -> DialogResult:
        text = (text or "").strip()
        self._remember_user_name(text)
        result = self._respond(text)
        self.last_reply = result.reply
        if text and result.intent != "error":
            self.history.append((text, result.reply))
        return result

    def _remember_user_name(self, text: str) -> None:
        # Zapamiętuj wyłącznie jawne przedstawienie się. Sam właściciel konta
        # pozostaje osobną informacją pobieraną z danych bankowych.
        name_pattern = r"([^\W\d_]+(?:-[^\W\d_]+)?)"
        patterns = (
            r"\b(?:mam\s+na\s+imi[eę]|nazywam\s+si[eę]|jestem)\s+" + name_pattern + r"\b",
            r"\b" + name_pattern + r"\s+jestem\b",
        )
        match = next(
            (m for pattern in patterns if (m := re.search(pattern, text, re.IGNORECASE))),
            None,
        )
        if match:
            candidate = match.group(1).strip()
            if self._looks_like_question(candidate):
                return
            if candidate.lower() not in {
                "zadowolona", "zadowolony", "gotowa", "gotowy", "pewna", "pewny",
                "kobietą", "mężczyzną", "klientem", "klientką", "tutaj", "zmarznięta",
            }:
                self.user_name = candidate.capitalize()

    @staticmethod
    def _fold_text(text: str) -> str:
        normalized = unicodedata.normalize("NFD", (text or "").lower())
        return "".join(c for c in normalized if unicodedata.category(c) != "Mn")

    @classmethod
    def _looks_like_question(cls, text: str) -> bool:
        folded = cls._fold_text(text).strip()
        return "?" in text or bool(
            re.match(
                r"^(?:a\s+)?(?:ile|jak|co|kto|komu|czemu|dlaczego|czy|gdzie|kiedy|jaki|jaka|jakie|ktory|ktora|ktore|o\s+co)\b",
                folded,
            )
        )

    def _recall_from_history(self, text: str) -> str | None:
        """Odtwórz wcześniejszą wypowiedź klienta zamiast prosić LLM o zgadywanie."""
        folded = self._fold_text(text)
        asks_what_user_asked = bool(
            re.search(r"\b(o\s+co|jakie\s+pytanie|co\s+zapytalam|co\s+zapytalem|czego\s+zapytalam|czego\s+zapytalem)\b", folded)
        )
        asks_what_user_said = bool(
            re.search(r"\b(co\s+powiedzialam|co\s+powiedzialem|jaka\s+byla\s+moja\s+poprzednia\s+wypowiedz)\b", folded)
        )
        if not (asks_what_user_asked or asks_what_user_said):
            return None

        number_words = {
            "jeden": 1, "jedna": 1, "jedno": 1, "dwa": 2, "dwie": 2,
            "trzy": 3, "cztery": 4, "piec": 5, "szesc": 6, "siedem": 7,
            "osiem": 8, "dziewiec": 9, "dziesiec": 10,
        }
        count_match = re.search(
            r"\b(\d+|jeden|jedna|jedno|dwa|dwie|trzy|cztery|piec|szesc|siedem|osiem|dziewiec|dziesiec)\s+(?:pytan\w*|wypowiedzi\w*)\s+temu\b",
            folded,
        )
        count = 1
        if count_match:
            raw_count = count_match.group(1)
            count = int(raw_count) if raw_count.isdigit() else number_words[raw_count]

        prior_user_messages = [user_text for user_text, _ in reversed(self.history)]
        if asks_what_user_asked:
            prior_user_messages = [message for message in prior_user_messages if self._looks_like_question(message)]
        if count > len(prior_user_messages):
            return "Nie widzę tej wypowiedzi w dostępnej historii rozmowy."

        recalled = prior_user_messages[count - 1]
        if asks_what_user_asked:
            return f"{count}. wcześniejsze pytanie brzmiało: {recalled}"
        return f"Twoja poprzednia wypowiedź brzmiała: {recalled}"

    def _respond(self, text: str) -> DialogResult:
        self.ops.tick()

        folded = re.sub(r"[^a-ząćęłńóśźż ]", " ", text.lower())
        folded = " ".join(folded.split())
        if re.search(r"\b(jak mam na imi[eę]|jak si[eę] nazywam|jak mam na imie)\b", folded):
            if self.user_name:
                reply = f"Podałaś mi, że masz na imię {self.user_name}."
            else:
                reply = "Nie podałaś mi jeszcze swojego imienia. Właścicielem konta demonstracyjnego jest Jan Kowalski."
            return DialogResult(reply, "recall_name")

        recalled = self._recall_from_history(text)
        if recalled:
            return DialogResult(recalled, "recall_history")

        # 1. Odpowiedź na dopytanie o kartę lub rachunek z poprzedniej tury
        if self.awaiting:
            pending, self.awaiting = self.awaiting, None
            if pending in ("block_card", "unblock_card"):
                card = _match_card(text, self.customer.get_cards())
                if card:
                    return DialogResult(self._propose_card(pending, card), pending)
            elif pending == "pay_bill":
                bill = _match_bill(text, self._unpaid_bills())
                if bill:
                    return DialogResult(self._propose_bill(bill), pending)
            # Zachowaj kontekst pytania uzupełniającego dla NLU, jeśli prosta reguła
            # nie rozpoznała odpowiedzi (np. liczby wypowiedzianej słownie).
            self.awaiting = pending
        awaiting_summary = {
            "block_card": "podanie karty do zablokowania",
            "unblock_card": "podanie karty do odblokowania",
            "pay_bill": "wskazanie rachunku do opłacenia",
        }.get(self.awaiting)

        # 2. Krótkie "tak"/"nie" przy oczekującej operacji: bez LLM-a (szybciej i pewniej)
        if self.ops.pending:
            words = re.sub(r"[^\w\s]", " ", text.lower()).split()
            if 0 < len(words) <= 3 and words[0] in _YES:
                return DialogResult(self._confirm(), "confirm")
            if 0 < len(words) <= 4 and words[0] in _NO:
                return DialogResult(self._deny(), "deny")

        # 3. Rozumienie wypowiedzi przez LLM (główny model, w razie błędu zapasowy).
        # Powitania i krótkie reakcje również przechodzą przez NLU, żeby model
        # widział pełną historię i rozpoznawał je w kontekście rozmowy.
        t0 = time.perf_counter()
        pending = self.ops.pending
        history_messages = [
            {"role": role, "content": content}
            for user_text, assistant_text in self.history
            for role, content in (("user", user_text), ("assistant", assistant_text))
        ]
        try:
            nlu, res = llm.chat_json(
                build_messages(
                    text,
                    pending_summary=pending.summary if pending else None,
                    last_operation_summary=self.ops.last_summary(),
                    history=history_messages,
                    awaiting_summary=awaiting_summary,
                    state=self._nlu_state(),
                ),
                validate=parse_nlu,
                # Rozszerzony prompt zawiera stan konta i wymaga pełnego obiektu JSON.
                # Większy limit ogranicza ryzyko ucięcia odpowiedzi NLU.
                max_tokens=300,
            )
        except (ApiError, ConfigError) as exc:
            return DialogResult(_ERROR_REPLY, "error", int((time.perf_counter() - t0) * 1000), note=str(exc)[:300])
        llm_ms = int((time.perf_counter() - t0) * 1000)

        try:
            reply = self._handle(nlu, text)
        except (KeyError, TypeError, ValueError, IndexError):
            reply = "Nie mogę teraz odczytać stanu konta."
        return DialogResult(reply, nlu.intent, llm_ms, res.model)

    def _nlu_state(self) -> dict:
        """Minimalny stan demonstracyjnego klienta przekazywany do klasyfikacji i odpowiedzi."""
        accounts = self.customer.get_accounts()
        account = next((item for item in accounts if item.is_active()), accounts[0] if accounts else None)
        return {
            "user": f"{self.customer.first_name} {self.customer.last_name}",
            "conversation_user_name": self.user_name,
            "balance": account.get_balance() / 100 if account else None,
            "currency": account.currency if account else None,
            "atm_limit": None,
            "cards": [
                {"last4": card.get_last_four_digits(), "status": card.status.value}
                for card in self.customer.get_cards()
            ],
            "bills": [bill.get_details() for bill in self.customer.get_bills()],
            "transactions": [tx.get_details() for tx in self.customer.get_transactions()[-5:]],
        }

    # ---- intencje --------------------------------------------------------------------

    def _handle(self, nlu: Nlu, text: str) -> str:
        intent = nlu.intent
        cards = self.customer.get_cards()

        if intent == "get_balance":
            accounts = [a for a in self.customer.get_accounts() if a.is_active()]
            if not accounts:
                return "Nie widzę aktywnego konta."
            return f"Aktualne saldo konta to {grosze_to_words(accounts[0].get_balance())}."

        if intent == "get_transactions":
            items = self.customer.get_transactions()
            if not items:
                return "Na koncie nie ma jeszcze żadnych operacji."
            n = min(max(int(nlu.slots.get("n", 3)), 1), 5)
            lines = []
            for t in reversed(items[-n:]):
                kind = "wpływ" if t.transaction_type is TransactionType.DEPOSIT else "wydatek"
                lines.append(f"{_describe(t)}, {kind} {grosze_to_words(t.amount)}.")
            return "Ostatnie operacje na koncie. " + " ".join(lines)

        if intent in ("get_atm_limit", "change_atm_limit"):
            return "System bankowy w tym demo nie obsługuje limitu wypłat z bankomatu, więc nie mogę go podać ani zmienić."

        if intent in ("block_card", "unblock_card"):
            card = _match_card(f"{nlu.slots.get('card', '')} {text}", cards)
            if card is None and len(cards) == 1:
                card = cards[0]
            if not cards:
                return "Nie widzę żadnych kart."
            if card is None:
                self.awaiting = intent
                return "Której karty to dotyczy: " + " czy ".join(_card_phrases(c)["short"] for c in cards) + "?"
            return self._propose_card(intent, card)

        if intent == "pay_bill":
            bills = self._unpaid_bills()
            if not bills:
                return "Nie masz nieopłaconych rachunków."
            bill = _match_bill(f"{nlu.slots.get('bill', '')} {text}", bills) or (bills[0] if len(bills) == 1 else None)
            if bill is None:
                self.awaiting = "pay_bill"
                options = " czy ".join(f"{b.recipient} na {grosze_to_words(b.amount)}" for b in bills)
                return f"Który rachunek opłacić: {options}?"
            return self._propose_bill(bill)

        if intent == "confirm":
            return self._confirm()
        if intent == "deny":
            return self._deny()
        if intent == "cancel_last":
            return self._cancel_last()

        if intent == "repeat":
            return self.last_reply or "Nie mam jeszcze nic do powtórzenia."

        if intent == "faq":
            answer = FAQ[nlu.topic]
            if nlu.topic == "card_issues" and cards:
                statuses = " ".join(
                    f"{_card_phrases(c)['nom'].split(' kończąca')[0].capitalize()} jest {'zablokowana' if c.is_blocked() else 'aktywna'}."
                    for c in cards
                )
                answer += " " + statuses
            return answer

        if intent == "answer_from_context":
            reply = (nlu.reply or "").strip()
            if not reply:
                return _UNKNOWN_REPLY
            # Odpowiedź kontekstowa może informować, ale nie może ogłaszać skutku operacji.
            if re.search(r"\b(została zablokowana|został zablokowany|opłaciłam|opłaciłem|wykonałam przelew|zmieniłam limit)\b", reply, re.I):
                return _UNKNOWN_REPLY
            return reply

        if intent == "greeting":
            return "Dzień dobry! W czym mogę pomóc?"
        if intent == "goodbye":
            return "Do widzenia!"
        if intent == "handover":
            return "Nie mogę teraz połączyć z konsultantem. Mogę pomóc w sprawach dotyczących salda, kart i rachunków."
        if intent == "out_of_scope":
            return "Mogę pomagać w sprawach bankowych. W czym mogę pomóc w związku z kontem, kartą lub rachunkiem?"

        return _UNKNOWN_REPLY

    # ---- operacje dwufazowe ------------------------------------------------------------

    def _unpaid_bills(self) -> list:
        return [b for b in self.customer.get_bills() if not b.is_paid()]

    def _propose_card(self, intent: str, card) -> str:
        p = _card_phrases(card)
        if intent == "block_card":
            if card.is_blocked():
                return "Ta karta jest już zablokowana."
            if not card.is_active():
                return "Ta karta wygasła, więc nie mogę jej zablokować."
            self.ops.propose(
                intent, card.card_id, f"zablokowanie {p['summary']}",
                f"Czy na pewno zablokować {p['acc']}? Powiedz tak lub nie.",
                f"Gotowe. {p['nom'].capitalize()} została zablokowana.",
            )
        else:
            if card.is_active():
                return "Ta karta jest aktywna, więc nie ma czego odblokowywać."
            if not card.is_blocked():
                return "Ta karta wygasła, więc nie mogę jej odblokować."
            self.ops.propose(
                intent, card.card_id, f"odblokowanie {p['summary']}",
                f"Czy na pewno odblokować {p['acc']}? Powiedz tak lub nie.",
                f"Gotowe. {p['nom'].capitalize()} została odblokowana.",
            )
        return self.ops.pending.ask

    def _propose_bill(self, bill) -> str:
        account = self.ops.account
        if account is None:
            return "Nie widzę aktywnego konta, z którego można zapłacić."
        if not account.has_sufficient_funds(bill.amount):
            return "Na koncie brakuje środków na opłacenie tego rachunku."
        amount = grosze_to_words(bill.amount)
        self.ops.propose(
            "pay_bill", bill.bill_id, f"opłacenie rachunku {bill.recipient}",
            f"Czy opłacić rachunek {bill.recipient} na kwotę {amount}? Powiedz tak lub nie.",
            f"Gotowe. Rachunek {bill.recipient} został opłacony, kwota {amount}.",
        )
        return self.ops.pending.ask

    def _confirm(self) -> str:
        op = self.ops.confirm()
        if op is None:
            return "Nie mam żadnej operacji do potwierdzenia."
        return op.done if op.status == EXECUTED else f"Nie udało się. {op.error}"

    def _deny(self) -> str:
        return "Dobrze, anuluję. Niczego nie zmieniłam." if self.ops.cancel() else "Dobrze, niczego nie zmieniam."

    def _cancel_last(self) -> str:
        if self.ops.cancel():
            return "Anulowałam. Niczego nie zmieniłam."
        last: Operation | None = self.ops.last
        if last is None or last.status != EXECUTED:
            return "Nie mam nic do anulowania."
        if last.kind in ("block_card", "unblock_card"):
            card = self.bank.cards[last.target_id]
            return self._propose_card("unblock_card" if last.kind == "block_card" else "block_card", card)
        return "Opłaconego rachunku nie mogę cofnąć w tym systemie."
