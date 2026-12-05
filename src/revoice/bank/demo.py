"""Dane startowe demo zbudowane na klasach z model.py i service.py (bez zmian w tych plikach).

Domyślny klient: Ewa Kowalska, jedno konto z dwiema kartami, dwa nieopłacone rachunki.
Kwoty w groszach. Funkcja snapshot() robi z banku słownik do podglądu w panelu.
"""
from __future__ import annotations

from .model import Account, Bill, Card, Customer, Transaction, TransactionType
from .service import BankService

DEMO_CUSTOMER_ID = "c-001"
DEMO_ACCOUNT_ID = "acc-001"


def format_pln(grosze: int) -> str:
    sign = "-" if grosze < 0 else ""
    zl, gr = divmod(abs(grosze), 100)
    return f"{sign}{zl:,}".replace(",", " ") + f",{gr:02d} zł"


def create_demo_bank() -> BankService:
    bank = BankService()
    bank.add_customer(Customer(DEMO_CUSTOMER_ID, "Ewa", "Kowalska"))

    account = Account(DEMO_ACCOUNT_ID, balance=450_050)
    bank.add_account(DEMO_CUSTOMER_ID, account)

    bank.add_card(Card("debit-4321", "4321", account))
    bank.add_card(Card("credit-8765", "8765", account))

    # Historia sprzed startu demo: dopisujemy wpisy, saldo ustawione wyżej już je uwzględnia.
    for tx in (
        Transaction("t-001", 520_000, "Wynagrodzenie", TransactionType.DEPOSIT),
        Transaction("t-002", 12_450, "Sklep spożywczy", TransactionType.WITHDRAWAL),
    ):
        bank.transactions[tx.transaction_id] = tx
        account.add_transaction(tx)

    bank.add_bill(Bill("bill-001", DEMO_CUSTOMER_ID, "Tauron Energia", 18_900, "2026-12-15"))
    bank.add_bill(Bill("bill-002", DEMO_CUSTOMER_ID, "Orange Internet", 4_999, "2026-12-20"))
    bank.add_bill(Bill("bill-003", DEMO_CUSTOMER_ID, "Współdzielnia mieszkaniowa", 543_900, "2026-12-20"))
    return bank


def snapshot(bank: BankService, customer_id: str = DEMO_CUSTOMER_ID) -> dict:
    customer = bank.customers[customer_id]
    return {
        "customer": f"{customer.first_name} {customer.last_name}",
        "accounts": [
            {
                "id": a.account_id,
                "status": a.status.value,
                "balance": format_pln(a.get_balance()),
                "balance_grosze": a.get_balance(),
                "cards": [
                    {"id": c.card_id, "last4": c.get_last_four_digits(), "status": c.status.value}
                    for c in a.cards
                ],
            }
            for a in customer.get_accounts()
        ],
        "recent_transactions": [
            {**t.get_details(), "amount": format_pln(t.amount)}
            for t in reversed(customer.get_transactions()[-5:])
        ],
        "unpaid_bills": [
            {**b.get_details(), "amount": format_pln(b.amount)}
            for b in customer.get_bills()
            if not b.is_paid()
        ],
    }
