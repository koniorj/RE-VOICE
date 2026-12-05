"""Test dymny trzech API: jedno zapytanie do ASR, TTS i LLM, z pomiarem czasu.

Użycie: python scripts/smoke_api.py [--only asr|tts|llm]
Zapisuje próbkę mowy do out/smoke_tts.wav.
"""
from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

import requests  # noqa: E402

from revoice.clients import asr, llm, tts  # noqa: E402
from revoice.config import load_settings, require  # noqa: E402


def check_llm(s):
    models = requests.get(require(s.llm_url, "LLM_URL") + "/models", timeout=s.http_timeout)
    models.raise_for_status()
    ids = [m.get("id") for m in models.json().get("data", [])]
    res = llm.chat(
        [{"role": "user", "content": 'Zwróć JSON {"ok": true} i nic więcej.'}],
        settings=s,
        json_mode=True,
        max_tokens=40,
    )
    return f"modele: {ids}; {res.model}: {res.text!r}", res.latency_s


def check_asr(s):
    wav = ROOT / "data" / "audio" / "voice_p_005.wav"
    res = asr.transcribe(wav, settings=s)
    return f"{res.text!r} (język: {res.language})", res.latency_s


def check_tts(s):
    res = tts.synthesize("Dzień dobry! W czym mogę pomóc?", settings=s)
    out = ROOT / "out"
    out.mkdir(exist_ok=True)
    (out / "smoke_tts.wav").write_bytes(res.wav)
    return f"{res.duration_s:.1f} s audio -> out/smoke_tts.wav", res.latency_s


CHECKS = {"llm": check_llm, "asr": check_asr, "tts": check_tts}


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--only", choices=sorted(CHECKS))
    args = parser.parse_args()
    s = load_settings()
    failed = 0
    for name, fn in CHECKS.items():
        if args.only and args.only != name:
            continue
        t0 = time.perf_counter()
        try:
            detail, latency = fn(s)
            print(f"[OK]   {name:4} {latency:5.2f} s  {detail}")
        except Exception as exc:  # noqa: BLE001 - skrypt diagnostyczny, pokazujemy każdy błąd
            failed += 1
            print(f"[FAIL] {name:4} {time.perf_counter() - t0:5.2f} s  {exc}")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
