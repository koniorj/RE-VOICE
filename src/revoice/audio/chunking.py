"""Dzielenie odpowiedzi na fragmenty pod TTS.

TTS przyjmuje 1-500 znaków i nie ma streamingu. Dzielimy po zdaniach, a krótkie zdania
pakujemy razem (do max_chars), żeby było mało żądań do współdzielonego API.
"""
from __future__ import annotations

import re

_SENTENCE_END = re.compile(r"(?<=[.!?…])\s+")
TTS_LIMIT = 500


def _hard_split(piece: str, max_chars: int) -> list[str]:
    """Tnie zbyt długie zdanie: po przecinku, potem po spacji, na końcu twardo."""
    out: list[str] = []
    while len(piece) > max_chars:
        cut = piece.rfind(",", 0, max_chars)
        if cut > 0:
            head, piece = piece[: cut + 1], piece[cut + 1 :]
        else:
            cut = piece.rfind(" ", 0, max_chars)
            if cut > 0:
                head, piece = piece[:cut], piece[cut + 1 :]
            else:
                head, piece = piece[:max_chars], piece[max_chars:]
        out.append(head.strip())
        piece = piece.strip()
    if piece:
        out.append(piece)
    return [p for p in out if p]


def split_for_streaming(text: str, max_chars: int = 220) -> list[str]:
    """Pierwszy fragment to samo pierwsze zdanie (najkrótsze możliwe opóźnienie do pierwszego dźwięku),
    resztę pakujemy jak w split_sentences."""
    text = " ".join(text.split())
    if not text:
        return []
    max_chars = min(max_chars, TTS_LIMIT)
    sentences: list[str] = []
    for sentence in _SENTENCE_END.split(text):
        sentences.extend(_hard_split(sentence.strip(), max_chars))
    rest = split_sentences(" ".join(sentences[1:]), max_chars) if len(sentences) > 1 else []
    return sentences[:1] + rest


def split_sentences(text: str, max_chars: int = 220) -> list[str]:
    text = " ".join(text.split())
    if not text:
        return []
    max_chars = min(max_chars, TTS_LIMIT)
    sentences: list[str] = []
    for sentence in _SENTENCE_END.split(text):
        sentences.extend(_hard_split(sentence.strip(), max_chars))
    chunks: list[str] = []
    for sentence in sentences:
        if chunks and len(chunks[-1]) + 1 + len(sentence) <= max_chars:
            chunks[-1] += " " + sentence
        else:
            chunks.append(sentence)
    return chunks
