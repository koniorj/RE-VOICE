"""Polityka propose/confirm/cancel i autoryzacja PIN-em."""

import pytest

from revoice.bank.demo import DEMO_CUSTOMER_ID, create_demo_bank
from revoice.bank.model import CardStatus, LimitType
from revoice.dialog.operations import CANCELLED, EXECUTED, FAILED, OperationManager


def _ops(read_only=False):
    bank = create_demo_bank()
    return bank, OperationManager(bank, DEMO_CUSTOMER_ID, read_only=read_only)


def _propose(ops, kind):
    targets = {
        "block_card": ("debit-4321", None),
        "unblock_card": ("debit-4321", None),
        "pay_bill": ("bill-001", {"card_id": "credit-8765"}),
        "pay_all_bills": ("ALL", {"card_id": "credit-8765"}),
        "set_limit": ("debit-4321", {"limit_type": "ATM", "amount": 200_000}),
    }
    target, payload = targets[kind]
    return ops.propose(kind, target, kind, "ask", "done", payload)


@pytest.mark.parametrize("kind", ["pay_bill", "pay_all_bills", "set_limit"])
def test_sensitive_operations_cannot_confirm_without_pin(kind):
    bank, ops = _ops()
    op = _propose(ops, kind)
    before = (
        bank.bills["bill-001"].is_paid(),
        bank.cards["credit-8765"].credit_used,
        bank.cards["debit-4321"].get_limit(LimitType.ATM),
    )
    assert op.needs_pin
    assert ops.confirm() is None
    assert ops.pending is op
    assert before == (
        bank.bills["bill-001"].is_paid(),
        bank.cards["credit-8765"].credit_used,
        bank.cards["debit-4321"].get_limit(LimitType.ATM),
    )


@pytest.mark.parametrize("kind", ["block_card", "unblock_card"])
def test_card_status_operations_do_not_require_pin(kind):
    _, ops = _ops()
    op = _propose(ops, kind)
    assert not op.needs_pin


@pytest.mark.parametrize("kind", ["pay_bill", "set_limit"])
def test_valid_pin_authorizes_sensitive_operation(kind):
    bank, ops = _ops()
    _propose(ops, kind)
    executed = ops.confirm(pin_verified=True)
    assert executed.status == EXECUTED
    if kind == "pay_bill":
        assert bank.bills["bill-001"].is_paid()
    else:
        assert bank.cards["debit-4321"].get_limit(LimitType.ATM) == 200_000


@pytest.mark.parametrize("kind", ["block_card", "pay_bill"])
def test_cancel_never_executes_any_operation_kind(kind):
    bank, ops = _ops()
    op = _propose(ops, kind)
    result = ops.cancel()
    assert result is op and result.status == CANCELLED
    assert ops.pending is None
    assert bank.cards["debit-4321"].is_active()
    assert not bank.bills["bill-001"].is_paid()
    assert bank.cards["credit-8765"].credit_used == 0


@pytest.mark.parametrize("ticks,still_pending", [(0, True), (2, True), (3, False)])
def test_pending_operation_ttl_expires_at_documented_turn_boundary(ticks, still_pending):
    _, ops = _ops()
    op = _propose(ops, "block_card")
    for _ in range(ticks):
        ops.tick()
    assert (ops.pending is op) is still_pending
    if not still_pending:
        assert op.status == CANCELLED


def test_new_proposal_cancels_old_one_and_resets_pin_attempts():
    _, ops = _ops()
    first = _propose(ops, "set_limit")
    ops.pin_failures = 2
    second = _propose(ops, "pay_bill")
    assert first.status == CANCELLED
    assert ops.pending is second and ops.pin_failures == 0


def test_invalid_operation_kind_does_not_cancel_valid_pending_operation():
    _, ops = _ops()
    original = _propose(ops, "block_card")
    with pytest.raises(ValueError):
        ops.propose("transfer", "x", "x", "ask", "done")
    assert ops.pending is original


def test_read_only_mode_rejects_pin_authorized_write_without_side_effects():
    bank, ops = _ops(read_only=True)
    _propose(ops, "pay_bill")
    result = ops.confirm(pin_verified=True)
    assert result.status == FAILED
    assert result.error == "err_readonly"
    assert not bank.bills["bill-001"].is_paid()
    assert bank.cards["credit-8765"].credit_used == 0


@pytest.mark.parametrize("kind", ["pay_bill", "set_limit"])
def test_failed_sensitive_operation_clears_pending_and_records_failure(kind):
    bank, ops = _ops()
    if kind == "pay_bill":
        bank.bills["bill-001"].mark_as_paid()
        expected = "err_bill_paid"
    else:
        bank.cards["debit-4321"].status = CardStatus.EXPIRED
        expected = "err_expired"
    _propose(ops, kind)
    result = ops.confirm(pin_verified=True)
    assert result.status == FAILED and result.error == expected
    assert ops.pending is None and ops.last is result
