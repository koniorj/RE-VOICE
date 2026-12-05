"""Normalizacja pod ASR i TTS: kontrola/konwersja WAV, kwoty i cyfry słowami, czyszczenie tekstu."""
from __future__ import annotations

import io
import re
import shutil
import subprocess
import wave
from array import array
import sys
from dataclasses import dataclass

MIN_SECONDS = 0.3
MAX_SECONDS = 120.0  # limit API ASR

_DIGIT_NAMES = {
    "pl": ["zero", "jeden", "dwa", "trzy", "cztery", "pięć", "sześć", "siedem", "osiem", "dziewięć"],
    "en": ["zero", "one", "two", "three", "four", "five", "six", "seven", "eight", "nine"],
}


class AudioError(ValueError):
    """Nagranie nie nadaje się do rozpoznania (zły format, za krótkie, za długie)."""


# ---- tekst pod syntezę mowy -----------------------------------------------------------


def _words(n: int, lang: str = "pl") -> str:
    try:
        from num2words import num2words

        words = num2words(n, lang=lang if lang in ("pl", "en") else "pl")
        return words.replace(",", "")
    except Exception:  # brak biblioteki: zostają cyfry, syntezator i tak je przeczyta
        return str(n)


def _plural(n: int, one: str, few: str, many: str) -> str:
    n = abs(n)
    if n == 1:
        return one
    if 2 <= n % 10 <= 4 and not 12 <= n % 100 <= 14:
        return few
    return many


def grosze_to_words(grosze: int, lang: str = "pl") -> str:
    """450050 -> 'cztery tysiące pięćset złotych pięćdziesiąt groszy' (lang="en": '... zlotys and fifty groszy')."""
    zl, gr = divmod(abs(int(grosze)), 100)
    parts = []
    if lang == "en":
        if zl or not gr:
            parts.append(f"{_words(zl, 'en')} {'zloty' if zl == 1 else 'zlotys'}")
        if gr:
            parts.append(f"{_words(gr, 'en')} {'grosz' if gr == 1 else 'groszy'}")
        return " and ".join(parts)
    if zl or not gr:
        parts.append(f"{_words(zl)} {_plural(zl, 'złoty', 'złote', 'złotych')}")
    if gr:
        parts.append(f"{_words(gr)} {_plural(gr, 'grosz', 'grosze', 'groszy')}")
    return " ".join(parts)


def digits_to_words(digits: str, lang: str = "pl") -> str:
    """'8765' -> 'osiem siedem sześć pięć' (np. końcówka numeru karty)."""
    names = _DIGIT_NAMES.get(lang, _DIGIT_NAMES["pl"])
    return " ".join(names[int(c)] for c in digits if c.isdigit())


def clean_for_tts(text: str, lang: str = "pl") -> str:
    """Usuwa znaki, które syntezator czyta źle, a pozostałe cyfry zamienia na słowa."""
    text = re.sub(r"[*_#`~>|]+", " ", text)
    text = re.sub(r"\d+", lambda m: _words(int(m.group()), lang), text)
    return re.sub(r"\s+", " ", text).strip()


# ---- audio wejściowe ------------------------------------------------------------------


@dataclass
class WavInfo:
    rate: int
    channels: int
    sampwidth: int
    seconds: float


def wav_info(data: bytes) -> WavInfo | None:
    """Parametry WAV PCM albo None, jeśli to nie jest czytelny WAV PCM."""
    try:
        with wave.open(io.BytesIO(data)) as w:
            rate = w.getframerate()
            return WavInfo(rate, w.getnchannels(), w.getsampwidth(), w.getnframes() / rate)
    except (wave.Error, EOFError, ZeroDivisionError):
        return None


def trim_quiet_edges(wav: bytes) -> bytes:
    """Wytnij ciche brzegi z WAV PCM16 mono na potrzeby ponownej transkrypcji."""
    with wave.open(io.BytesIO(wav)) as src:
        rate = src.getframerate()
        frames = src.readframes(src.getnframes())
    samples = array("h", frames)
    if sys.byteorder != "little":
        samples.byteswap()
    step = max(1, rate // 50)
    energy = [sum(x * x for x in samples[i:i + step]) for i in range(0, len(samples), step)]
    threshold = max(energy, default=0) * 0.01
    active = [i for i, value in enumerate(energy) if value > threshold]
    if not active:
        return wav
    start = max(0, active[0] * step - rate // 4)
    end = min(len(samples), (active[-1] + 1) * step + rate // 4)
    if end - start < MIN_SECONDS * rate:
        return wav
    out = io.BytesIO()
    with wave.open(out, "wb") as dst:
        dst.setparams((1, 2, rate, 0, "NONE", "not compressed"))
        dst.writeframes(frames[start * 2:end * 2])
    return out.getvalue()


def _convert_with_ffmpeg(data: bytes) -> bytes:
    exe = shutil.which("ffmpeg")
    if not exe:
        raise AudioError(
            "Nagranie nie jest plikiem WAV PCM 16-bit, a na serwerze nie ma ffmpeg. "
            "Zainstaluj ffmpeg albo użyj panelu, który nagrywa WAV."
        )
    proc = subprocess.run(
        [exe, "-hide_banner", "-loglevel", "error", "-i", "pipe:0", "-ac", "1", "-ar", "16000", "-f", "s16le", "pipe:1"],
        input=data,
        capture_output=True,
        timeout=30,
    )
    if proc.returncode != 0 or not proc.stdout:
        raise AudioError("Nie udało się odczytać nagrania.")
    out = io.BytesIO()
    with wave.open(out, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(16000)
        w.writeframes(proc.stdout)
    return out.getvalue()


def ensure_wav16k(data: bytes) -> bytes:
    """Zwraca WAV PCM16 akceptowany przez ASR (8-48 kHz, mono/stereo, 0,3-120 s).
    Inne formaty (np. webm z MediaRecorder) konwertuje ffmpeg, jeśli jest zainstalowany."""
    info = wav_info(data)
    ok = info is not None and info.sampwidth == 2 and 8000 <= info.rate <= 48000 and info.channels in (1, 2)
    if not ok:
        data = _convert_with_ffmpeg(data)
        info = wav_info(data)
        if info is None:
            raise AudioError("Nie udało się przekonwertować nagrania do WAV.")
    if info.seconds < MIN_SECONDS:
        raise AudioError("Nagranie jest zbyt krótkie.")
    if info.seconds > MAX_SECONDS:
        raise AudioError("Nagranie jest za długie (limit 120 sekund).")
    return data
