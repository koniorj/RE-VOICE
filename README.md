# RE:VOICE — Konwersacyjny Asystent Głosowy Banku

Prototyp wieloturowego asystenta głosowego połączonego z symulowanym systemem bankowym (RE:ENGINEER Hackathon 2026). System obsługuje naturalną rozmowę w języku polskim, zmianę intencji w trakcie dialogu, dwuetapowe potwierdzanie operacji ryzykownych, przerywanie wypowiedzi (_barge-in_) oraz gwarantuje pełną zgodność odpowiedzi z rzeczywistym stanem konta.

---

## 1. Struktura repozytorium

```text
RE-VOICE/
├── README.md                  # Dokumentacja projektu, instrukcja uruchomienia i ograniczenia
├── .env.example               # Szablon zmiennych środowiskowych (adresy tuneli API)
├── requirements.txt           # Zależności Pythona
├── data/                      # Nagrania referencyjne MInDS-14 (WAV) i ground_truth.json
├── scripts/
│   ├── smoke_api.py           # Szybki test dostępności zewnętrznych endpointów ASR/TTS/LLM
│   ├── bench_llm.py           # Benchmark szybkości i poprawności JSON modeli (Bielik / GPT-OSS)
│   └── eval_asr_intents.py    # Ewaluacja skuteczności ASR + NLU na próbkach MInDS-14
├── tests/
│   ├── test_bank.py           # Testy jednostkowe logiki bankowej i stanów operacji
│   └── test_scenarios.py      # Testy wieloturowych scenariuszy dialogowych i zmiany zdania
├── web/
│   ├── index.html             # Interfejs głosowy (mikrofon, barge-in) i podgląd stanu banku na żywo
│   └── app.js                 # Logika nagrywania, odtwarzania audio i komunikacji z backendem
└── src/revoice/
    ├── config.py              # Konfiguracja adresów API, limitów i domyślnych modeli
    ├── server.py              # Serwer FastAPI (orkiestracja tury, proxy do API, metryki)
    ├── metrics.py             # Pomiar opóźnień (latency) poszczególnych etapów potoku
    ├── audio/
    │   ├── normalize.py       # Konwersja audio (WebM -> WAV PCM 16-bit) oraz zamiana liczb na słowa
    │   └── chunking.py        # Dzielenie dłuższych wypowiedzi na krótsze fragmenty dla TTS
    ├── clients/
    │   ├── _http.py           # Wspólny klient HTTP z obsługą ponowień (retry) i timeoutów
    │   ├── asr.py             # Klient usługi rozpoznawania mowy (Faster-Whisper Large V3 Turbo)
    │   ├── tts.py             # Klient syntezy mowy (Chatterbox Multilingual v3, głos dagmara_3)
    │   └── llm.py             # Klient LLM (Bielik 7B / 4.5B / GPT-OSS) z wymuszonym JSON i fallbackiem
    ├── bank/
    │   ├── model.py           # Modele danych konta, kart, rachunków i operacji oczekujących
    │   └── service.py         # Logika biznesowa (saldo, karty, limity, rachunki, propose/confirm/undo)
    └── dialog/
        ├── nlu.py             # Klasyfikacja intencji (reguły + LLM) i ekstrakcja parametrów (slotów)
        ├── manager.py         # Zarządzanie stanem rozmowy, historią, zmianą zdania i potwierdzeniami
        └── responses.py       # Deterministyczne szablony odpowiedzi pod TTS oraz obsługa FAQ
```

---

## 2. Architektura i przepływ danych

1. **Powitanie wstępne:** Na początku sesji asystent przedstawia się jako model językowy obsługujący bank, zanim przejdzie do nasłuchiwania poleceń użytkownika.
2. **Audio In & ASR:** Przeglądarka nagrywa głos użytkownika, backend konwertuje go do wymaganego formatu `WAV PCM 16-bit` (`normalize.py`) i przesyła do API ASR.
3. **NLU & Dialog Management:** Tekst trafia do `DialogManager`. Proste potwierdzenia (`tak`, `nie`, `anuluj`) przy oczekującej operacji obsługiwane są natychmiastowo regułami bez wywoływania LLM. Złożone wypowiedzi klasyfikuje `nlu.py` z uwzględnieniem kontekstu ostatnich 6 wypowiedzi.
4. **Symulowany System Bankowy (Single Source of Truth):** Model językowy **nigdy** nie wykonuje operacji samodzielnie i nie zna salda — zwraca wyłącznie ustrukturyzowany obiekt `{intent, topic, slots}`. Operacje wrażliwe przechodzą dwuetapowo (`propose` $\rightarrow$ `confirm`), a zmiana zamiaru automatycznie porzuca niezatwierdzoną operację.
5. **Odpowiedź i TTS:** Komunikaty o stanie konta i rachunkach budowane są deterministycznie z wyniku zwróconego przez backend (`responses.py`) z zamianą kwot na formę słowną, a następnie syntetyzowane do pliku WAV przez API TTS.

