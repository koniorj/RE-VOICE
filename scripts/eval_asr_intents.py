"""Ewaluacja ASR i rozpoznawania intencji na 14 nagraniach MInDS-14 (krok 6 planu): do zrobienia.

Plan: dla każdego pliku z data/ground_truth.json -> ASR (language=pl, a dla nagrania
angielskiego voice_p_007 language=auto) -> NLU -> porównanie z etykietą (dialog.nlu.from_ground_truth).
Raport: WER transkrypcji, trafność intencji, tabela błędów, czasy ASR.
"""
