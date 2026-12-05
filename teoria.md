## WYMAGANIA:

#### KRYTYCZNE PUNKTY:

- Oddzielenie stanu systemu od pamięci LLM (Brak halucynacji): To najważniejszy punkt zadania. Jeśli użytkownik powie „Zablokuj kartę”, a potem w trakcie wykonywania przerwie i powie „Jednak nie, cofnij to”, stan w bazie danych musi odpowiadać rzeczywistości, a asystent nie może potwierdzić operacji, która nie zaszła. Zawsze wymuszaj na modelu, aby raportował wyłącznie to, co zwróciła funkcja w kodzie.
- Obsługa Barge-in (Przerywanie): W prostych prototypach odtwarzanie pliku WAV blokuje cały program. Odtwarzanie audio musi działać asynchronicznie (w osobnym wątku/procesie lub przez Web Audio API w przeglądarce), aby detekcja nowego dźwięku (VAD) lub akcja użytkownika natychmiast przerywała odtwarzanie i czyściła kolejkę audio.
- Opóźnienia (Latency) i wybór modelu: Rozmowa głosowa staje się nienaturalna, gdy cisza trwa dłużej niż 1.5–2 sekundy. W API macie do wyboru m.in. Bielika 1.5B, 4.5B, 7B oraz GPT-OSS 20B. Przetestujcie szybkość odpowiedzi każdego z nich – mniejszy model (np. 4.5B lub 7B) może okazać się znacznie lepszy w rozmowie na żywo niż wolniejszy model 20B, o ile dobrze radzi sobie z wywoływaniem funkcji.
- Prompty przystosowane do TTS: LLM-y domyślnie generują długie wypowiedzi z wypunktowaniami i symbolami (np. 1500 PLN, **Karta zablokowana**). W prompcie systemowym wyraźnie nakażcie modelowi: „Odpowiadaj krótko, maksymalnie 1-2 zdaniami, w naturalnym języku mówionym, bez używania znaków specjalnych, gwiazdek i list”.
- Limity współdzielonego API: Ponieważ wszystkie zespoły korzystają z tej samej infrastruktury, zaimplementujcie obsługę błędów HTTP (np. 429 Too Many Requests lub timeouty) z prostym mechanizmem ponawiania (retry) lub eleganckim komunikatem głosowym („Przepraszam, system bankowy chwilowo nie odpowiada, spróbuj za moment”).
- UWAGA, ANTISPOOF: Wykorzystanie ANTISPOOF i nagrań MInDS-14: Wykorzystajcie 14 dostarczonych próbek WAV do przetestowania skuteczności ASR i klasyfikacji intencji na samym początku. Sprawdźcie też, jak działa REENGINEER_API_ANTISPOOF_FINAL.md – wplecenie go jako warstwy weryfikacji bezpieczeństwa (np. odrzucenie próby przelewu, jeśli wykryto syntetyczny głos) będzie świetnym wyróżnikiem podczas prezentacji.

API:
`GET /api/health: Prosty punkt kontrolny zwracający {"status": "ok"}, pozwalający błyskawicznie sprawdzić, czy serwer działa.`

`GET /api/state: Zwraca do przeglądarki aktualny stan konta oraz historię czatu w formacie JSON, aby interfejs mógł je wyświetlić na żywo.`

`POST /api/reset: Przywraca bank_state do stanu początkowego i czyści historię rozmowy (przydatne podczas wielokrotnego testowania tych samych scenariuszy).`

`POST /api/turn-text: Przyjmuje wpisany tekst z formularza, dopisuje go do historii i zwraca na sztywno zaprogramowaną odpowiedź (mock) wraz z aktualnym saldem oraz czasem wykonania (latency_ms).`

`POST /api/turn-audio: Przyjmuje plik dźwiękowy wysłany z mikrofonu w przeglądarce (UploadFile), odczytuje jego rozmiar w bajtach i na razie zwraca testowy komunikat potwierdzający odbiór (w miejsca komentarzy # TODO podepniecie później ASR, LLM i TTS).`

`Serwowanie strony głównej (GET / i /static): Udostępnia plik web/index.html bezpośrednio pod adresem głównym serwera ([http://127.0.0.1:8080/](http://127.0.0.1:8080/)).`
