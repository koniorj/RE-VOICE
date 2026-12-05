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
from ..bank.model import LIMIT_RANGES, LimitType, TransactionType
from ..clients import llm
from ..clients._http import ApiError
from ..config import ConfigError
from .i18n import msg
from .lang import detect_lang
from .nlu import FAQ_TOPICS, Nlu, build_messages, parse_nlu
from .operations import EXECUTED, MAX_PIN_ATTEMPTS, Operation, OperationManager

HISTORY_TURNS = 12  # tyle ostatnich par pytanie-odpowiedź widzi LLM

# Przymiotniki rodzaju karty (mianownik, dopełniacz, biernik) po polsku i angielsku.
_KIND_ADJ = {
    "pl": {"debit": ("debetowa", "debetowej", "debetową"), "credit": ("kredytowa", "kredytowej", "kredytową")},
    "en": {"debit": ("debit",) * 3, "credit": ("credit",) * 3},
}
_LIMIT_LABEL = {
    "pl": {"ATM": "wypłat z bankomatu", "CARD": "płatności kartą", "ONLINE": "płatności internetowych"},
    "en": {"ATM": "ATM withdrawal", "CARD": "card payment", "ONLINE": "online payment"},
}
_MONTHS = {
    "pl": ["stycznia", "lutego", "marca", "kwietnia", "maja", "czerwca", "lipca", "sierpnia", "września", "października", "listopada", "grudnia"],
    "en": ["January", "February", "March", "April", "May", "June", "July", "August", "September", "October", "November", "December"],
}
_YES = {"tak", "potwierdzam", "potwierdź", "dobrze", "ok", "okej", "jasne", "zgoda", "wykonaj", "oczywiście", "pewnie",
        "yes", "yeah", "yep", "sure", "confirm", "okay", "correct", "please", "go"}
_NO = {"nie", "anuluj", "stop", "zostaw", "rezygnuję", "odpuść", "no", "nope", "cancel", "don't", "dont"}
_AWAITING_SUMMARY = {
    "block_card": "podanie karty do zablokowania",
    "unblock_card": "podanie karty do odblokowania",
    "pay_bill": "wskazanie rachunku do opłacenia",
    "pay_bill_card": "wskazanie karty do opłacenia rachunku",
    "get_limit": "wskazanie karty, której limity podać",
    "set_limit": "uzupełnienie zmiany limitu (karta, rodzaj limitu lub nowa kwota w złotych)",
}
_UNSAFE_REPLY = re.compile(
    r"\b(została zablokowana|został zablokowany|opłaciłam|opłaciłem|wykonałam przelew|zmieniłam limit"
    r"|has been blocked|i have blocked|i blocked|i paid|has been paid|i changed the limit|limit has been changed)\b",
    re.I,
)


def _pln(grosze: int) -> str:
    zl, gr = divmod(grosze, 100)
    return f"{zl:,}".replace(",", " ") + f",{gr:02d} zł"


_YES_NO_PROMPT = re.compile(r"\s*(?:Powiedz tak lub nie\.|Say yes or no\.)\s*$")


@dataclass
class DialogResult:
    reply: str
    intent: str
    llm_ms: int = 0
    model: str | None = None
    note: str | None = None
    lang: str = "pl"  # język odpowiedzi (do wyboru głosu TTS)
    topic: str | None = None


def _card_kind(card) -> str:
    return "debit" if card.card_type.value == "DEBET" else "credit"


def _card_phrases(card, lang: str = "pl") -> dict:
    """Odmiany opisu karty; końcówka numeru słowami (czytelne dla syntezatora)."""
    tail = digits_to_words(card.get_last_four_digits(), lang)
    adj = _KIND_ADJ[lang].get(_card_kind(card), ("", "", ""))
    summary = f"karta {_card_kind(card)} ••{card.get_last_four_digits()}"
    if lang == "en":
        name = f"{adj[0]} card ending in {tail}".strip()
        return {"nom": name, "cap": name, "gen": name, "acc": name,
                "short": f"{adj[0]} card" if adj[0] else f"card ending in {tail}", "summary": summary}
    mid = lambda w: f" {w}" if w else ""  # noqa: E731
    nom = f"karta{mid(adj[0])} kończąca się na {tail}"
    return {
        "nom": nom,
        "cap": nom.capitalize(),
        "gen": f"karty{mid(adj[1])} kończącej się na {tail}",
        "acc": f"kartę{mid(adj[2])} kończącą się na {tail}",
        "short": adj[1] or f"o numerze {tail}",
        "summary": summary,
    }


