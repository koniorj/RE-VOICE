"""Sprawdza nagrania na osobnym koncie demo, korzystając z obsługi tur głosowych serwera."""
import argparse
import csv
import json
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from revoice import server
from revoice.dialog.nlu import from_ground_truth


def evaluate(item):
    audio = ROOT / "data" / item["audio"]
    before = server.reset_state()["state"]
    result = server._process_audio(audio.read_bytes())
    state = result["state"]
    expected, topic = from_ground_truth(item["intent"])
    intent_ok = result["intent"] == expected
    pair_ok = intent_ok and result["topic"] == topic
    return {
        "plik": audio.name, "etykieta_ground_truth": item["intent"],
        "oczekiwana_intencja_api": expected, "oczekiwany_temat": topic,
        "rozpoznana_intencja": result["intent"], "rozpoznany_temat": result["topic"],
        "trafienie_intencji": "TAK" if intent_ok else "NIE",
        "trafienie_tematu": ("TAK" if pair_ok else "NIE") if topic else "",
        "trafienie_calosci": "TAK" if pair_ok else "NIE",
        "transkrypcja_wzorcowa": item["transcript"], "transkrypcja_asr": result["transcript"],
        "odpowiedz_agenta": result["reply"],
        "zmiana_stanu_konta": "TAK" if any(before[k] != state[k] for k in
            ("accounts", "recent_transactions", "unpaid_bills")) else "NIE",
        "oczekujaca_operacja": state["pending_operation"], "stan_po": json.dumps(state, ensure_ascii=False),
        "czas_serwera_ms": result["latency_ms"],
        **{k: result["timings"].get(k) for k in ("asr_ms", "llm_ms", "tts_ms")},
        "audio_dostepne": "TAK" if result["audio_base64"] else "NIE",
        "uwagi": " | ".join(result["warnings"]),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    default = Path.home() / datetime.now().strftime("wyniki_RE_VOICE_%Y%m%d_%H%M%S.csv")
    parser.add_argument("--output", type=Path, default=default)
    output = parser.parse_args().output
    cases = json.loads((ROOT / "data/ground_truth.json").read_text(encoding="utf-8"))
    correct = 0
    with output.open("x", encoding="utf-8-sig", newline="") as stream:
        for index, case in enumerate(cases):
            row = evaluate(case)
            if index == 0:
                writer = csv.DictWriter(stream, row.keys(), delimiter=";")
                writer.writeheader()
            writer.writerow(row)
            stream.flush()
            correct += row["trafienie_calosci"] == "TAK"
            print(row["plik"], row["rozpoznana_intencja"], row["rozpoznany_temat"] or "-", row["trafienie_calosci"])
    print(f"Poprawna para intent/topic: {correct}/{len(cases)}. Raport: {output}")


if __name__ == "__main__":
    main()
