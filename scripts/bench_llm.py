"""Benchmark modeli LLM na zadaniu NLU asystenta: opóźnienie, poprawność JSON i intencji.

Użycie: python scripts/bench_llm.py [--models bielik-4.5b gpt-oss-local] [--runs 1]
Zapytania idą sekwencyjnie (współdzielone API: najwyżej 1-2 równoległe na zespół).
"""
from __future__ import annotations

import argparse
import statistics
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from revoice.clients import llm  # noqa: E402
from revoice.config import load_settings  # noqa: E402
from revoice.dialog.nlu import build_messages, parse_nlu  # noqa: E402

PENDING = "Zablokowanie karty Visa ••4417"

# (wypowiedź, operacja oczekująca, oczekiwany intent)
CASES = [
    ("Chciałbym zobaczyć jak jest moje saldo mojego konta", None, "get_balance"),
    ("Dzień dobry zgubiłem swoją kartę kredytową proszę o jej zablokowanie", None, "block_card"),
    ("Nie, anuluj to", PENDING, "deny"),
    ("Tak, potwierdzam", PENDING, "confirm"),
    ("Jaki mam limit wypłat z bankomatu, bo potrzebuję ponad 500 zł", None, "get_atm_limit"),
    ("wycieramy przyjedź po Julki czy mogłaby mi pani pokazać moje ostatnie transakcje", None, "get_transactions"),
    ("Chciałbym założyć konto z partnerem", None, "faq"),
]


def main() -> int:
    parser = argparse.ArgumentParser()
    s = load_settings()
    parser.add_argument("--models", nargs="+", default=["bielik-1.5b", "bielik-4.5b", "bielik-7b", "gpt-oss-local"])
    parser.add_argument("--runs", type=int, default=1)
    args = parser.parse_args()

    print(f"{'model':14} {'czas [s]':>8}  json  intent  wypowiedź")
    summary = []
    for model in args.models:
        times, json_ok, intent_ok, total = [], 0, 0, 0
        for utterance, pending, expected in CASES * args.runs:
            total += 1
            messages = build_messages(utterance, pending_summary=pending)
            t0 = time.perf_counter()
            parsed = None
            try:
                res = llm.chat(messages, settings=s, model=model, json_mode=True, max_tokens=120)
                parsed = parse_nlu(llm.extract_json(res.text))
                json_ok += 1
                intent_ok += parsed.intent == expected
                elapsed = res.latency_s
            except Exception as exc:  # noqa: BLE001 - benchmark: błąd to też wynik
                elapsed = time.perf_counter() - t0
                print(f"{model:14} {elapsed:8.2f}  BŁĄD  {str(exc)[:60]}")
            times.append(elapsed)
            if parsed is not None:
                mark = "ok" if parsed.intent == expected else f"!= {expected}"
                print(f"{model:14} {elapsed:8.2f}  tak   {parsed.intent:<12} {mark:<8} {utterance[:40]}")
            time.sleep(0.5)
        summary.append((model, statistics.median(times), max(times), json_ok, intent_ok, total))

    print("\nPodsumowanie:")
    print(f"{'model':14} {'mediana [s]':>11} {'maks [s]':>9} {'JSON':>7} {'intent':>8}")
    for model, med, mx, j, i, n in summary:
        print(f"{model:14} {med:11.2f} {mx:9.2f} {j:>3}/{n:<3} {i:>4}/{n:<3}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
