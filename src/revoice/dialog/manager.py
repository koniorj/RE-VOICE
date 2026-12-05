"""Menedżer dialogu (krok 3 planu): do zrobienia.

Odpowiedzialność: jedna tura = wypowiedź (tekst z ASR) -> NLU (reguły + LLM) -> wywołanie
MockBank -> odpowiedź zbudowana z WYNIKU operacji (responses.py), nigdy z pamięci LLM.

Zasady z planu:
- tak/nie/anuluj przy operacji oczekującej obsługują reguły, bez LLM-a,
- ryzykowne operacje przechodzą przez propose -> potwierdzenie -> confirm,
- zmiana zamiaru porzuca operację oczekującą (MockBank.propose to robi),
- "anuluj" po wykonaniu operacji: asystent mówi, że jest już wykonana, i proponuje cofnięcie,
- brakujące parametry: dopytanie, a przy błędzie ASR/NLU: prośba o powtórzenie.
"""
