"""Dane startowe demo zbudowane na klasach z model.py i service.py (bez zmian w tych plikach).

Domyślny klient: Ewa Kowalska, jedno konto z dwiema kartami, dwa nieopłacone rachunki.
Kwoty w groszach. Funkcja snapshot() robi z banku słownik do podglądu w panelu.
"""
from __future__ import annotations

from .model import Account, Bill, Card, Customer, LimitType, Transaction, TransactionType, CardType
from .service import BankService

DEMO_CUSTOMER_ID = "4502001984"
DEMO_ACCOUNT_ID = "61 1090 1014 0000 0712 1981 2874"


def format_pln(grosze: int) -> str:
    sign = "-" if grosze < 0 else ""
    zl, gr = divmod(abs(grosze), 100)
    return f"{sign}{zl:,}".replace(",", " ") + f",{gr:02d} zł"


def create_demo_bank() -> BankService:
    bank = BankService()
    bank.add_customer(Customer(DEMO_CUSTOMER_ID, "Ewa", "Kowalska"))

    account = Account(DEMO_ACCOUNT_ID, balance=450_050)
    bank.add_account(DEMO_CUSTOMER_ID, account)

    bank.add_card(Card("debit-4321","4321", account, CardType.DEBET))
    bank.add_card(Card("credit-8765", "8765", account, CardType.CREDIT, credit_limit=1_000_000))
    bank.add_card(Card("debit-4321", "4321", account, card_type=CardType.DEBET))
    bank.add_card(Card("credit-8765", "8765", account, card_type=CardType.CREDIT, credit_limit=1_000_000))

    # Historia sprzed startu demo: dopisujemy wpisy, saldo ustawione wyżej już je uwzględnia.
    for tx in (
        Transaction("t-c01", 8_900, "Kawiarnia", TransactionType.WITHDRAWAL, card_id="debit-4321"),
        Transaction("t-c02", 23_490, "Stacja paliw", TransactionType.WITHDRAWAL, card_id="debit-4321"),
        Transaction("t-c03", 45_000, "Wypłata z bankomatu", TransactionType.WITHDRAWAL, card_id="debit-4321"),
        Transaction("t-c04", 129_900, "Sklep RTV", TransactionType.WITHDRAWAL, card_id="credit-8765"),
        Transaction("t-c05", 5_990, "Księgarnia internetowa", TransactionType.WITHDRAWAL, card_id="credit-8765"),
        Transaction("t-001", 520_000, "Wynagrodzenie", TransactionType.DEPOSIT),
        Transaction("t-002", 12_450, "Sklep spożywczy", TransactionType.WITHDRAWAL),
    ):
        bank.transactions[tx.transaction_id] = tx
        account.add_transaction(tx)

    bank.add_bill(Bill("bill-001", DEMO_CUSTOMER_ID, "Tauron Energia", 18_900, "2026-12-15"))
    bank.add_bill(Bill("bill-002", DEMO_CUSTOMER_ID, "Orange Internet", 4_999, "2026-12-20"))
    bank.add_bill(Bill("bill-003", DEMO_CUSTOMER_ID, "Współdzielnia mieszkaniowa", 543_900, "2026-12-20"))
    return bank


LIMIT_LABELS = {
    LimitType.ATM: "Wypłaty z bankomatu",
    LimitType.CARD: "Płatności kartą",
    LimitType.ONLINE: "Płatności internetowe",
}
CARD_NAMES = {"debit": "Karta debetowa", "credit": "Karta kredytowa"}


def _signed(tx) -> int:
    """Kwota ze znakiem: wpłata dodatnia, pozostałe operacje ujemne."""
    return abs(tx.amount) if tx.transaction_type is TransactionType.DEPOSIT else -abs(tx.amount)


def _card_view(bank: BankService, card) -> dict:
    return {
        "id": card.card_id,
        "type": card.card_type.value,
        "name": card.card_type.label,
        "last4": card.get_last_four_digits(),
        "status": card.status.value,
        "credit_limit": format_pln(card.credit_limit),
        "credit_used": format_pln(card.credit_used),
        "available_credit": format_pln(card.get_available_credit()),
        "limits": [
            {"type": t.value, "label": LIMIT_LABELS[t], "amount": format_pln(v), "amount_grosze": v}
            for t, v in card.get_limits().items()
        ],
        "transactions": [
            {"description": t.description, "amount": format_pln(_signed(t)), "amount_grosze": _signed(t)}
            for t in reversed(bank.get_card_transactions(card.card_id)[-5:])
        ],
    }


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
                "cards": [_card_view(bank, c) for c in a.cards],
            }
            for a in customer.get_accounts()
        ],
        "recent_transactions": [
            {**t.get_details(), "amount": format_pln(t.amount)}
            for t in reversed(customer.get_transactions()[-5:])
        ],
        "unpaid_bills": [
            {**b.get_details(), "amount": format_pln(b.amount), "amount_grosze": b.amount}
            for b in customer.get_bills()
            if not b.is_paid()
        ],
    }