def _match_card(text: str, cards: list):
    t = (text or "").lower()
    numbers = re.findall(r"\d{4}", t)
    hits = []
    for card in cards:
        kind = _card_kind(card)
        if card.get_last_four_digits() in numbers or (kind == "debit" and "debet" in t) or (kind == "credit" and "kredyt" in t) \
                or (kind == "debit" and "debit" in t) or (kind == "credit" and "credit" in t):
            hits.append(card)
    return hits[0] if len(hits) == 1 else None


def _card_kind_filter(text: str) -> str | None:
    folded = unicodedata.normalize("NFD", (text or "").lower())
    folded = "".join(c for c in folded if unicodedata.category(c) != "Mn")
    if re.search(r"\b(kredytow\w*|credit)\b", folded):
        return "credit"
    if re.search(r"\b(debetow\w*|debit)\b", folded):
        return "debit"
    return None


def _match_bill(text: str, bills: list):
    t = (text or "").lower()
    hits = [b for b in bills if any(len(w) >= 4 and w in t for w in b.recipient.lower().split())]
    return hits[0] if len(hits) == 1 else None


def _match_limit_type(text: str) -> str | None:
    t = (text or "").lower()
    if re.search(r"bankomat|\batm\b|wypłat|wyplat|withdraw|cash", t):
        return "ATM"
    if re.search(r"internet|online|sieci|web", t):
        return "ONLINE"
    if re.search(r"płatno|platno|kart[ąa] |payment|purchase|spend", t):
        return "CARD"
    return None


def _describe(tx, lang: str = "pl") -> str:
    d = tx.description or ""
    if d.startswith("Bill payment: "):
        return ("opłata rachunku " if lang == "pl" else "bill payment ") + d[len("Bill payment: "):]
    if d == "Cash deposit":
        return "wpłata gotówki" if lang == "pl" else "cash deposit"
    if d == "Cash withdrawal":
        return "wypłata gotówki" if lang == "pl" else "cash withdrawal"
    if d.startswith("Transfer to"):
        return "przelew" if lang == "pl" else "transfer"
    return d


def _when(due: str, lang: str) -> str:
    try:
        _, m, d = (int(x) for x in str(due).split("-"))
        return f"{d} {_MONTHS['pl'][m - 1]}" if lang == "pl" else f"{_MONTHS['en'][m - 1]} {d}"
    except (ValueError, IndexError):
        return str(due)


