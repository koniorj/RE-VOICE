"""Tymczasowy rozmówca do demo: rozumie wypowiedź (LLM) i odpowiada, ale NIE zmienia banku.

Stan banku jest tylko czytany. Operacje (blokada karty, płatność, zmiana limitu) są
rozpoznawane i nazwane, ale niewykonywane, a asystent mówi to wprost, więc nie deklaruje
niczego, czego nie zrobił. Odpowiedzi składamy z szablonów i danych ze stanu (szybciej i
bez ryzyka zmyślonych liczb); LLM służy tu wyłącznie do rozumienia wypowiedzi (dialog/nlu.py).

Docelowo ten moduł zastąpi dialog/manager.py (operacje dwufazowe na MockBank).
"""
from __future__ import annotations

import re
import time
from dataclasses import dataclass

from ..audio.normalize import digits_to_words, grosze_to_words
from ..clients import llm
from ..clients._http import ApiError
from ..config import ConfigError
from .nlu import Nlu, build_messages, parse_nlu

NO_CHANGE = "W tej wersji demonstracyjnej niczego nie zmieniam w banku"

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

# (mianownik, dopełniacz, przymiotnik w dopełniaczu) dla znanych kluczy kart w stanie demo
_CARD_WORDS = {
    "debit": ("karta debetowa", "karty debetowej", "debetowej"),
    "credit": ("karta kredytowa", "karty kredytowej", "kredytowej"),
}

_UNKNOWN_REPLY = "Nie jestem pewna, czy dobrze zrozumiałam. Mogę podać saldo, ostatnie operacje albo status karty."
_ERROR_REPLY = "Przepraszam, mam chwilowy problem z połączeniem. Spróbuj za moment."


@dataclass
class DialogResult:
    reply: str
    intent: str
    llm_ms: int = 0
    model: str | None = None
    note: str | None = None


# ---- odczyt stanu (tylko do odczytu) ---------------------------------------------------


def _grosze(value) -> int:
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
    """(mianownik, dopełniacz, przymiotnik) opisu karty, z końcówką numeru zapisaną słowami."""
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


def _status_word(card: dict) -> str:
    return "zablokowana" if card["status"] == "BLOCKED" else "aktywna"


# ---- rozmowa --------------------------------------------------------------------------


class DemoDialog:
    def __init__(self) -> None:
        self.reset()

    def reset(self) -> None:
        self.awaiting: str | None = None  # intencja, dla której dopytaliśmy o kartę
        self.last_reply: str | None = None

    def respond(self, text: str, state: dict) -> DialogResult:
        result = self._respond((text or "").strip(), state)
        self.last_reply = result.reply
        return result

    def _respond(self, text: str, state: dict) -> DialogResult:
        cards = _cards(state)

        # 1. Odpowiedź na dopytanie o kartę z poprzedniej tury
        if self.awaiting:
            pending, self.awaiting = self.awaiting, None
            card = _match_card(text, cards)
            if card:
                return DialogResult(self._card_action(pending, card), pending)

        # 2. Powitania, podziękowania, pożegnania: bez LLM-a (szybciej)
        social = self._social(text)
        if social:
            return DialogResult(social, "social")

        # 3. Rozumienie wypowiedzi przez LLM (główny model, w razie błędu zapasowy)
        t0 = time.perf_counter()
        try:
            nlu, res = llm.chat_json(build_messages(text), validate=parse_nlu, max_tokens=120)
        except (ApiError, ConfigError) as exc:
            return DialogResult(_ERROR_REPLY, "error", int((time.perf_counter() - t0) * 1000), note=str(exc)[:300])
        llm_ms = int((time.perf_counter() - t0) * 1000)

        try:
            reply = self._handle(nlu, text, state, cards)
        except (KeyError, TypeError, ValueError):
            reply = "Nie mogę teraz odczytać stanu konta."
        return DialogResult(reply, nlu.intent, llm_ms, res.model)

    @staticmethod
    def _social(text: str) -> str | None:
        words = re.sub(r"[^\w\s]", " ", text.lower()).split()
        if not words or len(words) > 3:
            return None
        joined = " ".join(words)
        if re.match(r"^(dzień dobry|dobry wieczór|dobry|cześć|witam|hej|halo)\b", joined):
            return "Dzień dobry! W czym mogę pomóc?"
        if re.match(r"^(dzięki|dziękuję|dziękuje)\b", joined):
            return "Proszę bardzo. Czy mogę jeszcze w czymś pomóc?"
        if re.match(r"^(do widzenia|żegnam|na razie|dobranoc|pa)\b", joined):
            return "Do widzenia! Miłego dnia."
        return None

    def _handle(self, nlu: Nlu, text: str, state: dict, cards: list[dict]) -> str:
        intent = nlu.intent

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
            return "W tej wersji demo nie mam informacji o dziennym limicie wypłat z bankomatu."

        if intent in ("block_card", "unblock_card"):
            card = _match_card(f"{nlu.slots.get('card', '')} {text}", cards)
            if card is None and len(cards) == 1:
                card = cards[0]
            if card is None and not cards:
                return "W tym demo nie widzę żadnych kart."
            if card is None:
                self.awaiting = intent
                names = " czy ".join(_card_forms(c)[2] for c in cards)
                return f"Której karty to dotyczy: {names}?"
            return self._card_action(intent, card)

        if intent == "change_atm_limit":
            amount = nlu.slots.get("new_limit_pln")
            what = f"zmianę dziennego limitu na {grosze_to_words(amount * 100)}" if amount else "zmianę limitu wypłat z bankomatu"
            return f"Rozumiem, chodzi o {what}. {NO_CHANGE}."

        if intent == "pay_bill":
            return f"Rozumiem, chodzi o opłacenie rachunku. {NO_CHANGE}, więc nie wykonuję płatności."

        if intent == "confirm":
            return f"Nie mam żadnej operacji do potwierdzenia. {NO_CHANGE}."

        if intent == "deny":
            return "Dobrze, niczego nie zmieniałam."

        if intent == "cancel_last":
            return "Niczego nie wykonałam, więc nie ma czego anulować. Stan konta pozostaje bez zmian."

        if intent == "repeat":
            return self.last_reply or "Nie mam jeszcze nic do powtórzenia."

        if intent == "faq":
            answer = FAQ[nlu.topic]
            if nlu.topic == "card_issues" and cards:
                statuses = " ".join(f"{_card_forms(c)[0].split(' kończąca')[0].capitalize()} jest {_status_word(c)}." for c in cards)
                answer += " " + statuses
            return answer

        return _UNKNOWN_REPLY

    def _card_action(self, intent: str, card: dict) -> str:
        """Nazywa operację na karcie, ale jej nie wykonuje (stan banku bez zmian)."""
        _, gen, _ = _card_forms(card)
        blocked = card["status"] == "BLOCKED"
        if intent == "block_card":
            if blocked:
                return "Ta karta jest już zablokowana, więc nie ma czego blokować."
            return f"Rozumiem, chodzi o zablokowanie {gen}. {NO_CHANGE}, więc karta nadal jest aktywna."
        if not blocked:
            return "Ta karta jest aktywna, więc nie ma czego odblokowywać."
        return f"Rozumiem, chodzi o odblokowanie {gen}. {NO_CHANGE}, więc karta nadal jest zablokowana."
