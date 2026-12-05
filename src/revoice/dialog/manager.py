"""Dialog manager: coordinates NLU, bank operations, and natural LLM conversation."""
from __future__ import annotations

import re
import time
import unicodedata
from dataclasses import dataclass
from typing import Any

from ..audio.normalize import digits_to_words, grosze_to_words
from ..bank.service import BankingService
from ..clients import llm
from ..clients._http import ApiError
from ..config import ConfigError
from . import responses
from .nlu import Nlu, build_messages, parse_nlu

_CARD_WORDS = {
    "debit": ("karta debetowa", "karty debetowej", "debetowej"),
    "credit": ("karta kredytowa", "karty kredytowej", "kredytowej"),
}

_YES_RE = re.compile(r"^(tak|potwierdzam|zgadzam się|zgoda|dawaj|wykonaj|ok|okej|dobrze|jasne|poproszę)\b", re.I)
_NO_RE = re.compile(r"^(nie|anuluj|cofnij|rezygnuję|stop|przerwij|wycofaj|zostaw)\b", re.I)
_UNDO_RE = re.compile(r"\b(anuluj|cofnij|wycofaj|odwróć)\b", re.I)

_UNKNOWN_REPLY = (
    "Nie jestem pewna, czy dobrze zrozumiałam. Mogę sprawdzić saldo, historię transakcji, "
    "status kart, rachunki do opłacenia albo zmienić limit w bankomacie."
)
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
    nom, gen, adj = _CARD_WORDS.get(
        card["key"],
        ("karta", "karty", f"o numerze {digits_to_words(card['last4'])}"),
    )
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
        elif card["key"] == "debit" and "debit" in t or "debet" in t:
            if card["key"] == "debit":
                hits.append(card)
        elif card["key"] == "credit" and ("credit" in t or "kredyt" in t):
            hits.append(card)
    return hits[0] if len(hits) == 1 else None


def _fold_polish(text: str) -> str:
    normalized = unicodedata.normalize("NFD", (text or "").lower())
    normalized = "".join(ch for ch in normalized if unicodedata.category(ch) != "Mn")
    return " ".join(re.sub(r"[^a-z0-9 ]", " ", normalized).split())


def _smalltalk_reply(text: str) -> tuple[str, str] | None:
    """Szybka ścieżka wyłącznie dla krótkich, samodzielnych powitań/pożegnań (<= 2 słowa)."""
    phrase = _fold_polish(text)
    if len(phrase.split()) > 2:
        return None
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
    }
    return replies.get(phrase)


