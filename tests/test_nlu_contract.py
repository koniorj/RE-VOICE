"""Walidacja wariantów JSON i pól slotów zwracanych przez NLU."""

import pytest

from revoice.dialog.nlu import FAQ_TOPICS, Nlu, build_messages, parse_nlu


@pytest.mark.parametrize("value,expected", [
    ("atm", "ATM"), ("card", "CARD"), ("online", "ONLINE"),
])
def test_limit_type_is_normalized_to_supported_enum(value, expected):
    result = parse_nlu({"intent": "get_limit", "slots": {"limit_type": value}})
    assert result.slots == {"limit_type": expected}


@pytest.mark.parametrize("value", [None, "weekly", 42])
def test_invalid_limit_type_is_removed(value):
    result = parse_nlu({"intent": "set_limit", "slots": {"limit_type": value}})
    assert "limit_type" not in result.slots


@pytest.mark.parametrize("key,value,expected", [
    ("new_limit_pln", "2000", 2000),
    ("new_limit_pln", "-50 PLN", -50),
    ("n", "3 bills", 3),
])
def test_integer_slots_accept_numeric_text_and_numbers(key, value, expected):
    result = parse_nlu({"intent": "set_limit", "slots": {key: value}})
    assert result.slots[key] == expected


def test_text_slots_are_trimmed():
    result = parse_nlu({"intent": "pay_bill", "slots": {
        "card": "  debit  ", "recipient": "  Tauron Energia  ", "bill": " bill-001 ",
    }})
    assert result.slots == {"card": "debit", "recipient": "Tauron Energia", "bill": "bill-001"}


@pytest.mark.parametrize("topic", sorted(FAQ_TOPICS))
def test_every_supported_faq_topic_is_preserved(topic):
    result = parse_nlu({"intent": "faq", "topic": topic})
    assert result.intent == "faq" and result.topic == topic


def test_empty_or_malformed_slot_payloads_become_empty_slots():
    for slots in (None, [], "not-an-object", 1):
        assert parse_nlu({"intent": "pay_bill", "slots": slots}).slots == {}


def test_unknown_slot_keys_are_not_forwarded_to_dialog():
    result = parse_nlu({
        "intent": "pay_bill",
        "slots": {"bill": "Tauron", "pin": "1234", "account_id": "secret", "amount_pln": 10},
    })
    assert result.slots == {"bill": "Tauron", "amount_pln": 10.0}


def test_reply_is_trimmed_and_empty_reply_is_none():
    assert parse_nlu({"intent": "greeting", "reply": "  Cześć!  "}).reply == "Cześć!"
    assert parse_nlu({"intent": "greeting", "reply": "  "}).reply is None


def test_message_builder_truncates_history_to_last_twelve_turns():
    history = [
        {"role": role, "content": f"message-{index}"}
        for index in range(30)
        for role in ("user", "assistant")
    ]
    message = build_messages("latest", history=history)[1]["content"]
    assert "message-17" not in message
    assert "message-18" in message and "message-29" in message
    assert message.count("Klient:") == 12
    assert message.count("Asystent:") == 12


def test_message_builder_does_not_mutate_supplied_history_or_state():
    history = [{"role": "user", "content": "old"}]
    state = {"user": "Owner", "conversation_user_name": "Guest", "balance": 12.5}
    build_messages("hello", history=history, state=state)
    assert history == [{"role": "user", "content": "old"}]
    assert state == {"user": "Owner", "conversation_user_name": "Guest", "balance": 12.5}
