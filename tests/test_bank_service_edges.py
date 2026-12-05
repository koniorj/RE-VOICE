"""Walidacja i brak skutków ubocznych przy błędach BankService."""

import pytest

from revoice.bank.demo import DEMO_ACCOUNT_ID, DEMO_CUSTOMER_ID, create_demo_bank
from revoice.bank.model import (
    Account,
    AccountStatus,
    Bill,
    CardStatus,
    CardType,
    Customer,
    LimitType,
    TransactionType,
)


def test_unknown_resource_ids_fail_without_mutating_demo():
    bank = create_demo_bank()
    before_balance = bank.get_balance(DEMO_ACCOUNT_ID)
    for method, unknown_id in (
        ("get_balance", "missing-account"),
        ("get_transactions", "missing-account"),
        ("get_card_limits", "missing-card"),
    ):
        with pytest.raises(ValueError):
            getattr(bank, method)(unknown_id)
    assert bank.get_balance(DEMO_ACCOUNT_ID) == before_balance


@pytest.mark.parametrize("method,amount,expected_delta,transaction_type", [
    ("deposit", 1234, 1234, TransactionType.DEPOSIT),
    ("withdraw", 1234, -1234, TransactionType.WITHDRAWAL),
])
def test_cash_operations_update_balance_and_create_one_transaction(method, amount, expected_delta, transaction_type):
    bank = create_demo_bank()
    before = bank.get_balance(DEMO_ACCOUNT_ID)
    count = len(bank.get_transactions(DEMO_ACCOUNT_ID))
    tx = getattr(bank, method)(DEMO_ACCOUNT_ID, amount)
    assert bank.get_balance(DEMO_ACCOUNT_ID) == before + expected_delta
    assert len(bank.get_transactions(DEMO_ACCOUNT_ID)) == count + 1
    assert tx.transaction_type == transaction_type


@pytest.mark.parametrize("failure", ["blocked", "daily_limit", "no_funds"])
def test_failed_debit_card_payment_has_no_partial_effect(failure):
    bank = create_demo_bank()
    card = bank.cards["debit-4321"]
    account = card.account
    before_balance = account.get_balance()
    before_count = len(account.transactions)
    if failure == "blocked":
        card.status = CardStatus.BLOCKED
        expected = "not active"
    elif failure == "daily_limit":
        card.set_limit(LimitType.CARD, 10_000)
        expected = "Daily limit exceeded"
    else:
        account.balance = 100
        before_balance = 100
        expected = "Insufficient funds"

    with pytest.raises(ValueError, match=expected):
        bank.card_payment(card.card_id, 18_900, "purchase")
    assert account.get_balance() == before_balance
    assert len(account.transactions) == before_count


def test_credit_card_payment_uses_credit_and_records_card_id():
    bank = create_demo_bank()
    card = bank.cards["credit-8765"]
    account_balance = card.account.get_balance()
    count = len(card.account.transactions)
    tx = bank.card_payment(card.card_id, 20_000, "purchase")
    assert card.credit_used == 20_000
    assert card.account.get_balance() == account_balance
    assert tx.card_id == card.card_id and tx.transaction_type == TransactionType.WITHDRAWAL
    assert len(card.account.transactions) == count + 1


@pytest.mark.parametrize("case,expected", [
    ("same_account", "same account"),
    ("currency", "currencies do not match"),
    ("inactive_destination", "must be active"),
    ("insufficient_funds", "Insufficient funds"),
    ("zero_amount", "positive integer"),
])
def test_transfer_rejections_leave_both_accounts_unchanged(case, expected):
    bank = create_demo_bank()
    source = bank.accounts[DEMO_ACCOUNT_ID]
    customer = bank.customers[DEMO_CUSTOMER_ID]
    other = Account("other", balance=100, currency="PLN")
    bank.add_account(DEMO_CUSTOMER_ID, other)

    if case == "same_account":
        destination_id = source.account_id
    else:
        destination_id = other.account_id
    if case == "currency":
        other.currency = "EUR"
    elif case == "inactive_destination":
        other.status = AccountStatus.CLOSED
    elif case == "insufficient_funds":
        source.balance = 10
    amount = 0 if case == "zero_amount" else (1000 if case == "insufficient_funds" else 100)
    before = (source.get_balance(), other.get_balance(), len(source.transactions), len(other.transactions))

    with pytest.raises(ValueError, match=expected):
        bank.transfer(source.account_id, destination_id, amount)
    assert (source.get_balance(), other.get_balance(), len(source.transactions), len(other.transactions)) == before
    assert customer.get_accounts() == [source, other]


def test_bill_payment_rejects_unknown_or_already_paid_bill_without_debit():
    bank = create_demo_bank()
    account = bank.accounts[DEMO_ACCOUNT_ID]
    before = account.get_balance()
    with pytest.raises(ValueError, match="Bill not found"):
        bank.pay_bill(account.account_id, "missing")
    assert account.get_balance() == before

    bill = bank.bills["bill-001"]
    bill.mark_as_paid()
    with pytest.raises(ValueError, match="Bill already paid"):
        bank.pay_bill(account.account_id, bill.bill_id)
    assert account.get_balance() == before


def test_card_payment_for_another_customers_bill_is_rejected():
    bank = create_demo_bank()
    bank.add_customer(Customer("other-customer", "Other", "Person", pin="1234"))
    bank.add_bill(Bill("other-bill", "other-customer", "Other bill", 100, "2026-12-01"))
    card = bank.cards["debit-4321"]
    before = card.account.get_balance()
    with pytest.raises(ValueError, match="does not belong"):
        bank.pay_bill_with_card(card.card_id, "other-bill")
    assert card.account.get_balance() == before
