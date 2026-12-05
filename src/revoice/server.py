import asyncio
import base64
import os
import logging
import time
from datetime import datetime
from pathlib import Path

from fastapi import FastAPI, File, UploadFile
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from .audio.normalize import AudioError, ensure_wav16k
from .clients import asr as asr_client
from .clients import tts as tts_client
from .bank.demo import DEMO_CUSTOMER_ID, create_demo_bank, snapshot
from .dialog.demo_dialog import DemoDialog
from .dialog.responses import greeting

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s")
log = logging.getLogger("revoice")

app = FastAPI(title="RE:VOICE Banking Assistant")

# Bank to klasy z src/revoice/bank (BankService). Klient demo powstaje w bank/demo.py.
# BANK_READ_ONLY=1 w .env: asystent rozumie polecenia, ale po "tak" niczego nie zmienia w banku.
READ_ONLY = os.getenv("BANK_READ_ONLY", "").lower() in ("1", "true", "yes")

bank = create_demo_bank()
dialog = DemoDialog(bank, DEMO_CUSTOMER_ID, read_only=READ_ONLY)
chat_history = [{"role": "assistant", "content": greeting()}]
operation_log = []  # przebieg tur dialogu widoczny w panelu demo


def current_state() -> dict:
    state = snapshot(bank, DEMO_CUSTOMER_ID)
    pending, last = dialog.ops.pending, dialog.ops.last
    state["pending_operation"] = pending.summary if pending else None
    state["last_operation"] = f"{last.summary}: {last.status}" if last else None
    return state


class TextTurnRequest(BaseModel):
    text: str
    speak: bool = True  # False: tylko tekst, bez syntezy mowy


@app.get("/api/health")
def health():
    return {"status": "ok"}


@app.get("/api/state")
def get_state():
    return {"state": current_state(), "history": chat_history, "log": operation_log}


@app.post("/api/reset")
def reset_state():
    global bank, dialog, chat_history, operation_log
    bank = create_demo_bank()
    dialog = DemoDialog(bank, DEMO_CUSTOMER_ID, read_only=READ_ONLY)
    chat_history = [{"role": "assistant", "content": greeting()}]
    operation_log = []
    return {"status": "reset_ok", "state": current_state()}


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


@app.get("/api/greeting")
async def get_greeting():
    """Zwraca nagranie powitania do jednorazowego odtworzenia przy starcie panelu."""
    timings, warnings = {}, []
    text = chat_history[0]["content"] if chat_history else greeting()
    return {"reply": text, "audio_base64": await asyncio.to_thread(_speak, text, timings, warnings), "warnings": warnings}


def _finish(transcript: str, reply: str, intent: str, speak: bool, timings: dict, warnings: list, t0: float, model=None):
    if transcript:
        chat_history.append({"role": "user", "content": transcript})
    chat_history.append({"role": "assistant", "content": reply})
    operation_log.append(
        {"time": datetime.now().strftime("%H:%M:%S"), "function": intent, "result": reply}
    )
    audio_b64 = _speak(reply, timings, warnings) if speak else None
    log.info("tura: %r -> [%s] %r | %s", transcript, intent, reply, timings)
    return {
        "transcript": transcript,
        "reply": reply,
        "audio_base64": audio_b64,
        "state": current_state(),
        "latency_ms": _ms(t0),
        "timings": timings,
        "intent": intent,
        "model": model,
        "warnings": warnings,
    }


def _reply_turn(transcript: str, speak: bool, timings: dict, warnings: list, t0: float):
    result = dialog.respond(transcript)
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