---

## 3. Wymagania i uruchomienie

### Wymagania wstępne

- Python 3.10+
- Zainstalowany pakiet systemowy **`ffmpeg`** (wymagany do konwersji strumienia audio z przeglądarki do `WAV PCM 16-bit`).

### Instalacja i start serwera

```bash
# 1. Instalacja zależności Pythona
pip install -r requirements.txt

# 2. (Opcjonalnie) Konfiguracja adresów tuneli w .env na podstawie .env.example
cp .env.example .env

# 3. Uruchomienie serwera aplikacji
# Linux / macOS:
PYTHONPATH=src uvicorn revoice.server:app --host 127.0.0.1 --port 8080

# Windows (PowerShell):
$env:PYTHONPATH="src"; uvicorn revoice.server:app --host 127.0.0.1 --port 8080
```

Po uruchomieniu otwórz w przeglądarce: **`http://127.0.0.1:8080`**.

---

## 4. Przykładowy przebieg rozmowy (wyniki działania)

Poniższy zapis ilustruje obsługę braku sygnału, pytań poza domeną, nierozpoznanej intencji oraz odczyt rzeczywistych danych z symulowanego systemu bankowego:

> **Użytkownik:** _(cisza / niewyraźne nagranie)_  
> **Asystent:** Przepraszam, nie słyszę Twojego głosu. Czy możesz powtórzyć?
>
> **Użytkownik:** czemu nie mówisz  
> **Asystent:** Nie mam problemu z mówieniem, ale może wystąpił błąd w połączeniu. Czy mogę pomóc w czymś innym?
>
> **Użytkownik:** jakie mam karty  
> **Asystent:** Nie jestem pewna, czy dobrze zrozumiałam. Mogę podać saldo, ostatnie operacje, limity kart, status karty albo opłacić rachunek.
>
> **Użytkownik:** jakie mam rachunki  
> **Asystent:** Masz 3 nieopłacone rachunki. Tauron Energia, 189 złotych, termin 15 grudnia. Orange Internet, 49 złotych 99 groszy, termin 20 grudnia. Współdzielnia mieszkaniowa, 5439 złotych, termin 20 grudnia.

---

## 5. Weryfikacja poprawności i pomiar opóźnień

- **Testy automatyczne:** `pytest tests/` — weryfikacja zmian stanu konta, blokady/odblokowania kart, anulowania operacji oczekujących oraz cofania wykonanych operacji.
- **Ewaluacja MInDS-14:** `python scripts/eval_asr_intents.py` — pomiar skuteczności rozpoznawania intencji na referencyjnych nagraniach WAV w języku polskim.
- **Pomiar opóźnień (Latency):** Każda tura rejestruje w `metrics.py` oraz interfejsie webowym czasy poszczególnych etapów:
  - **ASR:** ~300–700 ms
  - **LLM (NLU):** ~400–1100 ms (ścieżka regułowa dla potwierdzeń: < 5 ms)
  - **TTS:** ~600–1500 ms (zależnie od długości tekstu i obciążenia współdzielonego workera)

---

## 6. Znane ograniczenia rozwiązania

1. **Brak natywnego streamingu TTS:** Udostępnione API TTS zwraca kompletny plik WAV po zakończeniu syntezy (do 500 znaków na żądanie), co wprowadza stały narzut opóźnienia przed rozpoczęciem odtwarzania pierwszej sylaby.
2. **Współdzielona infrastruktura API:** Zdalne modele posiadają ograniczoną liczbę równoległych slotów (2–3 na usługę). Przy dużym obciążeniu mogą wystąpić kolejki (do 6–25 s) lub błędy `503` (łagodzone mechanizmem automatycznego fallbacku między modelami).
3. **Brak detekcji aktywności mowy (VAD) po stronie serwera:** Nagrywanie w przeglądarce sterowane jest ręcznie lub progowo po stronie klienta; hałas w tle może wyzwolić przerwanie wypowiedzi (_barge-in_) lub wysłać pustą próbkę do ASR.
4. **Ograniczony zbiór intencji domenowych:** System obsługuje zdefiniowany zestaw operacji bankowych i tematów FAQ; zapytania o nieobsługiwane encje (np. listing wszystkich posiadanych kart zamiast ich statusu) skutkują bezpiecznym komunikatem o dostępnych funkcjach.
