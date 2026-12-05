"""Dzielenie odpowiedzi na zdania pod TTS (krok 4 planu): do zrobienia.

TTS przyjmuje 1-500 znaków i nie ma streamingu, więc odpowiedź dzielimy na krótkie zdania.
Pierwszy fragment ma być krótki (mały czas do pierwszego dźwięku), a kolejne syntezujemy
z wyprzedzeniem, najwyżej 1-2 jednocześnie (limit współdzielonego API).
"""
