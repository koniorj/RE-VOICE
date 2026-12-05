"""Wykrywanie języka wypowiedzi (polski / angielski) bez wołania LLM-a.

Zwraca "pl", "en" albo None, gdy nie ma pewności (wtedy rozmowa zostaje w dotychczasowym języku
albo korzysta z podpowiedzi LLM-a). Zasada: polskie znaki lub polskie słowa kluczowe dają "pl",
co najmniej dwa angielskie słowa (lub jedno w bardzo krótkiej wypowiedzi) dają "en".
"""
from __future__ import annotations

import re

LANGS = ("pl", "en")

_PL_CHARS = set("ąćęłńóśźż")
# Słowa wspólne dla obu języków (to, on, do, a, i, no, in...) celowo pominięto.
_EN_WORDS = {
    "the", "is", "are", "my", "me", "you", "your", "can", "could", "would", "what", "whats", "how", "much",
    "many", "does", "please", "hello", "hi", "hey", "thanks", "thank", "yes", "yeah", "sure", "card",
    "balance", "account", "block", "unblock", "limit", "limits", "pay", "bill", "bills", "transactions",
    "transaction", "recent", "last", "show", "tell", "want", "need", "like", "set", "change", "abroad",
    "lost", "cannot", "cant", "use", "credit", "debit", "cancel", "confirm", "withdrawal", "withdrawals",
    "daily", "payments", "payment", "online", "good", "morning", "afternoon", "evening", "have", "has",
    "i", "im", "ive", "of", "for", "with", "this", "that", "about", "there", "any", "which", "who", "when",
    "where", "why", "name", "bye", "goodbye", "help", "problem", "working", "work", "not", "no",
}
_EN_STRONG_EXCLUDE = {"i", "no", "of"}  # występują też w polskim; liczą się tylko razem z innymi
_PL_WORDS = {
    "jaki", "jaka", "jakie", "jaką", "mam", "czy", "moje", "moja", "mój", "moją", "proszę", "prosze", "chcę",
    "chce", "chciałbym", "chcialbym", "chciałabym", "chcialabym", "saldo", "karta", "kartę", "karte", "kartą",
    "konto", "koncie", "konta", "zablokuj", "odblokuj", "rachunek", "rachunki", "rachunków", "tak", "nie",
    "dzień", "dzien", "dobry", "dziękuję", "dziekuje", "ile", "co", "jak", "na", "się", "sie", "jest", "mi",
    "mnie", "ostatnie", "operacje", "transakcje", "zapłać", "zaplac", "opłać", "oplac", "zmień", "zmien",
    "ustaw", "pokaż", "pokaz", "powiedz", "który", "ktory", "który", "limit", "bankomat", "bankomacie",
    "płatności", "platnosci", "wypłat", "wyplat", "cześć", "czesc", "witam", "dzięki", "dzieki", "pa",
}
_PL_WORDS -= {"limit"}  # wspólne dla obu języków


def detect_lang(text: str, previous: str | None = None) -> str | None:
    t = (text or "").lower()
    if any(c in _PL_CHARS for c in t):
        return "pl"
    words = re.findall(r"[a-z']+", t.replace("’", "'"))
    words = [w.replace("'", "") for w in words]
    pl = sum(w in _PL_WORDS for w in words)
    en_all = [w for w in words if w in _EN_WORDS]
    en = sum(w not in _EN_STRONG_EXCLUDE for w in en_all)
    if pl and pl >= en:
        return "pl"
    if en >= 2 or (en >= 1 and len(words) <= 2):
        return "en"
    return previous if previous in LANGS and not words else None
