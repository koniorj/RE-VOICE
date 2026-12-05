import json

import pytest

from revoice.config import ROOT
from revoice.clients.llm import extract_json
from revoice.dialog.nlu import INTENTS, build_messages, from_ground_truth, parse_nlu


def test_parse_valid_operation():
    nlu = parse_nlu({"intent": "change_atm_limit", "topic": None, "slots": {"new_limit_pln": "2000", "x": 1}})
    assert nlu.intent == "change_atm_limit"
    assert nlu.slots == {"new_limit_pln": 2000}


def test_parse_faq_requires_known_topic():
    assert parse_nlu({"intent": "faq", "topic": "abroad"}).topic == "abroad"
    with pytest.raises(ValueError):
        parse_nlu({"intent": "faq", "topic": "weather"})


def test_parse_drops_topic_for_non_faq():
    assert parse_nlu({"intent": "get_balance", "topic": "abroad"}).topic is None


@pytest.mark.parametrize("bad", [{"intent": "transfer_money"}, {}, {"intent": "get_balance", "slots": "x"}])
def test_parse_rejects_bad_shape(bad):
    with pytest.raises(ValueError):
        parse_nlu(bad)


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
