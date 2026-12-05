"""Granice modeli domenowych: kwoty, limity, statusy i przejścia stanów."""

import pytest

from revoice.bank.model import (
    Account, AccountStatus, Bill, Card, CardStatus, CardType, LIMIT_RANGES, LimitType,
)


@pytest.mark.parametrize("amount", [0, -1, 1.5, True])
def test_account_rejects_invalid_amount_without_partial_change(amount):
    account = Account("a", balance=500)
    for method in ("deposit", "withdraw"):
        with pytest.raises(ValueError, match="positive integer"):
            getattr(account, method)(amount)
    assert account.get_balance() == 500 and not account.transactions


@pytest.mark.parametrize("status", [AccountStatus.BLOCKED, AccountStatus.CLOSED])
def test_inactive_account_rejects_deposit_and_withdrawal(status):
    account = Account("a", balance=500)
    account.status = status
    for method in ("deposit", "withdraw"):
        with pytest.raises(ValueError, match="not active"):
            getattr(account, method)(100)
    assert account.get_balance() == 500


@pytest.mark.parametrize("balance,amount,expected", [(100, 100, 0), (101, 100, 1)])
def test_withdraw_accepts_exact_balance_and_preserves_remainder(balance, amount, expected):
    account = Account("a", balance=balance)
    account.withdraw(amount)
    assert account.get_balance() == expected


@pytest.mark.parametrize("limit_type", list(LimitType))
def test_limit_accepts_exact_range_edges_and_rejects_values_outside(limit_type):
    low, high = LIMIT_RANGES[limit_type]
    card = Card("c", "1234", Account("a"), card_type=CardType.DEBET)
    for value in (low, high):
        card.set_limit(limit_type, value)
        assert card.get_limit(limit_type) == value
    for value in (low - 1, high + 1):
        previous = card.get_limit(limit_type)
        with pytest.raises(ValueError, match="Limit out of range"):
            card.set_limit(limit_type, value)
        assert card.get_limit(limit_type) == previous


def test_card_limit_rejects_non_positive_and_non_integer_values():
    card = Card("c", "1234", Account("a"), card_type=CardType.DEBET)
    original = card.get_limit(LimitType.ATM)
    for value in (0, -10, 10.5, True):
        with pytest.raises(ValueError, match="positive integer"):
            card.set_limit(LimitType.ATM, value)
        assert card.get_limit(LimitType.ATM) == original


def test_debit_card_cannot_have_credit_line_or_use_credit():
    with pytest.raises(ValueError, match="Debit card cannot have a credit limit"):
        Card("c", "1234", Account("a"), card_type=CardType.DEBET, credit_limit=1)
    card = Card("c", "1234", Account("a"), card_type=CardType.DEBET)
    with pytest.raises(ValueError, match="not a credit card"):
        card.use_credit(1)
    assert card.credit_used == 0


@pytest.mark.parametrize("amount,success", [(100, True), (101, False)])
def test_credit_card_capacity_exact_boundary(amount, success):
    card = Card("c", "1234", Account("a"), card_type=CardType.CREDIT, credit_limit=100)
    assert card.has_sufficient_credit(amount) is success
    if success:
        card.use_credit(amount)
        assert card.get_available_credit() == 0
    else:
        with pytest.raises(ValueError, match="Credit limit exceeded"):
            card.use_credit(amount)
        assert card.get_available_credit() == 100


@pytest.mark.parametrize("status,action,error", [
    (CardStatus.EXPIRED, "block", "Expired card cannot be blocked"),
    (CardStatus.EXPIRED, "unblock", "Expired card cannot be unblocked"),
])
def test_card_rejects_invalid_status_transition(status, action, error):
    card = Card("c", "1234", Account("a"), card_type=CardType.DEBET)
    card.status = status
    with pytest.raises(ValueError, match=error):
        getattr(card, action)()
    assert card.status == status


def test_bill_cannot_be_marked_paid_twice():
    bill = Bill("b", "customer", "recipient", 100, "2026-12-01")
    bill.mark_as_paid()
    with pytest.raises(ValueError, match="Bill already paid"):
        bill.mark_as_paid()
    assert bill.is_paid()