class DemoDialog:
    def __init__(self, bank, customer_id: str, read_only: bool = False) -> None:
        self.bank = bank
        self.customer_id = customer_id
        self.ops = OperationManager(bank, customer_id, read_only)
        self.awaiting: str | None = None  # intencja, dla której dopytaliśmy o kartę, rachunek lub limit
        self.draft: dict = {}  # częściowo zebrana zmiana limitu: card_id, limit_type, amount (grosze)
        self.last_reply: str | None = None
        self.has_introduced = False
        self.last_listed_bills: list[str] = []
        self.lang = "pl"  # język bieżącej rozmowy; odpowiadamy w języku ostatniej wypowiedzi
        self.user_name: str | None = None  # imię podane przez rozmówcę; nie utożsamiamy go z właścicielem konta
        self.history: deque[tuple[str, str]] = deque(maxlen=HISTORY_TURNS)

    @property
    def customer(self):
        return self.bank.customers[self.customer_id]

    def respond(self, text: str, lang: str | None = None) -> DialogResult:
        """lang: język wykryty przez ASR (pl/en); jeśli brak, rozpoznajemy go z samego tekstu."""
        text = (text or "").strip()
        detected = detect_lang(text, self.lang)
        if detected is None and lang in ("pl", "en"):
            detected = lang
        if detected:
            self.lang = detected
        self._remember_user_name(text)
        result = self._respond(text)
        if text and not self.has_introduced:
            introduction = (
                "Hello, I am your AI banking assistant. "
                if self.lang == "en"
                else "Dzień dobry, jestem asystentem AI banku. "
            )
            result.reply = introduction + result.reply
            self.has_introduced = True
        result.lang = self.lang
        self.last_reply = result.reply
        if text and result.intent != "error":
            self.history.append((text, result.reply))
        return result

    def _remember_user_name(self, text: str) -> None:
        # Zapamiętuj wyłącznie jawne przedstawienie się. Sam właściciel konta
        # pozostaje osobną informacją pobieraną z danych bankowych.
        name_pattern = r"([^\W\d_]+(?:-[^\W\d_]+)?)"
        patterns = (
            r"\b(?:mam\s+na\s+imi[eę]|nazywam\s+si[eę]|jestem|my\s+name\s+is|call\s+me)\s+" + name_pattern + r"\b",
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
        folded = "".join(c for c in normalized if unicodedata.category(c) != "Mn")
        # Polish ł does not decompose under NFD, but our accent-insensitive rules
        # use its ASCII form (e.g. "powiedziałam" -> "powiedzialam").
        return folded.replace("ł", "l")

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
        L = self.lang

        folded = re.sub(r"[^a-ząćęłńóśźż ]", " ", text.lower())
        folded = " ".join(folded.split())

        # Krótkie dopytanie „jakie?” po informacji o liczbie rachunków
        # powinno pokazać tę samą, aktualną listę zamiast trafiać do NLU.
        if self.last_listed_bills and re.fullmatch(r"(?:a\s+)?(?:jakie|ktore|które|jakich)\s*", folded):
            return DialogResult(self._format_unpaid_bills(), "get_bills")
        if re.search(r"\b(jak mam na imi[eę]|jak si[eę] nazywam|what is my name|what's my name|whats my name)\b", folded):
            owner = f"{self.customer.first_name} {self.customer.last_name}"
            if L == "en":
                reply = (f"You told me your name is {self.user_name}." if self.user_name
                         else f"You haven't told me your name yet. The demo account belongs to {owner}.")
            else:
                reply = (f"Podałaś mi, że masz na imię {self.user_name}." if self.user_name
                         else f"Nie podałaś mi jeszcze swojego imienia. Właścicielem konta demonstracyjnego jest {owner}.")
            return DialogResult(reply, "recall_name")

        recalled = self._recall_from_history(text) if L == "pl" else None
        if recalled:
            return DialogResult(recalled, "recall_history")

        # 1. Odpowiedź na dopytanie o kartę, rachunek lub limit z poprzedniej tury
        if self.awaiting:
            pending, self.awaiting = self.awaiting, None
            if pending in ("block_card", "unblock_card"):
                card = _match_card(text, self.customer.get_cards())
                if card:
                    return DialogResult(self._propose_card(pending, card), pending)
            elif pending == "pay_bill":
                bill = _match_bill(text, self._unpaid_bills())
                if bill:
                    return DialogResult(self._ask_bill_card(bill), pending)
            elif pending == "pay_bill_card":
                card = _match_card(text, self.customer.get_cards())
                if card and self.draft.get("bill_id"):
                    bill_id = self.draft.pop("bill_id")
                    if bill_id == "ALL":
                        return DialogResult(self._propose_all_bills(self._unpaid_bills(), card), "pay_bill")
                    bill = self.bank.bills.get(bill_id)
                    if bill and not bill.is_paid():
                        return DialogResult(self._propose_bill(bill, card), "pay_bill")
            elif pending == "get_limit":
                card = _match_card(text, self.customer.get_cards())
                if card:
                    return DialogResult(self._show_limits(card, self.draft.pop("limit_type", None)), pending)
            elif pending == "set_limit":
                self._fill_draft(text)
                if self.draft.get("card_id") or self.draft.get("limit_type") or self.draft.get("amount"):
                    return DialogResult(self._continue_limit(), pending)
            # Zachowaj kontekst pytania uzupełniającego dla NLU, jeśli prosta reguła
            # nie rozpoznała odpowiedzi (np. liczby wypowiedzianej słownie).
            self.awaiting = pending
        awaiting_summary = _AWAITING_SUMMARY.get(self.awaiting)

        # 2. Krótkie "tak"/"nie" przy oczekującej operacji: bez LLM-a (szybciej i pewniej)
        if self.ops.pending:
            words = re.sub(r"[^\w\s']", " ", text.lower()).split()
            if 0 < len(words) <= 3 and words[0] in _YES:
                return DialogResult(self._confirm(), "confirm")
            if 0 < len(words) <= 4 and words[0] in _NO:
                return DialogResult(self._deny(), "deny")

        # Jednoznaczne pytania o dane konta nie powinny zależeć od klasyfikacji LLM.
        folded_plain = self._fold_text(text)
        if re.fullmatch(r"(?:status (?:mojej |moich )?kart\w*|(?:jakie mam|pokaz|wymien) (?:moje )?karty|(?:my )?(?:credit |debit )?card status)[?.! ]*", folded_plain):
            intent = "get_card_status"
            if re.search(r"\b(kredytow\w*|credit)\b", folded_plain):
                slot = {"card": "credit"}
            elif re.search(r"\b(debetow\w*|debit)\b", folded_plain):
                slot = {"card": "debit"}
            else:
                slot = {}
            reply = self._handle(Nlu(intent, slots=slot), text)
            return DialogResult(reply, intent)
        if re.search(r"\b(saldo|ile mam (?:pieniedzy|na koncie)|stan konta)\b", folded_plain):
            return DialogResult(self._handle(Nlu("get_balance"), text), "get_balance")
        if re.fullmatch(r"(?:(?:pokaz|wymien) )?(?:moje )?(?:nieoplacone )?rachunki[?.! ]*", folded_plain):
            return DialogResult(self._handle(Nlu("get_bills"), text), "get_bills")

        # 3. Rozumienie wypowiedzi przez LLM (główny model, w razie błędu zapasowy).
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
                    lang=L,
                ),
                validate=parse_nlu,
                max_tokens=300,
            )
        except (ApiError, ConfigError) as exc:
            return DialogResult(msg(L, "error_conn"), "error", int((time.perf_counter() - t0) * 1000), note=str(exc)[:300])
        llm_ms = int((time.perf_counter() - t0) * 1000)

        try:
            reply = self._handle(nlu, text)
        except (KeyError, TypeError, ValueError, IndexError):
            reply = msg(L, "state_error")
        return DialogResult(reply, nlu.intent, llm_ms, res.model, topic=nlu.topic)

    def _nlu_state(self) -> dict:
        """Minimalny stan demonstracyjnego klienta przekazywany do klasyfikacji i odpowiedzi."""
        accounts = self.customer.get_accounts()
        account = next((item for item in accounts if item.is_active()), accounts[0] if accounts else None)
        return {
            "user": f"{self.customer.first_name} {self.customer.last_name}",
            "conversation_user_name": self.user_name,
            "balance": account.get_balance() / 100 if account else None,
            "currency": account.currency if account else None,
            "cards": [
                {
                    "kind": _card_kind(card),
                    "last4": card.get_last_four_digits(),
                    "status": card.status.value,
                    "daily_limits_pln": {t.value: v / 100 for t, v in card.get_limits().items()},
                }
                for card in self.customer.get_cards()
            ],
            "bills": [bill.get_details() for bill in self.customer.get_bills()],
            "transactions": [tx.get_details() for tx in self.customer.get_transactions()[-5:]],
        }

    # ---- intencje --------------------------------------------------------------------

    def _handle(self, nlu: Nlu, text: str) -> str:
        intent = nlu.intent
        L = self.lang
        cards = self.customer.get_cards()

        if intent == "get_balance":
            accounts = [a for a in self.customer.get_accounts() if a.is_active()]
            if not accounts:
                return msg(L, "no_account")
            return msg(L, "balance", amount=grosze_to_words(accounts[0].get_balance(), L))

        if intent == "get_transactions":
            items = self.customer.get_transactions()
            if not items:
                return msg(L, "no_transactions")
            n = min(max(int(nlu.slots.get("n", 3)), 1), 5)
            lines = []
            for t in reversed(items[-n:]):
                kind = msg(L, "kind_in" if t.transaction_type is TransactionType.DEPOSIT else "kind_out")
                lines.append(msg(L, "tx_line", desc=_describe(t, L), kind=kind, amount=grosze_to_words(t.amount, L)))
            return msg(L, "tx_header") + " " + " ".join(lines)

        if intent == "get_card_status":
            if not cards:
                return msg(L, "no_cards")
            query = f"{nlu.slots.get('card', '')} {text}"
            card = _match_card(query, cards)
            kind = _card_kind_filter(query)
            chosen = [card] if card else [c for c in cards if kind is None or _card_kind(c) == kind]
            if not chosen:
                return msg(L, "no_cards")
            return " ".join(
                msg(L, "card_status", card=_card_phrases(c, L)["cap"],
                    status=msg(L, "status_blocked" if c.is_blocked() else "status_active"))
                for c in chosen
            )

        if intent == "get_bills":
            return self._format_unpaid_bills()

        if intent == "get_limit":
            if not cards:
                return msg(L, "no_cards")
            limit_type = nlu.slots.get("limit_type") or _match_limit_type(text)
            card = _match_card(f"{nlu.slots.get('card', '')} {text}", cards)
            if card is None and len(cards) == 1:
                card = cards[0]
            if card is None and limit_type is None:
                self.awaiting, self.draft = "get_limit", {}
                return msg(L, "which_card", options=self._card_options(cards))
            if card is None:
                # rodzaj limitu znany, karty nie: podaj ten limit dla każdej karty
                return " ".join(self._show_limits(c, limit_type) for c in cards)
            return self._show_limits(card, limit_type)

        if intent == "set_limit":
            if not cards:
                return msg(L, "no_cards")
            if self.awaiting != "set_limit":
                self.draft = {}
            card = _match_card(f"{nlu.slots.get('card', '')} {text}", cards) or (cards[0] if len(cards) == 1 else None)
            if card:
                self.draft["card_id"] = card.card_id
            limit_type = nlu.slots.get("limit_type") or _match_limit_type(text)
            if limit_type:
                self.draft["limit_type"] = limit_type
            if "new_limit_pln" in nlu.slots:
                self.draft["amount"] = int(nlu.slots["new_limit_pln"]) * 100
            return self._continue_limit()

        if intent in ("block_card", "unblock_card"):
            card = _match_card(f"{nlu.slots.get('card', '')} {text}", cards)
            if card is None and len(cards) == 1:
                card = cards[0]
            if not cards:
                return msg(L, "no_cards")
            if card is None:
                self.awaiting = intent
                return msg(L, "which_card", options=self._card_options(cards))
            return self._propose_card(intent, card)

        if intent == "pay_bill":
            bills = self._unpaid_bills()
            if not bills:
                return msg(L, "no_unpaid")
            if str(nlu.slots.get("bill", "")).upper() == "ALL" and len(bills) > 1:
                return self._ask_bill_card(bills)
            bill = _match_bill(f"{nlu.slots.get('bill', '')} {text}", bills) or (bills[0] if len(bills) == 1 else None)
            if bill is None:
                self.awaiting = "pay_bill"
                options = msg(L, "or").join(
                    msg(L, "bill_option", recipient=b.recipient, amount=grosze_to_words(b.amount, L)) for b in bills)
                return msg(L, "which_bill", options=options)
            card = _match_card(text, cards)
            return self._propose_bill(bill, card) if card else self._ask_bill_card(bill)

        if intent == "transfer":
            return msg(L, "no_transfer")

        if intent == "confirm":
            return self._confirm()
        if intent == "deny":
            return self._deny()
        if intent == "cancel_last":
            return self._cancel_last()

        if intent == "repeat":
            return self.last_reply or msg(L, "repeat_none")

        if intent == "faq":
            answer = msg(L, f"faq_{nlu.topic}")
            if nlu.topic == "card_issues" and cards:
                answer += " " + " ".join(
                    msg(L, "card_status", card=_card_phrases(c, L)["cap"],
                        status=msg(L, "status_blocked" if c.is_blocked() else "status_active"))
                    for c in cards
                )
            return answer

        if intent == "answer_from_context":
            reply = (nlu.reply or "").strip()
            if not reply or _UNSAFE_REPLY.search(reply):
                return msg(L, "unknown")
            return reply

        if intent == "greeting":
            return msg(L, "greeting")
        if intent == "goodbye":
            return msg(L, "goodbye")
        if intent == "handover":
            return msg(L, "handover")
        if intent == "out_of_scope":
            return msg(L, "out_of_scope")

        return msg(L, "unknown")

    # ---- limity kart -------------------------------------------------------------------

    def _card_options(self, cards) -> str:
        return msg(self.lang, "or").join(_card_phrases(c, self.lang)["short"] for c in cards)

    def _label(self, limit_type: str) -> str:
        return _LIMIT_LABEL[self.lang][limit_type]

    def _show_limits(self, card, limit_type: str | None) -> str:
        L = self.lang
        p = _card_phrases(card, L)
        limits = self.bank.get_card_limits(card.card_id)
        if limit_type:
            return msg(L, "limit_one", label=self._label(limit_type), card=p["gen"],
                       amount=grosze_to_words(limits[LimitType(limit_type)], L))
        lines = " ".join(
            msg(L, "limit_line", label=self._label(t.value).capitalize(), amount=grosze_to_words(v, L))
            for t, v in limits.items()
        )
        return msg(L, "limits_card", card=p["cap"], lines=lines)

    def _fill_draft(self, text: str) -> None:
        card = _match_card(text, self.customer.get_cards())
        if card:
            self.draft["card_id"] = card.card_id
        limit_type = _match_limit_type(text)
        if limit_type:
            self.draft["limit_type"] = limit_type
        # Cztery cyfry to końcówka karty, nie kwota.
        stripped = re.sub(r"\b\d{4}\b(?=.*(karta|kart|card))", " ", text.lower()) if card else text
        m = re.search(r"\d[\d ]*(?:[.,]\d{1,2})?", stripped)
        if m and not (card and m.group().strip() == card.get_last_four_digits()):
            self.draft["amount"] = int(round(float(m.group().replace(" ", "").replace(",", ".")) * 100))

    def _continue_limit(self) -> str:
        """Zbiera kartę, rodzaj limitu i kwotę; gdy jest komplet, składa propozycję do potwierdzenia."""
        L = self.lang
        cards = self.customer.get_cards()
        d = self.draft
        self.awaiting = "set_limit"
        if "card_id" not in d:
            return msg(L, "ask_limit_card", options=self._card_options(cards))
        if "limit_type" not in d:
            return msg(L, "ask_limit_type")
        if "amount" not in d:
            return msg(L, "ask_limit_amount", label=self._label(d["limit_type"]))
        self.awaiting = None
        self.draft = {}
        card = self.bank.cards[d["card_id"]]
        limit_type = LimitType(d["limit_type"])
        low, high = LIMIT_RANGES[limit_type]
        label = self._label(limit_type.value)
        if not low <= d["amount"] <= high:
            return msg(L, "limit_range", label=label, low=grosze_to_words(low, L), high=grosze_to_words(high, L))
        return self._propose_limit(card, limit_type, d["amount"])

    def _propose_limit(self, card, limit_type: LimitType, amount: int) -> str:
        L = self.lang
        p = _card_phrases(card, L)
        old = card.get_limit(limit_type)
        label = self._label(limit_type.value)
        if old == amount:
            return msg(L, "limit_same", label=label, card=p["gen"], amount=grosze_to_words(amount, L))
        new_w = grosze_to_words(amount, L)
        self.ops.propose(
            "set_limit", card.card_id,
            f"zmiana dziennego limitu {limit_type.value} {p['summary']} z {old // 100} zł na {amount // 100} zł",
            msg(L, "ask_limit", label=label, card=p["gen"], old=grosze_to_words(old, L), new=new_w),
            msg(L, "done_limit", label=label, card=p["gen"], new=new_w),
            payload={"limit_type": limit_type.value, "amount": amount},
        )
        return self._pending_ask()

    # ---- operacje dwufazowe ------------------------------------------------------------

    def _unpaid_bills(self) -> list:
        return [b for b in self.customer.get_bills() if not b.is_paid()]

    def _format_unpaid_bills(self) -> str:
        L = self.lang
        bills = self._unpaid_bills()
        self.last_listed_bills = [b.recipient for b in bills]
        if not bills:
            return msg(L, "no_unpaid")
        n = len(bills)
        head = msg(L, "bills_head_one") if n == 1 else (
            msg(L, "bills_head_few", n=n) if (L == "pl" and 2 <= n % 10 <= 4 and not 12 <= n % 100 <= 14)
            else msg(L, "bills_head_many", n=n))
        lines = [msg(L, "bill_line", recipient=b.recipient, amount=grosze_to_words(b.amount, L),
                     due=_when(b.due_date, L)) for b in bills]
        return head + " " + " ".join(lines)

    def _propose_card(self, intent: str, card) -> str:
        L = self.lang
        p = _card_phrases(card, L)
        if intent == "block_card":
            if card.is_blocked():
                return msg(L, "already_blocked")
            if not card.is_active():
                return msg(L, "expired_block")
            self.ops.propose(intent, card.card_id, f"zablokowanie {p['summary']}",
                             msg(L, "ask_block", card=p["acc"]), msg(L, "done_block", card=p["cap"]))
        else:
            if card.is_active():
                return msg(L, "already_active")
            if not card.is_blocked():
                return msg(L, "expired_unblock")
            self.ops.propose(intent, card.card_id, f"odblokowanie {p['summary']}",
                             msg(L, "ask_unblock", card=p["acc"]), msg(L, "done_unblock", card=p["cap"]))
        return self._pending_ask()

    def _ask_bill_card(self, bill_or_bills) -> str:
        bills = bill_or_bills if isinstance(bill_or_bills, list) else [bill_or_bills]
        self.awaiting = "pay_bill_card"
        self.draft["bill_id"] = "ALL" if isinstance(bill_or_bills, list) else bill_or_bills.bill_id
        options = msg(self.lang, "or").join(_card_phrases(c, self.lang)["short"] for c in self.customer.get_cards())
        return msg(self.lang, "which_payment_card", recipient=("wszystkie rachunki" if len(bills) > 1 else bills[0].recipient), options=options)

    def _propose_bill(self, bill, card) -> str:
        L = self.lang
        account = self.ops.account
        if account is None:
            return msg(L, "no_account_pay")
        if not card.is_active():
            return msg(L, "expired_block") if not card.is_blocked() else msg(L, "already_blocked")
        if card.card_type.value == "DEBET" and not account.has_sufficient_funds(bill.amount):
            return msg(L, "no_funds_bill")
        if card.card_type.value == "CREDIT" and not card.has_sufficient_credit(bill.amount):
            return msg(L, "no_credit_bill")
        amount = grosze_to_words(bill.amount, L)
        self.ops.propose(
            "pay_bill", bill.bill_id, f"opłacenie rachunku {bill.recipient} na kwotę {_pln(bill.amount)}",
            msg(L, "ask_pay_by_card", recipient=bill.recipient, amount=amount, card=_card_phrases(card, L)["gen"]),
            msg(L, "done_pay", recipient=bill.recipient, amount=amount),
            payload={"card_id": card.card_id},
        )
        return self._pending_ask()

    def _propose_all_bills(self, bills, card) -> str:
        L = self.lang
        account = self.ops.account
        if account is None:
            return msg(L, "no_account_pay")
        total = sum(b.amount for b in bills)
        if card.card_type.value == "DEBET" and not account.has_sufficient_funds(total):
            return msg(L, "no_funds_bills")
        if card.card_type.value == "CREDIT" and not card.has_sufficient_credit(total):
            return msg(L, "no_credit_bill")
        amount = grosze_to_words(total, L)
        self.ops.propose(
            "pay_all_bills", "ALL", f"opłacenie wszystkich nieopłaconych rachunków ({len(bills)}) na kwotę {_pln(total)}",
            msg(L, "ask_pay_all_by_card", count=len(bills), amount=amount, card=_card_phrases(card, L)["gen"]),
            msg(L, "done_pay_all", amount=amount),
            payload={"card_id": card.card_id},
        )
        return self._pending_ask()

    def _pending_ask(self) -> str:
        """Pytanie o potwierdzenie. Operacje z PIN-em zatwierdza się w oknie, nie słowem "tak"."""
        op = self.ops.pending
        if op.needs_pin:
            op.ask = _YES_NO_PROMPT.sub("", op.ask).rstrip() + " " + msg(self.lang, "pin_hint")
        return op.ask

    def _confirm(self, pin_verified: bool = False) -> str:
        L = self.lang
        if self.ops.pending is not None and self.ops.pending.needs_pin and not pin_verified:
            return msg(L, "pin_needed")  # samo "tak" nie wystarcza, PIN wpisuje się w oknie
        op = self.ops.confirm(pin_verified=pin_verified)
        if op is None:
            return msg(L, "confirm_none")
        return op.done if op.status == EXECUTED else f"{msg(L, 'fail')} {msg(L, op.error or 'err_generic')}"

    def submit_pin(self, pin: str) -> DialogResult:
        """Weryfikuje PIN klienta (bcrypt w Customer.verify_pin) i dopiero wtedy wykonuje operację.

        PIN nie przechodzi przez LLM, historię rozmowy ani logi. Po MAX_PIN_ATTEMPTS błędach operacja jest anulowana.
        """
        L = self.lang
        op = self.ops.pending
        if op is None or not op.needs_pin:
            return DialogResult(msg(L, "confirm_none"), "pin_none", lang=L)
        if self.customer.verify_pin(pin):
            return DialogResult(self._confirm(pin_verified=True), "pin_ok", lang=L)
        self.ops.pin_failures += 1
        left = MAX_PIN_ATTEMPTS - self.ops.pin_failures
        if left <= 0:
            self.ops.cancel()
            return DialogResult(msg(L, "pin_locked"), "pin_locked", lang=L)
        return DialogResult(msg(L, "pin_wrong", left=left), "pin_wrong", lang=L)

    def cancel_pending(self) -> DialogResult:
        return DialogResult(self._deny(), "deny", lang=self.lang)

    def _deny(self) -> str:
        return msg(self.lang, "deny_done" if self.ops.cancel() else "deny_none")

    def _cancel_last(self) -> str:
        L = self.lang
        if self.ops.cancel():
            return msg(L, "cancel_done")
        last: Operation | None = self.ops.last
        if last is None or last.status != EXECUTED:
            return msg(L, "cancel_none")
        if last.kind in ("block_card", "unblock_card"):
            card = self.bank.cards[last.target_id]
            return self._propose_card("unblock_card" if last.kind == "block_card" else "block_card", card)
        if last.kind == "set_limit" and last.previous is not None:
            return self._propose_limit(self.bank.cards[last.target_id], LimitType(last.payload["limit_type"]), last.previous)
        return msg(L, "undo_bill")
