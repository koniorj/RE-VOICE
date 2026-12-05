import time
from pathlib import Path
from fastapi import FastAPI, UploadFile, File
from fastapi.staticfiles import StaticFiles
from fastapi.responses import FileResponse, JSONResponse
from pydantic import BaseModel

app = FastAPI(title="RE:VOICE Banking Assistant")

# Tymczasowy stan w pamięci (docelowo przeniesiecie to do src/revoice/bank/service.py)
INITIAL_STATE = {
    "user": "Jan Kowalski",
    "balance": 4500.50,
    "currency": "PLN",
    "cards": {
        "debit": {"name": "Karta debetowa", "last4": "4321", "status": "ACTIVE"},
        "credit": {"name": "Karta kredytowa", "last4": "8765", "status": "ACTIVE"},
    },
    "transactions": [
        {"title": "Sklep spożywczy", "amount": -124.50, "date": "2026-12-04"},
        {"title": "Wynagrodzenie", "amount": 5200.00, "date": "2026-12-01"},
    ],
    "last_action": "System uruchomiony"
}

bank_state = INITIAL_STATE.copy()
chat_history = []


class TextTurnRequest(BaseModel):
    text: str


@app.get("/api/health")
def health():
    return {"status": "ok"}


@app.get("/api/state")
def get_state():
    return {"state": bank_state, "history": chat_history}


@app.post("/api/reset")
def reset_state():
    global bank_state, chat_history
    bank_state = {
        **INITIAL_STATE,
        "cards": {k: v.copy() for k, v in INITIAL_STATE["cards"].items()},
        "transactions": [t.copy() for t in INITIAL_STATE["transactions"]],
    }
    chat_history = []
    return {"status": "reset_ok", "state": bank_state}


@app.post("/api/turn-text")
def turn_text(req: TextTurnRequest):
    """Endpoint do szybkiego testowania logiki dialogu bez użycia mikrofonu."""
    t0 = time.time()
    chat_history.append({"role": "user", "content": req.text})

    # MOCK odpowiedzi (tutaj Osoba 2 podepnie dialog/manager.py)
    reply = f"Odebrałem wiadomość: {req.text}. Twoje saldo to {bank_state['balance']} złotych."
    chat_history.append({"role": "assistant", "content": reply})

    return {
        "transcript": req.text,
        "reply": reply,
        "audio_base64": None,  # Tutaj Osoba 3 podepnie WAV z TTS
        "state": bank_state,
        "latency_ms": round((time.time() - t0) * 1000)
    }


@app.post("/api/turn-audio")
async def turn_audio(file: UploadFile = File(...)):
    """Główny endpoint głosowy: przyjmuje nagranie z frontendu."""
    t0 = time.time()
    audio_bytes = await file.read()

    # 1. TODO (Osoba 3): normalize.py -> konwersja na WAV PCM 16-bit
    # 2. TODO (Osoba 3): clients/asr.py -> transkrypcja
    mock_transcript = f"[Odebrano {len(audio_bytes)} bajtów audio]"

    # 3. TODO (Osoba 2): dialog/manager.py -> decyzja LLM + operacja na bank_state
    mock_reply = "Słyszę Cię wyraźnie. Backend działa poprawnie."

    # 4. TODO (Osoba 3): clients/tts.py -> synteza mowy do WAV
    return {
        "transcript": mock_transcript,
        "reply": mock_reply,
        "audio_base64": None,
        "state": bank_state,
        "latency_ms": round((time.time() - t0) * 1000)
    }


# Serwowanie frontendu z katalogu web/
WEB_DIR = Path(__file__).resolve().parents[2] / "web"
if WEB_DIR.exists():
    app.mount("/static", StaticFiles(directory=str(WEB_DIR)), name="static")

    @app.get("/")
    def index():
        return FileResponse(str(WEB_DIR / "index.html"))