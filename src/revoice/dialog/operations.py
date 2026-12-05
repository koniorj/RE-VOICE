"""Operacje dwufazowe na BankService: propose -> (tak) confirm / (nie) cancel.

BankService wykonuje operacje od razu, więc zabezpieczenie jest tutaj: dopóki klient nie
potwierdzi, nic nie dotyka banku. Po potwierdzeniu wywołujemy dokładnie jedną metodę banku
i opisujemy tylko to, co bank faktycznie zwrócił.
"""
from __future__ import annotations

from dataclasses import dataclass

from ..bank.model import LimitType

PENDING, EXECUTED, CANCELLED, FAILED = "PENDING", "EXECUTED", "CANCELLED", "FAILED"
KINDS = ("block_card", "unblock_card", "pay_bill", "pay_all_bills", "set_limit")
PIN_KINDS = frozenset({"pay_bill", "pay_all_bills", "set_limit"})  # operacje wymagające PIN-u
MAX_PIN_ATTEMPTS = 3
PENDING_TTL = 3  # tyle kolejnych tur bez odpowiedzi tak/nie, po czym propozycja wygasa

# Wyjątki banku -> klucze komunikatów w dialog/i18n.py (tłumaczone na język rozmowy).
_ERRORS = {
    "Insufficient funds": "err_funds",
    "Bill already paid": "err_bill_paid",
    "Card is already blocked": "err_state",
    "Expired card cannot be blocked": "err_expired",
    "Expired card cannot be unblocked": "err_expired",
    "Expired card limit cannot be changed": "err_expired",
    "Limit out of range": "err_range",
    "Account is not active": "err_account",
}


@dataclass
class Operation:
    kind: str
    target_id: str
    summary: str  # krótki opis dla LLM-a
    ask: str  # pytanie o potwierdzenie (do wypowiedzenia)
    done: str  # komunikat po wykonaniu (do wypowiedzenia)
    status: str = PENDING
    error: str | None = None  # klucz komunikatu z i18n
    turns_left: int = PENDING_TTL
    payload: dict | None = None  # np. {"limit_type": "ATM", "amount": 200000}
    previous: int | None = None  # poprzedni limit (grosze), pozwala cofnąć zmianę

    @property
    def needs_pin(self) -> bool:
        return self.kind in PIN_KINDS


class OperationManager:
    def __init__(self, bank, customer_id: str, read_only: bool = False) -> None:
        self.bank = bank
        self.customer_id = customer_id
        self.read_only = read_only
        self.pending: Operation | None = None
        self.last: Operation | None = None
        self.pin_failures = 0

    @property
    def account(self):
        accounts = [a for a in self.bank.customers[self.customer_id].get_accounts() if a.is_active()]
        return accounts[0] if accounts else None

    def propose(self, kind: str, target_id: str, summary: str, ask: str, done: str, payload: dict | None = None) -> Operation:
        if kind not in KINDS:
            raise ValueError(f"Nieznana operacja: {kind}")
        self.cancel()
        self.pin_failures = 0
        self.pending = Operation(kind, target_id, summary, ask, done, payload=payload)
        return self.pending

    def cancel(self) -> Operation | None:
        op, self.pending = self.pending, None
        if op:
            op.status = CANCELLED
            self.last = op
        return op

    def tick(self) -> None:
        """Wywoływane na początku każdej tury: stara propozycja wygasa."""
        if self.pending:
            self.pending.turns_left -= 1
            if self.pending.turns_left <= 0:
                self.cancel()

    def confirm(self, pin_verified: bool = False) -> Operation | None:
        """Wykonuje oczekującą operację. Operacje z PIN-em (PIN_KINDS) wymagają pin_verified=True."""
        if self.pending is not None and self.pending.needs_pin and not pin_verified:
            return None
        op, self.pending = self.pending, None
        if op is None:
            return None
        if self.read_only:
            op.status, op.error = FAILED, "err_readonly"
        else:
            try:
                self._execute(op)
                op.status = EXECUTED
            except ValueError as exc:
                op.status, op.error = FAILED, _ERRORS.get(str(exc), "err_generic")
        self.last = op
        return op

    def _execute(self, op: Operation) -> None:
        if op.kind == "block_card":
            self.bank.block_card(op.target_id)
        elif op.kind == "unblock_card":
            self.bank.unblock_card(op.target_id)
        elif op.kind == "pay_bill":
            card_id = (op.payload or {}).get("card_id")
            if card_id:
                self.bank.pay_bill_with_card(card_id, op.target_id)
            else:
                account = self.account
                if account is None:
                    raise ValueError("Account is not active")
                self.bank.pay_bill(account.account_id, op.target_id)
        elif op.kind == "pay_all_bills":
            card_id = (op.payload or {}).get("card_id")
            if card_id:
                self.bank.pay_all_bills_with_card(card_id, self.customer_id)
            else:
                account = self.account
                if account is None:
                    raise ValueError("Account is not active")
                self.bank.pay_all_bills(account.account_id, self.customer_id)
        elif op.kind == "set_limit":
            limit_type = LimitType(op.payload["limit_type"])
            op.previous = self.bank.get_card_limits(op.target_id)[limit_type]
            self.bank.set_card_limit(op.target_id, limit_type, op.payload["amount"])

    def last_summary(self) -> str | None:
        return f"{self.last.summary} ({self.last.status})" if self.last else None