class DialogManager:
    def __init__(self, bank: BankingService | None = None) -> None:
        self.bank = bank or BankingService()
        self.reset()

    def reset(self) -> None:
        self.bank.cancel()
        self.history: list[dict[str, str]] = []
        self.user_facts: dict[str, str] = {}
        self.awaiting_slot: dict[str, Any] | None = None
        self.pending_op: dict[str, Any] | None = None
        self.last_executed: dict[str, Any] | None = None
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
            reply = responses.asr_empty()
            self.last_reply = reply
            return DialogResult(reply, "asr_empty")

        self.history.append({"role": "user", "content": cleaned})
        self._remember_user_facts(cleaned)
        result = self._respond(cleaned, state)
        self.history.append({"role": "assistant", "content": result.reply})
        if len(self.history) > 24:
            self.history = self.history[-24:]
        self.last_reply = result.reply
        return result

    def _respond(self, text: str, state: dict) -> DialogResult:
        cards = _cards(state)
        word_count = len(_fold_polish(text).split())

        # 1. Krótkie, jednoznaczne potwierdzenie lub odmowa dla oczekującej operacji (bez zbędnego LLM)
        if self.pending_op and word_count <= 3:
            if _YES_RE.search(text):
                op, self.pending_op = self.pending_op, None
                reply = self._execute(op, state)
                return DialogResult(reply, "confirm")
            if _NO_RE.search(text):
                self.pending_op = None
                self.bank.cancel()
                return DialogResult("Dobrze, anulowałam tę operację. W czym jeszcze mogę pomóc?", "deny")

        # 2. Dopytanie o brakujący parametr z poprzedniej tury
        if self.awaiting_slot:
            slot_res = self._try_fill_awaiting_slot(text, state, cards)
            if slot_res is not None:
                return slot_res
            # Użytkownik odpowiedział czymś innym (zmienił temat) -> porzucamy awaiting_slot i idziemy do NLU
            self.awaiting_slot = None

        # 3. Krótkie, samodzielne powitania/pożegnania (<= 2 słowa)
        social = _smalltalk_reply(text)
        if social:
            reply, intent = social
            return DialogResult(reply, intent)

        # 4. Szybkie "anuluj / cofnij" po wykonaniu operacji (gdy brak pending_op)
        if _UNDO_RE.search(text) and not self.pending_op and self.last_executed and word_count <= 4:
            undo_op = self._build_undo(self.last_executed, state)
            if undo_op:
                self.pending_op = undo_op
                self.bank.propose(undo_op)
                return DialogResult(
                    f"Operacja, czyli {self.last_executed['summary']}, została już wykonana. Czy mam ją teraz cofnąć?",
                    "offer_undo",
                )

        # 5. Pełne NLU przez LLM (z historią, stanem dialogu i kontekstem konta)
        t0 = time.perf_counter()
        try:
            messages = build_messages(
                text,
                history=self.history[:-1],
                pending_summary=self.pending_op["summary"] if self.pending_op else None,
                last_operation_summary=self.last_executed["summary"] if self.last_executed else None,
                awaiting_summary=self.awaiting_slot["intent"] if self.awaiting_slot else None,
                state=state,
            )
            nlu, res = llm.chat_json(messages, validate=parse_nlu, max_tokens=160)
        except (ApiError, ConfigError) as exc:
            return DialogResult(_ERROR_REPLY, "error", int((time.perf_counter() - t0) * 1000), note=str(exc)[:300])
        llm_ms = int((time.perf_counter() - t0) * 1000)

        if nlu.slots.get("user_name"):
            self.user_facts["name"] = str(nlu.slots["user_name"]).strip().capitalize()

        try:
            reply = self._handle_nlu(nlu, text, state, cards)
        except (KeyError, TypeError, ValueError):
            reply = "Nie mogę teraz odczytać danych konta."
        return DialogResult(reply, nlu.intent, llm_ms, res.model)

    def _try_fill_awaiting_slot(self, text: str, state: dict, cards: list[dict]) -> DialogResult | None:
        assert self.awaiting_slot is not None
        pending_intent = self.awaiting_slot["intent"]

        if pending_intent in ("block_card", "unblock_card"):
            card = _match_card(text, cards)
            if card:
                self.awaiting_slot = None
                return DialogResult(self._propose_card(pending_intent, card), pending_intent)

        elif pending_intent == "change_atm_limit":
            nums = re.findall(r"\d+", text.replace(" ", ""))
            if nums:
                self.awaiting_slot = None
                return DialogResult(self._propose_limit(int(nums[0])), pending_intent)

        elif pending_intent == "pay_bill":
            bill_obj = self.bank.bill_match(text.strip())
            if bill_obj is not None:
                self.awaiting_slot = None
                return DialogResult(self._propose_bill(bill_obj), pending_intent)

        elif pending_intent == "transfer":
            saved = dict(self.awaiting_slot)
            nums = re.findall(r"\d+(?:[.,]\d+)?", text.replace(" ", ""))
            if not saved.get("amount_pln") and nums:
                saved["amount_pln"] = float(nums[0].replace(",", "."))
            if not saved.get("recipient"):
                cleaned_rec = re.sub(r"\d+(?:[.,]\d+)?\s*(zł|złotych|pln)?", "", text, flags=re.I).strip(" ,.")
                if cleaned_rec and len(cleaned_rec.split()) <= 3:
                    saved["recipient"] = cleaned_rec.title()
            if saved.get("amount_pln") and saved.get("recipient"):
                self.awaiting_slot = None
                return DialogResult(
                    self._propose_transfer(float(saved["amount_pln"]), str(saved["recipient"])),
                    pending_intent,
                )

        return None

    def _remember_user_facts(self, text: str) -> None:
        phrase = _fold_polish(text)
        match = re.search(r"\b(?:mam na imie|nazywam sie|jestem)\s+([a-z]{2,30})\b", phrase)
        if match:
            candidate = match.group(1)
            if candidate not in {"klientem", "zadowolony", "zadowolona", "ciekawy", "ciekawa"}:
                self.user_facts["name"] = candidate.capitalize()

    def _handle_nlu(self, nlu: Nlu, text: str, state: dict, cards: list[dict]) -> str:
        intent = nlu.intent

        # Nowa konkretna intencja unieważnia poprzednią niepotwierdzoną operację
        if intent not in ("confirm", "deny", "repeat", "unknown", "gratitude"):
            self.pending_op = None
            self.bank.cancel()

        # --- Intencje konwersacyjne i wiedza ---
        if intent == "out_of_scope":
            return responses.out_of_scope()

        if intent == "greeting":
            name = self.user_facts.get("name")
            return f"Dzień dobry{', ' + name if name else ''}! W czym mogę Ci pomóc?"

        if intent == "gratitude":
            return "Proszę bardzo! Czy mogę jeszcze w czymś pomóc?"

        if intent == "goodbye":
            return "Do widzenia! Miłego dnia."

        if intent == "help":
            return (
                "Mogę sprawdzić saldo, ostatnie transakcje, status kart oraz rachunki do zapłaty. "
                "Mogę też zablokować lub odblokować kartę, zmienić limit w bankomacie, opłacić rachunek "
                "albo odpowiedzieć na pytania o usługi banku."
            )

        if intent == "faq":
            answer = responses.answer_faq(nlu.topic, text)
            if nlu.topic == "card_issues" and cards:
                statuses = " ".join(
                    f"{_card_forms(c)[0].split(' kończąca')[0].capitalize()} jest "
                    f"{'zablokowana' if c['status'] == 'BLOCKED' else 'aktywna'}."
                    for c in cards
                )
                answer = f"{answer} {statuses}"
            return answer

        if intent in ("general_banking", "smalltalk"):
            return self._generate_conversational_reply(text, intent)

        # --- Operacje odczytu na koncie ---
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
            limit_val = state.get("atm_limit", 1000)
            return f"Twój obecny dzienny limit wypłat z bankomatu wynosi {grosze_to_words(_grosze(limit_val))}."

        if intent == "get_card_status":
            if not cards:
                return "Na tym koncie nie widzę przypisanych żadnych kart."
            parts = []
            for c in cards:
                nom, _, _ = _card_forms(c)
                status_pl = "zablokowana" if c["status"] == "BLOCKED" else "aktywna"
                parts.append(f"{nom} jest {status_pl}")
            return "Masz następujące karty: " + ", ".join(parts) + "."

        if intent == "get_bills":
            unpaid = self.bank.domain.get_unpaid_bills(self.bank.customer.customer_id)
            if not unpaid:
                return "Nie masz obecnie żadnych nieopłaconych rachunków."
            items = [
                f"rachunek za {b.recipient} na kwotę {grosze_to_words(b.amount)}"
                for b in unpaid
            ]
            return "Masz do opłacenia: " + ", ".join(items) + ". Czy któryś z nich opłacić?"

        # --- Operacje modyfikujące stan (dwufazowe: propose -> confirm) ---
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
            if not amount or int(amount) <= 0:
                self.awaiting_slot = {"intent": "change_atm_limit"}
                return "Na jaką kwotę w złotych mam ustawić nowy dzienny limit w bankomacie?"
            return self._propose_limit(int(amount))

        if intent == "pay_bill":
            bill_obj = self.bank.bill_match(nlu.slots.get("bill"))
            if bill_obj is None:
                unpaid = self.bank.domain.get_unpaid_bills(self.bank.customer.customer_id)
                if not unpaid:
                    return "Wszystkie Twoje rachunki są już opłacone."
                self.awaiting_slot = {"intent": "pay_bill"}
                names = ", ".join(b.recipient for b in unpaid)
                return f"Który rachunek mam opłacić? Do zapłaty masz rachunki: {names}."
            return self._propose_bill(bill_obj)

        if intent == "transfer":
            amount = nlu.slots.get("amount_pln")
            recipient = nlu.slots.get("recipient")
            if not amount or float(amount) <= 0:
                self.awaiting_slot = {"intent": "transfer", "recipient": recipient}
                return "Jaką kwotę w złotych mam przelać?"
            if not recipient:
                self.awaiting_slot = {"intent": "transfer", "amount_pln": float(amount)}
                return "Komu lub na jaki rachunek mam wysłać przelew?"
            return self._propose_transfer(float(amount), str(recipient))

        # --- Zarządzanie dialogiem ---
        if intent == "confirm":
            if self.pending_op:
                op, self.pending_op = self.pending_op, None
                return self._execute(op, state)
            return "Nie mam obecnie żadnej operacji oczekującej na potwierdzenie."

        if intent == "deny":
            if self.pending_op:
                self.pending_op = None
                self.bank.cancel()
                return "Dobrze, anulowałam tę operację. W czym jeszcze mogę pomóc?"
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

        if intent in ("answer_from_context", "smalltalk", "general_banking", "unknown"):
            return nlu.reply or _UNKNOWN_REPLY

    # ---- Swobodna odpowiedź LLM pod TTS ----

    def _generate_conversational_reply(self, user_utterance: str, intent: str) -> str:
        """Generuje inteligentną, naturalną odpowiedź głosową dla pytań ogólnych i smalltalku."""
        facts_note = ""
        if self.user_facts.get("name"):
            facts_note = f"\nImię rozmówcy to: {self.user_facts['name']}."

        system_prompt = (
            f"{responses.SPEECH_STYLE_PROMPT}\n"
            "Jesteś uprzejmym, rzeczowym i pomocnym asystentem głosowym banku (rodzaj żeński). "
            "Odpowiadaj naturalnie, inteligentnie i na temat. "
            "Jeśli użytkownik pyta o ogólne pojęcia bankowe (np. RRSO, karta kredytowa a debetowa, bezpieczeństwo), "
            "wyjaśnij je prostym, mówionym językiem w maksymalnie dwóch zdaniach. "
            "Jeśli to luźna rozmowa (smalltalk), odpowiedz życzliwie i z wyczuciem, a na końcu delikatnie "
            "nawiąż do tego, w czym bankowo możesz pomóc. "
            "NIGDY nie wymyślaj kwot salda, transakcji ani nie potwierdzaj wykonania żadnej operacji na koncie."
            f"{facts_note}"
        )

        messages: list[dict[str, str]] = [{"role": "system", "content": system_prompt}]
        # Dołączamy ostatnie 6 wiadomości dla zachowania ciągłości wątku
        for msg in self.history[-7:-1]:
            messages.append({"role": msg["role"], "content": msg["content"]})
        messages.append({"role": "user", "content": user_utterance})

        try:
            res = llm.chat(messages, max_tokens=160, temperature=0.4, json_mode=False)
            if res.text:
                return res.text.strip()
        except Exception:
            pass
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

    def _propose_bill(self, bill_obj: Any) -> str:
        bill = bill_obj.recipient
        amount = bill_obj.amount / 100
        self.pending_op = {
            "intent": "pay_bill",
            "bill": bill,
            "bill_id": bill_obj.bill_id,
            "amount": amount,
            "summary": f"opłacenie rachunku za {bill} na kwotę {grosze_to_words(_grosze(amount))}",
        }
        self.bank.propose(self.pending_op)
        return f"Czy potwierdzasz {self.pending_op['summary']}?"

    def _propose_transfer(self, amount_pln: float, recipient: str) -> str:
        words = grosze_to_words(_grosze(amount_pln))
        self.pending_op = {
            "intent": "transfer",
            "amount_pln": amount_pln,
            "recipient": recipient,
            "summary": f"przelew na kwotę {words} do odbiorcy {recipient}",
        }
        self.bank.propose(self.pending_op)
        return f"Czy potwierdzasz {self.pending_op['summary']}?"

    def _execute(self, op: dict, state: dict) -> str:
        previous_limit = state.get("atm_limit") if op.get("intent") == "change_atm_limit" else None

        # Obsługa przelewu wychodzącego bezpośrednio na modelu domenowym BankingService
        if op.get("intent") == "transfer":
            amount_grosze = _grosze(op["amount_pln"])
            recipient = op["recipient"]
            try:
                if not self.bank.account.has_sufficient_funds(amount_grosze):
                    return "Nie masz wystarczających środków na koncie, aby wykonać ten przelew."
                self.bank.account.withdraw(amount_grosze)
                self.bank.domain._create_transaction(
                    self.bank.account,
                    -amount_grosze,
                    f"Przelew do: {recipient}",
                    self.bank.domain.get_transactions(self.bank.account.account_id)[0].transaction_type.__class__.TRANSFER,
                )
                self.bank.cancel()
                new_bal_words = grosze_to_words(self.bank.domain.get_balance(self.bank.account.account_id))
                self.last_executed = dict(op)
                return f"Wykonano przelew na kwotę {grosze_to_words(amount_grosze)} do odbiorcy {recipient}. Twoje nowe saldo to {new_bal_words}."
            except (ValueError, KeyError) as exc:
                self.bank.cancel()
                return f"Przelew nie powiódł się: {exc}"

        try:
            result = self.bank.confirm()
        except (ValueError, KeyError) as exc:
            return f"Operacja nie powiodła się: {exc}"
        if result.get("status") == "executed":
            self.last_executed = {
                **op,
                **({"prev_limit_pln": previous_limit} if previous_limit is not None else {}),
            }
        return result["message"]

    def _build_undo(self, last_op: dict, state: dict) -> dict | None:
        intent = last_op["intent"]
        if intent == "block_card":
            key = last_op["card_key"]
            return {
                "intent": "unblock_card",
                "card_key": key,
                "card_id": self.bank.card_id(key),
                "summary": "odblokowanie karty",
            }
        if intent == "unblock_card":
            key = last_op["card_key"]
            return {
                "intent": "block_card",
                "card_key": key,
                "card_id": self.bank.card_id(key),
                "summary": "ponowna blokada karty",
            }
        if intent == "change_atm_limit" and "prev_limit_pln" in last_op:
            prev = last_op["prev_limit_pln"]
            return {
                "intent": "change_atm_limit",
                "new_limit_pln": prev,
                "summary": f"przywrócenie limitu {prev} złotych",
            }
        return None