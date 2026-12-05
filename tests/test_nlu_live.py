"""Ewaluacja prawdziwego LLM na transkryptach ground truth.

Uruchamiaj jawnie: PowerShell `$env:RUN_LLM_EVAL='1'; python -m pytest tests/test_nlu_live.py -v`.
Nie podstawia modelu mockiem; wymaga poprawnej konfiguracji LLM w .env.
"""
import json
import os

import pytest

from revoice.config import ROOT
from revoice.clients.llm import chat_json
from revoice.dialog.nlu import build_messages, from_ground_truth, parse_nlu


pytestmark = pytest.mark.skipif(
    os.getenv("RUN_LLM_EVAL") != "1",
    reason="Wymaga jawnego RUN_LLM_EVAL=1 i dostępnego endpointu LLM",
)


def test_real_model_reaches_reasonable_ground_truth_accuracy():
    samples = json.loads((ROOT / "data" / "ground_truth.json").read_text(encoding="utf-8"))
    outcomes = []
    for sample in samples:
        expected_intent, expected_topic = from_ground_truth(sample["intent"])
        result, _metadata = chat_json(
            build_messages(sample["transcript"], lang="en" if sample["intent"] == "card_issues" else "pl"),
            validate=parse_nlu,
            max_tokens=300,
        )
        intent_ok = result.intent == expected_intent
        topic_ok = not expected_topic or result.topic == expected_topic
        outcomes.append((sample, result, intent_ok and topic_ok))

    correct = sum(ok for _, _, ok in outcomes)
    accuracy = correct / len(outcomes)
    mistakes = [
        f"{sample['intent']}: {sample['transcript']} -> {result.intent}/{result.topic}"
        for sample, result, ok in outcomes if not ok
    ]
    # Nie wymagamy 14/14; pojedyncza parafraza lub niejednoznaczność nie wywraca całej ewaluacji.
    assert accuracy >= 0.8, f"Trafność NLU {accuracy:.0%} ({correct}/{len(outcomes)}). Błędy:\n" + "\n".join(mistakes)
