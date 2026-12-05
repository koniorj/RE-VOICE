# RE:VOICE - głosowy asystent bankowy

RE:VOICE pozwala rozmawiać z symulowanym bankiem przez mikrofon lub czat. Możesz sprawdzić saldo, ostatnie transakcje, karty, limity i rachunki. Asystent dopytuje o brakujące dane i prosi o potwierdzenie przed zmianą stanu, np. przed zablokowaniem karty lub opłaceniem rachunku. Rozmowa może być prowadzona po polsku lub po angielsku.

## Struktura repozytorium

```text
RE-VOICE/
├── Dockerfile                  # Obrazy aplikacji i testów
├── docker-compose.yml          # Usługa revoice, port 8000 i konfiguracja .env
├── requirements.txt            # Zależności aplikacji
├── requirements-dev.txt        # Zależności aplikacji i testów
├── TASK.pdf, teoria.md          # Treść zadania i materiały projektowe
├── data/
│   ├── audio/                  # 14 plików WAV MInDS-14, źródło i licencja w SOURCE.txt
│   ├── ground_truth.json       # Wzorcowe transkrypcje i etykiety nagrań
│   └── images/                # Grafiki projektu
├── scripts/
│   ├── eval_asr_intents.py      # Test 14 WAV, porównanie intencji i tematów, raport CSV
│   ├── smoke_api.py            # Sprawdzenie dostępności usług ASR, LLM i TTS
│   └── bench_llm.py            # Porównanie modeli pod kątem trafności i czasu odpowiedzi
├── tests/
│   ├── test_bank.py            # Operacje na koncie i potwierdzanie zmian
│   ├── test_bank_service_edges.py # Walidacja operacji bankowych i błędy bez skutków ubocznych
│   ├── test_demo_dialog.py     # Przebiegi rozmowy i zmiany w symulowanym banku
│   ├── test_dialog_memory.py   # Pamięć imienia, powitania i przypominanie rozmowy
│   ├── test_model_boundaries.py # Granice kwot, limitów i statusów modeli
│   ├── test_operation_policy.py # Potwierdzanie, PIN, anulowanie i wygasanie operacji
│   ├── test_limits_i18n.py     # Limity kart, języki odpowiedzi i odtwarzanie TTS
│   ├── test_nlu.py             # Parser intencji i mapowanie etykiet referencyjnych
│   ├── test_nlu_contract.py    # Walidacja slotów, tematów FAQ i kontekstu historii
│   ├── test_nlu_live.py        # Test zdalnego LLM na wzorcowych transkrypcjach
│   ├── test_api_contract.py   # Walidacja API, błędy audio i resetu
│   ├── test_server_demo.py     # Endpointy, tury głosowe i obsługa błędów
│   ├── test_scenarios.py       # Wieloturowe scenariusze API z PIN-em i stanem banku
│   └── wyniki_RE_VOICE_*.csv   # Zapisany przykładowy przebieg testu audio
├── web/
│   ├── index.html              # Panel, mikrofon, odtwarzanie, barge-in i czasy odpowiedzi
│   └── sound.mp3               # Dźwięk interfejsu
└── src/revoice/
    ├── config.py               # Adresy usług, modele i konfiguracja środowiska
    ├── server.py               # FastAPI, obsługa tur tekstowych i głosowych oraz pomiar czasów
    ├── audio/
    │   ├── normalize.py        # Konwersja do WAV PCM16, przygotowanie nagrań i kwoty słownie
    │   └── chunking.py         # Dzielenie tekstu na fragmenty do syntezy
    ├── clients/
    │   ├── _http.py            # Obsługa żądań HTTP, ponowień i limitów czasu
    │   ├── asr.py              # Rozpoznawanie mowy
    │   ├── llm.py              # Klasyfikacja i odpowiedzi kontekstowe z użyciem LLM
    │   └── tts.py              # Synteza mowy i pamięć podręczna fragmentów
    ├── bank/
    │   ├── demo.py             # Przykładowe konto, karty, rachunki i stan dla panelu
    │   ├── model.py            # Modele kont, kart, rachunków i transakcji
    │   └── service.py          # Symulowana logika bankowa
    └── dialog/
        ├── demo_dialog.py      # Aktywna obsługa dialogu, reguły i wywołania banku
        ├── nlu.py              # Lista intencji i tematów, prompt, parser i mapowanie etykiet
        ├── operations.py       # Proponowanie, potwierdzanie, odrzucanie i cofanie operacji
        ├── i18n.py, lang.py    # Komunikaty PL/EN i rozpoznawanie języka wypowiedzi
        └── responses.py        # Szablony odpowiedzi, w tym powitanie panelu
```

