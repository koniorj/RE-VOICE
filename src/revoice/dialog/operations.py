"""Operacje dwufazowe na BankService: propose -> (tak) confirm / (nie) cancel.

BankService wykonuje operacje od razu, więc zabezpieczenie jest tutaj: dopóki klient nie
potwierdzi, nic nie dotyka banku. Po potwierdzeniu wywołujemy dokładnie jedną metodę banku
i opisujemy tylko to, co bank faktycznie zwrócił.
"""
from __future__ import annotations

from dataclasses import dataclass

PENDING, EXECUTED, CANCELLED, FAILED = "PENDING", "EXECUTED", "CANCELLED", "FAILED"
KINDS = ("block_card", "unblock_card", "pay_bill")
PENDING_TTL = 3  # tyle kolejnych tur bez odpowiedzi tak/nie, po czym propozycja wygasa

_ERRORS = {
    "Insufficient funds": "Brakuje środków na koncie.",
    "Bill already paid": "Ten rachunek jest już opłacony.",
    "Card is already blocked": "Stan karty już się zmienił.",
    "Expired card cannot be blocked": "Ta karta wygasła.",
    "Expired card cannot be unblocked": "Ta karta wygasła.",
    "Account is not active": "Konto nie jest aktywne.",
}


@dataclass
class Operation:
    kind: str
    target_id: str
    summary: str  # krótki opis dla LLM-a
    ask: str  # pytanie o potwierdzenie (do wypowiedzenia)
    done: str  # komunikat po wykonaniu (do wypowiedzenia)
    status: str = PENDING
    error: str | None = None
    turns_left: int = PENDING_TTL


class OperationManager:
    def __init__(self, bank, customer_id: str, read_only: bool = False) -> None:
        self.bank = bank
        self.customer_id = customer_id
        self.read_only = read_only
        self.pending: Operation | None = None
        self.last: Operation | None = None

    @property
    def account(self):
        accounts = [a for a in self.bank.customers[self.customer_id].get_accounts() if a.is_active()]
        return accounts[0] if accounts else None

    def propose(self, kind: str, target_id: str, summary: str, ask: str, done: str) -> Operation:
        if kind not in KINDS:
            raise ValueError(f"Nieznana operacja: {kind}")
        self.cancel()
        self.pending = Operation(kind, target_id, summary, ask, done)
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

    def confirm(self) -> Operation | None:
        op, self.pending = self.pending, None
        if op is None:
            return None
        if self.read_only:
            op.status, op.error = FAILED, "Tryb tylko do odczytu: niczego nie zmieniam w banku."
        else:
            try:
                self._execute(op)
                op.status = EXECUTED
            except ValueError as exc:
                op.status, op.error = FAILED, _ERRORS.get(str(exc), "Operacja się nie powiodła.")
        self.last = op
        return op

    def _execute(self, op: Operation) -> None:
        if op.kind == "block_card":
            self.bank.block_card(op.target_id)
        elif op.kind == "unblock_card":
            self.bank.unblock_card(op.target_id)
        elif op.kind == "pay_bill":
            account = self.account
            if account is None:
                raise ValueError("Account is not active")
            self.bank.pay_bill(account.account_id, op.target_id)

    def last_summary(self) -> str | None:
        return f"{self.last.summary} ({self.last.status})" if self.last else None
