import pytest

from revoice.bank.demo import DEMO_ACCOUNT_ID, DEMO_CUSTOMER_ID, create_demo_bank, format_pln, snapshot
from revoice.dialog.operations import CANCELLED, EXECUTED, FAILED, OperationManager


def test_format_pln():
    assert format_pln(450_050) == "4 500,50 zł"
    assert format_pln(5) == "0,05 zł"
    assert format_pln(-18_740) == "-187,40 zł"


def test_demo_bank_seed():
    bank = create_demo_bank()
    customer = bank.customers[DEMO_CUSTOMER_ID]
    assert bank.get_balance(DEMO_ACCOUNT_ID) == 450_050
    assert {c.get_last_four_digits() for c in customer.get_cards()} == {"4321", "8765"}
    assert len(customer.get_transactions()) == 7  # 2 na koncie + 5 kartowych
    assert len(bank.get_unpaid_bills(DEMO_CUSTOMER_ID)) == 3
    assert snapshot(bank)["accounts"][0]["balance"] == "4 500,50 zł"


def _ops(read_only=False):
    bank = create_demo_bank()
    return bank, OperationManager(bank, DEMO_CUSTOMER_ID, read_only)


def test_propose_does_not_touch_bank():
    bank, ops = _ops()
    ops.propose("block_card", "debit-4321", "s", "ask", "done")
    assert not bank.cards["debit-4321"].is_blocked()


def test_confirm_blocks_card():
    bank, ops = _ops()
    ops.propose("block_card", "debit-4321", "s", "ask", "done")
    assert ops.confirm().status == EXECUTED
    assert bank.cards["debit-4321"].is_blocked()
    assert ops.pending is None


def test_cancel_leaves_card_active():
    bank, ops = _ops()
    ops.propose("block_card", "debit-4321", "s", "ask", "done")
    assert ops.cancel().status == CANCELLED
    assert bank.cards["debit-4321"].is_active()


def test_pay_bill_changes_balance_and_history():
    bank, ops = _ops()
    ops.propose("pay_bill", "bill-001", "s", "ask", "done")
    assert ops.confirm() is None and ops.pending is not None  # bez PIN-u nic się nie dzieje
    assert ops.confirm(pin_verified=True).status == EXECUTED
    assert bank.get_balance(DEMO_ACCOUNT_ID) == 450_050 - 18_900
    assert bank.bills["bill-001"].is_paid()
    assert len(bank.customers[DEMO_CUSTOMER_ID].get_transactions()) == 8


def test_failed_operation_reports_polish_error():
    bank, ops = _ops()
    bank.bills["bill-001"].mark_as_paid()
    ops.propose("pay_bill", "bill-001", "s", "ask", "done")
    op = ops.confirm(pin_verified=True)
    assert op.status == FAILED and op.error == "err_bill_paid"


def test_read_only_never_changes_bank():
    bank, ops = _ops(read_only=True)
    ops.propose("block_card", "debit-4321", "s", "ask", "done")
    assert ops.confirm().status == FAILED
    assert bank.cards["debit-4321"].is_active()


def test_pending_expires():
    _, ops = _ops()
    ops.propose("block_card", "debit-4321", "s", "ask", "done")
    for _ in range(3):
        ops.tick()
    assert ops.pending is None


def test_unknown_kind_rejected():
    _, ops = _ops()
    with pytest.raises(ValueError):
        ops.propose("transfer", "x", "s", "a", "d")