## Uruchomienie w Dockerze

1. Uruchom Docker Desktop lub Docker Engine z Compose. W katalogu głównym repozytorium przygotuj plik `.env`, którego wymaga Compose. Może być pusty, jeśli działają domyślne adresy z `config.py`. Przy własnej konfiguracji ustaw w nim `ASR_URL`, `TTS_URL`, `LLM_BASE_URL` oraz `LLM_API_KEY` zgodnie z danymi dostawcy.
2. W tym samym katalogu wykonaj oba polecenia.

   ```sh
   docker compose build revoice
   docker compose up revoice
   ```

3. Otwórz [http://localhost:8000/](http://localhost:8000/) i zezwól przeglądarce na dostęp do mikrofonu, jeśli chcesz rozmawiać głosowo. Pełny tryb głosowy wymaga dostępu kontenera do usług ASR, LLM i TTS.

## Jak działa asystent

Przeglądarka wysyła nagranie do FastAPI. ASR zamienia mowę na tekst. Aktywny `DemoDialog` używa reguł i modelu językowego do ustalenia intencji oraz parametrów operacji, przechowuje do 12 ostatnich wymian i rozdziela imię rozmówcy od właściciela konta. Dane i skutki operacji pochodzą z symulowanego `BankService`. Zmiana salda lub limitu wymaga potwierdzenia kodem PIN. TTS zamienia odpowiedź na dźwięk, a panel odtwarza ją fragmentami. Po wykryciu mowy użytkownika panel zatrzymuje bieżące odtwarzanie i rozpoczyna nową turę.

Przywitanie głosowe jest dostępne przez `GET /api/greeting`. W bieżącym przebiegu demo asystent przedstawia się w odpowiedzi na pierwszą wypowiedź użytkownika; nie odtwarza automatycznie powitania przed rozpoczęciem nasłuchiwania.

## API

Interaktywna dokumentacja Swagger jest dostępna po uruchomieniu aplikacji pod adresem [localhost:8000/docs](http://localhost:8000/docs).

| Metoda i ścieżka                   | Dane wejściowe                                                                        | Wynik                                                                                   |
| ---------------------------------- | ------------------------------------------------------------------------------------- | --------------------------------------------------------------------------------------- |
| `GET /api/health`                  | —                                                                                     | `{"status":"ok"}` potwierdza dostępność backendu.                                       |
| `GET /api/state`                   | —                                                                                     | `state` z kontem, kartami i rachunkami oraz `history` i `log` bieżącego demo.           |
| `POST /api/reset`                  | —                                                                                     | Reset stanu demo i historii na serwerze. Zwraca `status: "reset_ok"` i stan początkowy. |
| `POST /api/pin`                    | JSON z czterocyfrowym polem tekstowym `pin` lub `{"cancel":true}`. | Zatwierdza lub anuluje oczekującą operację. Zwraca m.in. `pin_ok` i aktualny stan. |
| `POST /api/turn-text`              | JSON, np. `{"text":"saldo","speak":false}`. Pole `speak` domyślnie ma wartość `true`. | Odpowiedź asystenta dla tury tekstowej.                                                 |
| `POST /api/turn-audio`             | `multipart/form-data`, plik w polu `file`, np. WAV z `data/audio/`.                   | Transkrypcja i odpowiedź asystenta dla tury głosowej.                                   |
| `GET /api/greeting`                | —                                                                                     | Tekst powitania, audio w base64 i ewentualne ostrzeżenia.                               |
| `GET /api/tts-chunk/{job}/{index}` | Identyfikator `job` z `audio_next` i numer fragmentu od `1`.                          | Kolejny fragment WAV jako `audio_base64` oraz flaga `last`.                             |

Obie trasy `turn-*` zwracają `transcript`, `reply`, `intent`, `topic` (temat dla `faq`, w innych turach `null`), `lang`, `model`, bieżący `state` i `warnings`. `audio_base64` zawiera pierwszy fragment odpowiedzi, jeśli udało się go wygenerować. `audio_next` wskazuje kolejne fragmenty, jeśli są dostępne.

`latency_ms` to całkowity czas przetwarzania tury na serwerze, wraz z przygotowaniem pierwszego fragmentu audio, gdy włączono TTS. `timings` zawiera czasy etapów `asr_ms`, `llm_ms` i `tts_ms`, gdy są dostępne. W panelu **Do pierwszego dźwięku** mierzy osobno czas od ostatniej aktywności głosowej wykrytej przez przeglądarkę do rozpoczęcia odtwarzania.

## Wyniki dla 14 podanych audio

Poprawnie rozpoznano **14/14 intencji**. Dla **14/14 nagrań** był dostępny pierwszy fragment odpowiedzi głosowej. Pomiary pochodzą z [raportu CSV](tests/wyniki_RE_VOICE_20261205_161151.csv), który jest w repozytorium.

| Czas na serwerze dla 14 nagrań | Średnia | Mediana | Min–maks. |
| --- | ---: | ---: | ---: |
| **Cała tura** | **3,98 s** | **3,79 s** | **1,32–8,48 s** |
| Rozpoznawanie mowy (ASR) | 1,34 s | 1,09 s | 0,78–3,34 s |
| Klasyfikacja przez model (LLM) | 0,57 s | 0,62 s | 0–0,78 s |
| Przygotowanie pierwszego fragmentu głosu (TTS) | 2,06 s | 2,08 s | 0,001–7,37 s |

TTS miał największy średni udział w czasie tury. Czas od końca wypowiedzi do rozpoczęcia odtwarzania mierzy osobno przeglądarka.

Przykłady z tego samego przebiegu:

| Nagranie          | Intencja           | Temat FAQ     | Czas serwera |
| ----------------- | ------------------ | ------------- | -----------: |
| `voice_p_005.wav` | `get_balance`      | —             |     8 475 ms |
| `voice_p_007.wav` | `faq`              | `card_issues` |     4 149 ms |
| `voice_p_013.wav` | `get_transactions` | —             |     3 803 ms |
| `voice_p_014.wav` | `pay_bill`         | —             |     3 774 ms |

## Sprawdzenie poprawności działania

1. Otwórz [localhost:8000/api/health](http://localhost:8000/api/health) i sprawdź, czy serwer zwraca `{"status":"ok"}`.
2. Kliknij **Resetuj demo** w panelu. Zapytaj o saldo i sprawdź, czy zgadza się z panelem konta. W Swaggerze możesz też wysłać `{"text":"saldo","speak":false}` do `POST /api/turn-text`. Oczekiwany wynik zawiera `intent: "get_balance"`, `topic: null` i saldo 4 500,50 zł.
3. Poproś o blokadę karty, odmów potwierdzenia i sprawdź status w panelu. Powtórz próbę z „Tak” i sprawdź, czy karta zmieniła status dopiero po potwierdzeniu. Próba zapisu wymaga wyłączonego trybu `BANK_READ_ONLY`.
4. W trybie rozmowy ciągłej zacznij mówić podczas odpowiedzi głosowej. Sprawdź ręcznie, czy odtwarzanie się zatrzymuje i czy asystent reaguje na nową wypowiedź. Automatyczne testy obecnie nie uruchamiają przeglądarki ani nie weryfikują barge-in.

Aby przetworzyć wszystkie 14 nagrań, wykonaj poniższe polecenia w katalogu repozytorium. Skrypt wymaga dostępu do zdalnych usług i tworzy własny stan demo w procesie Pythona.

```sh
python -m pip install -r requirements.txt
python scripts/eval_asr_intents.py --output wyniki.csv
```

CSV zawiera transkrypcje, klasyfikację, odpowiedzi, stan konta oraz czasy ASR, LLM i TTS. `trafienie_calosci` sprawdza klasyfikację, w tym temat dla FAQ. `audio_dostepne` informuje o dostępności pierwszego fragmentu głosu. Przy ponownym uruchomieniu podaj inną nazwę pliku lub pomiń `--output`, aby zapisać raport z datą w katalogu domowym.

Testy banku, dialogu, parsera i API można uruchomić lokalnie. Poniższe polecenia są dla PowerShella:

```powershell
python -m pip install -r requirements-dev.txt
$env:PYTHONPATH = "src"
python -m pytest -q
```

Testy scenariuszy, dialogu, banku i API używają kontrolowanych danych oraz mocków LLM/TTS; nie wymagają zewnętrznych usług. Test `test_nlu_live.py` ocenia rzeczywisty LLM na transkrypcjach z ground truth i domyślnie jest pomijany. Uruchom go jawnie w PowerShellu: `$env:RUN_LLM_EVAL = "1"; python -m pytest tests/test_nlu_live.py -v` (wymaga skonfigurowanego endpointu LLM). Skrypt `scripts/eval_asr_intents.py` wykonuje osobną ewaluację ASR, NLU i odpowiedzi na 14 dostarczonych nagraniach; wymaga działających usług ASR, LLM i TTS.

## Ograniczenia

- Konto, historia i operacje są symulowane. Aplikacja używa jednego wspólnego stanu w pamięci na proces serwera. Restart lub reset przywraca dane początkowe. Demo działa bez logowania użytkowników.
- Asystent obsługuje zdefiniowane operacje i tematy FAQ. Wykonywanie przelewów jest poza zakresem demo. Zbiór 14 nagrań sprawdza klasyfikację pojedynczych wypowiedzi, a rozmowy wieloturowe sprawdza się osobno.
- Błędy i obciążenie zdalnych usług wpływają na trafność, dźwięk i czasy odpowiedzi. Wyniki w CSV dotyczą jednego przebiegu. Przy błędzie TTS panel może pokazać sam tekst odpowiedzi.
- Wykrywanie mowy działa progowo w przeglądarce. Echo i hałas mogą wywołać przerwanie. Gdy użytkownik wejdzie asystentowi w słowo, panel zatrzymuje odtwarzanie i ignoruje spóźnioną odpowiedź. Żądanie już wysłane do backendu może dokończyć przetwarzanie.

## Autoryzacja PIN-em

Klient demo (Ewa Kowalska) ma PIN `1234`, w banku przechowywany jako hash bcrypt (`Customer.verify_pin`). PIN jest wymagany do operacji zmieniających pieniądze lub limity: opłacenie rachunku, opłacenie wszystkich rachunków i zmiana limitu karty (lista `PIN_KINDS` w `dialog/operations.py`). Po zaproponowaniu takiej operacji na środku ekranu pojawia się okienko z PIN-em, a samo „tak” jej nie wykonuje. Trzy błędne PIN-y anulują operację. Saldo, rachunki do opłacenia, limity, status kart i blokada karty działają bez PIN-u. PIN wpisuje się na klawiaturze, trafia tylko do `POST /api/pin` i nie przechodzi przez LLM, historię rozmowy ani logi.
