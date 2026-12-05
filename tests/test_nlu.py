import json

import pytest

from revoice.config import ROOT
from revoice.clients.llm import extract_json
from revoice.dialog.nlu import INTENTS, build_messages, from_ground_truth, parse_nlu


def test_parse_valid_operation():
    nlu = parse_nlu({"intent": "set_limit", "topic": None, "slots": {"new_limit_pln": "2000", "limit_type": "atm", "x": 1}})
    assert nlu.intent == "set_limit"
    assert nlu.slots == {"new_limit_pln": 2000, "limit_type": "ATM"}


def test_old_atm_intents_are_aliases_of_limit_intents():
    nlu = parse_nlu({"intent": "change_atm_limit", "slots": {"new_limit_pln": "1500"}})
    assert nlu.intent == "set_limit" and nlu.slots == {"new_limit_pln": 1500, "limit_type": "ATM"}
    assert parse_nlu({"intent": "get_atm_limit"}).slots == {"limit_type": "ATM"}


def test_invalid_limit_type_is_dropped():
    assert "limit_type" not in parse_nlu({"intent": "get_limit", "slots": {"limit_type": "WEEKLY"}}).slots


def test_parse_faq_requires_known_topic():
    assert parse_nlu({"intent": "faq", "topic": "abroad"}).topic == "abroad"
    # nieznany temat nie wywala dialogu: LLM odpowiada z kontekstu
    assert parse_nlu({"intent": "faq", "topic": "weather"}).intent == "answer_from_context"


def test_parse_drops_topic_for_non_faq():
    assert parse_nlu({"intent": "get_balance", "topic": "abroad"}).topic is None


@pytest.mark.parametrize("bad", [{"intent": "transfer_money"}, {}])
def test_unknown_intent_falls_back_to_context_answer(bad):
    assert parse_nlu(bad).intent == "answer_from_context"


def test_parse_rejects_non_object_and_ignores_bad_slots():
    with pytest.raises(ValueError):
        parse_nlu("x")
    assert parse_nlu({"intent": "get_balance", "slots": "x"}).slots == {}


def test_extract_json_tolerates_fences_and_noise():
    assert extract_json('```json\n{"intent": "confirm"}\n```') == {"intent": "confirm"}
    assert extract_json('Oto wynik: {"a": 1} koniec') == {"a": 1}
    with pytest.raises(ValueError):
        extract_json("brak json")


def test_build_messages_includes_state():
    msgs = build_messages("Nie, anuluj to", pending_summary="Zablokowanie karty Visa ••4417")
    assert msgs[0]["role"] == "system" and msgs[1]["role"] == "user"
    assert "Zablokowanie karty Visa" in msgs[1]["content"]
    assert "Nie, anuluj to" in msgs[1]["content"]


def test_every_ground_truth_label_maps_to_a_known_intent():
    data = json.loads((ROOT / "data" / "ground_truth.json").read_text(encoding="utf-8"))
    assert len(data) == 14
    for item in data:
        intent, _topic = from_ground_truth(item["intent"])
        assert intent in INTENTS
