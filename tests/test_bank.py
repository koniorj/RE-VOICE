import pytest

from revoice.bank.model import BankError, CardStatus, OpKind, OpStatus, format_pln
from revoice.bank.service import UNDO_KIND, MockBank


def test_format_pln():
    assert format_pln(482_050) == "4 820,50 zł"
    assert format_pln(5) == "0,05 zł"
    assert format_pln(-18_740) == "-187,40 zł"


def test_reads_return_seed_state():
    bank = MockBank()
    assert bank.get_balance() == 482_050
    assert bank.get_atm_limit() == 1000
    assert bank.get_card().status is CardStatus.ACTIVE
    assert len(bank.get_transactions(3)) == 3


def test_propose_does_not_change_state():
    bank = MockBank()
    op = bank.propose(OpKind.BLOCK_CARD)
    assert op.status is OpStatus.PENDING
    assert bank.get_card().status is CardStatus.ACTIVE
    assert bank.pending_operation() is op


def test_confirm_executes_block():
    bank = MockBank()
    bank.propose(OpKind.BLOCK_CARD)
    op = bank.confirm()
    assert op.status is OpStatus.EXECUTED
    assert bank.get_card().status is CardStatus.BLOCKED
    assert bank.pending_operation() is None


def test_task_scenario_cancel_pending_leaves_card_active():
    """Scenariusz z zadania: blokada karty, potem anulowanie. Karta ma zostać aktywna."""
    bank = MockBank()
    bank.get_balance()
    op = bank.propose(OpKind.BLOCK_CARD)
    cancelled = bank.cancel()
    assert cancelled.id == op.id
    assert cancelled.status is OpStatus.CANCELLED
    assert bank.get_card().status is CardStatus.ACTIVE
    assert bank.snapshot()["pending"] is None
    assert bank.last_operation().status is OpStatus.CANCELLED


def test_cancel_after_execution_is_refused_and_undo_is_a_new_operation():
    bank = MockBank()
    op = bank.propose(OpKind.BLOCK_CARD)
    bank.confirm()
    with pytest.raises(BankError) as exc:
        bank.cancel(op.id)
    assert exc.value.code == "already_executed"
    assert bank.get_card().status is CardStatus.BLOCKED

    undo = bank.propose(UNDO_KIND[op.kind])
    bank.confirm(undo.id)
    assert bank.get_card().status is CardStatus.ACTIVE


def test_block_already_blocked_is_refused():
    bank = MockBank()
    bank.propose(OpKind.BLOCK_CARD)
    bank.confirm()
    with pytest.raises(BankError) as exc:
        bank.propose(OpKind.BLOCK_CARD)
    assert exc.value.code == "card_already_blocked"


def test_unblock_active_card_is_refused():
    with pytest.raises(BankError) as exc:
        MockBank().propose(OpKind.UNBLOCK_CARD)
    assert exc.value.code == "card_not_blocked"


def test_new_proposal_supersedes_pending():
    bank = MockBank()
    first = bank.propose(OpKind.BLOCK_CARD)
    second = bank.propose(OpKind.CHANGE_ATM_LIMIT, new_limit_pln=2000)
    assert first.status is OpStatus.CANCELLED
    assert bank.pending_operation() is second


def test_invalid_proposal_keeps_existing_pending():
    bank = MockBank()
    first = bank.propose(OpKind.BLOCK_CARD)
    with pytest.raises(BankError):
        bank.propose(OpKind.CHANGE_ATM_LIMIT, new_limit_pln=999_999)
    assert first.status is OpStatus.PENDING
    assert bank.pending_operation() is first


def test_pay_bill_success():
    bank = MockBank()
    bank.propose(OpKind.PAY_BILL, bill="prądu")
    op = bank.confirm()
    assert op.status is OpStatus.EXECUTED
    assert bank.get_balance() == 482_050 - 18_740
    assert [b.id for b in bank.list_bills()] == ["b-2"]
    assert bank.get_transactions(1)[0].amount_grosze == -18_740


def test_pay_bill_without_name_is_ambiguous_when_two_unpaid():
    with pytest.raises(BankError) as exc:
        MockBank().propose(OpKind.PAY_BILL)
    assert exc.value.code == "bill_ambiguous"


def test_pay_bill_insufficient_funds_fails_without_changes():
    bank = MockBank(balance_grosze=1_000)
    bank.propose(OpKind.PAY_BILL, bill_id="b-1")
    op = bank.confirm()
    assert op.status is OpStatus.FAILED
    assert op.error_code == "insufficient_funds"
    assert bank.get_balance() == 1_000
    assert len(bank.list_bills()) == 2


@pytest.mark.parametrize("value", [50, 6000, "abc", None, 1000])
def test_atm_limit_validation_rejects_bad_values(value):
    with pytest.raises(BankError):
        MockBank().propose(OpKind.CHANGE_ATM_LIMIT, new_limit_pln=value)


def test_atm_limit_change_executes():
    bank = MockBank()
    bank.propose(OpKind.CHANGE_ATM_LIMIT, new_limit_pln=2000)
    bank.confirm()
    assert bank.get_atm_limit() == 2000


def test_fault_injection_fails_confirm_and_reads_without_changing_state():
    bank = MockBank()
    op = bank.propose(OpKind.BLOCK_CARD)
    bank.fault = True
    result = bank.confirm(op.id)
    assert result.status is OpStatus.FAILED
    assert result.error_code == "service_unavailable"
    with pytest.raises(BankError):
        bank.get_balance()
    bank.fault = False
    assert bank.get_card().status is CardStatus.ACTIVE
    with pytest.raises(BankError) as exc:
        bank.confirm(op.id)
    assert exc.value.code == "not_pending"


def test_confirm_and_cancel_without_pending_raise():
    bank = MockBank()
    for call in (bank.confirm, bank.cancel):
        with pytest.raises(BankError) as exc:
            call()
        assert exc.value.code == "no_pending_operation"


def test_card_lookup_by_last4_and_unknown_card():
    bank = MockBank()
    assert bank.get_card("4417").id == "card-1"
    with pytest.raises(BankError) as exc:
        bank.get_card("0000")
    assert exc.value.code == "card_not_found"


def test_unsupported_operation():
    with pytest.raises(BankError) as exc:
        MockBank().propose("wire_transfer")
    assert exc.value.code == "unsupported_operation"


def test_snapshot_and_log_record_lifecycle():
    bank = MockBank()
    bank.propose(OpKind.BLOCK_CARD)
    bank.cancel()
    snap = bank.snapshot()
    assert snap["balance"] == "4 820,50 zł"
    assert snap["cards"][0]["status"] == "ACTIVE"
    assert [e["event"] for e in snap["log"]] == ["propose", "cancelled"]
