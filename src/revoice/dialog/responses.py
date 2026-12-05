"""Odpowiedzi asystenta (krok 3 planu): szablony z wyniku operacji + prompt dla odpowiedzi swobodnych.

Operacje (saldo, blokada karty itd.) odpowiadamy szablonami opartymi o wynik z banku:
szybciej niż drugie wywołanie LLM i bez ryzyka fałszywych potwierdzeń. LLM piszemy tylko
odpowiedzi informacyjne (faq), z poniższym promptem pod syntezę mowy.
"""

# Prompt pod TTS: modele domyślnie piszą długo, z listami i symbolami, które brzmią źle.
SPEECH_STYLE_PROMPT = (
    "Odpowiadaj krótko, maksymalnie 1-2 zdaniami, w naturalnym języku mówionym. "
    "Nie używaj znaków specjalnych, gwiazdek, list ani cyfr zapisanych symbolami: "
    "kwoty i liczby zapisuj słownie. "
    "Mów wyłącznie to, co wynika z przekazanego wyniku operacji. Nie deklaruj niczego, czego nie ma w wyniku."
)
