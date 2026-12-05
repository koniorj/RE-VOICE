import asyncio
import base64
import logging
import time
from pathlib import Path

from fastapi import FastAPI, File, UploadFile
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from .audio.normalize import AudioError, ensure_wav16k
from .clients import asr as asr_client
from .clients import tts as tts_client
from .dialog.demo_dialog import DemoDialog

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s")
log = logging.getLogger("revoice")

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

# Tymczasowy rozmówca: rozumie wypowiedzi przez LLM, ale NIE zmienia bank_state (tylko odczyt).
# Gdy powstanie dialog/manager.py, podmieńcie obiekt w _reply_turn().
dialog = DemoDialog()


class TextTurnRequest(BaseModel):
    text: str
    speak: bool = True  # False: tylko tekst, bez syntezy mowy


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
    dialog.reset()
    return {"status": "reset_ok", "state": bank_state}


def _ms(t0: float) -> int:
    return round((time.perf_counter() - t0) * 1000)


def _speak(text: str, timings: dict, warnings: list):
    """Synteza mowy. Gdy TTS zawiedzie, zwraca None, a demo pokazuje sam tekst."""
    t0 = time.perf_counter()
    try:
        audio = tts_client.synthesize_text(text)
        return base64.b64encode(audio.wav).decode("ascii")
    except Exception as exc:  # noqa: BLE001 - demo ma nie padać, tylko zgłosić problem
        warnings.append(f"TTS: {exc}")
        log.warning("TTS nie zadziałało: %s", exc)
        return None
    finally:
        timings["tts_ms"] = _ms(t0)


def _finish(transcript: str, reply: str, intent: str, speak: bool, timings: dict, warnings: list, t0: float, model=None):
    if transcript:
        chat_history.append({"role": "user", "content": transcript})
    chat_history.append({"role": "assistant", "content": reply})
    audio_b64 = _speak(reply, timings, warnings) if speak else None
    log.info("tura: %r -> [%s] %r | %s", transcript, intent, reply, timings)
    return {
        "transcript": transcript,
        "reply": reply,
        "audio_base64": audio_b64,
        "state": bank_state,
        "latency_ms": _ms(t0),
        "timings": timings,
        "intent": intent,
        "model": model,
        "warnings": warnings,
    }


def _reply_turn(transcript: str, speak: bool, timings: dict, warnings: list, t0: float):
    result = dialog.respond(transcript, bank_state)
    timings["llm_ms"] = result.llm_ms
    if result.note:
        warnings.append(f"LLM: {result.note}")
    return _finish(transcript, result.reply, result.intent, speak, timings, warnings, t0, result.model)


def _process_text(text: str, speak: bool) -> dict:
    t0 = time.perf_counter()
    return _reply_turn(text.strip(), speak, {}, [], t0)


def _process_audio(audio_bytes: bytes) -> dict:
    t0 = time.perf_counter()
    timings, warnings = {}, []

    try:
        wav = ensure_wav16k(audio_bytes)
    except AudioError as exc:
        warnings.append(f"Audio: {exc}")
        return _finish("", "Nie dosłyszałam. Proszę powtórzyć.", "no_speech", True, timings, warnings, t0)

    t1 = time.perf_counter()
    try:
        transcript = asr_client.transcribe(wav).text
    except Exception as exc:  # noqa: BLE001
        warnings.append(f"ASR: {exc}")
        log.warning("ASR nie zadziałało: %s", exc)
        return _finish("", "Przepraszam, nie mogę teraz rozpoznać mowy. Spróbuj za moment.", "error", True, timings, warnings, t0)
    timings["asr_ms"] = _ms(t1)

    if not transcript:
        return _finish("", "Nie dosłyszałam. Proszę powtórzyć.", "no_speech", True, timings, warnings, t0)
    return _reply_turn(transcript, True, timings, warnings, t0)


@app.post("/api/turn-text")
async def turn_text(req: TextTurnRequest):
    """Endpoint do szybkiego testowania dialogu bez użycia mikrofonu."""
    return await asyncio.to_thread(_process_text, req.text, req.speak)


@app.post("/api/turn-audio")
async def turn_audio(file: UploadFile = File(...)):
    """Główny endpoint głosowy: nagranie (WAV) -> ASR -> rozumienie (LLM) -> odpowiedź -> TTS."""
    audio_bytes = await file.read()
    return await asyncio.to_thread(_process_audio, audio_bytes)


# Serwowanie frontendu z katalogu web/
WEB_DIR = Path(__file__).resolve().parents[2] / "web"
if WEB_DIR.exists():
    app.mount("/static", StaticFiles(directory=str(WEB_DIR)), name="static")

    @app.get("/")
    def index():
        return FileResponse(str(WEB_DIR / "index.html"))
