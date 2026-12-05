import asyncio
import base64
import os
import logging
import re
import time
import uuid
from datetime import datetime
from pathlib import Path

from fastapi import FastAPI, File, HTTPException, UploadFile
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from .audio.normalize import AudioError, ensure_wav16k, trim_quiet_edges
from .clients import asr as asr_client
from .clients import tts as tts_client
from .bank.demo import DEMO_CUSTOMER_ID, create_demo_bank, snapshot
from .dialog.demo_dialog import DemoDialog
from .dialog.i18n import msg
from .dialog.operations import MAX_PIN_ATTEMPTS
from .dialog.responses import greeting

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s")
log = logging.getLogger("revoice")

app = FastAPI(title="RE:VOICE Banking Assistant")

# Bank to klasy z src/revoice/bank (BankService). Klient demo powstaje w bank/demo.py.
# BANK_READ_ONLY=1 w .env: asystent rozumie polecenia, ale po "tak" niczego nie zmienia w banku.
READ_ONLY = os.getenv("BANK_READ_ONLY", "").lower() in ("1", "true", "yes")

bank = create_demo_bank()
dialog = DemoDialog(bank, DEMO_CUSTOMER_ID, read_only=READ_ONLY)
chat_history = []
operation_log = []  # przebieg tur dialogu widoczny w panelu demo


def current_state() -> dict:
    state = snapshot(bank, DEMO_CUSTOMER_ID)
    pending, last = dialog.ops.pending, dialog.ops.last
    state["pending_operation"] = pending.summary if pending else None
    state["last_operation"] = f"{last.summary}: {last.status}" if last else None
    # Operacja czeka na PIN: UI pokazuje okienko (PIN wpisuje się ręcznie, nigdy nie trafia do LLM ani do logów).
    state["pin_required"] = (
        {"summary": pending.summary, "attempts_left": MAX_PIN_ATTEMPTS - dialog.ops.pin_failures}
        if pending and pending.needs_pin
        else None
    )
    return state


class PinRequest(BaseModel):
    pin: str = ""
    cancel: bool = False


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
    chat_history = []
    operation_log = []
    return {"status": "reset_ok", "state": current_state()}


def _ms(t0: float) -> int:
    return round((time.perf_counter() - t0) * 1000)


# Kolejne fragmenty odpowiedzi (po pierwszym zdaniu) czekają tu na pobranie przez przeglądarkę.
TTS_JOBS: dict[str, tuple[float, list]] = {}
TTS_JOB_TTL_S = 300
CHUNK_WAIT_S = 60


def _b64(wav: bytes) -> str:
    return base64.b64encode(wav).decode("ascii")


def _speak(text: str, timings: dict, warnings: list, lang: str = "pl"):
    """Synteza mowy z odtwarzaniem po kawałkach.

    Zwraca (audio pierwszego zdania, opis kolejnych fragmentów lub None). Pierwszy dźwięk jest gotowy
    po jednym zdaniu, nie po całej odpowiedzi; resztę syntezuje pula w tle. Gdy TTS zawiedzie,
    zwraca (None, None) i demo pokazuje sam tekst.
    """
    t0 = time.perf_counter()
    try:
        futures = tts_client.start_speech(text, lang)
        first = _b64(futures[0].result(timeout=CHUNK_WAIT_S))
        nxt = None
        if len(futures) > 1:
            now = time.time()
            for key in [k for k, (ts, _) in TTS_JOBS.items() if now - ts > TTS_JOB_TTL_S]:
                TTS_JOBS.pop(key, None)
            job = uuid.uuid4().hex
            TTS_JOBS[job] = (now, futures)
            nxt = {"job": job, "count": len(futures)}
        return first, nxt
    except Exception as exc:  # noqa: BLE001 - demo ma nie padać, tylko zgłosić problem
        warnings.append(f"TTS: {exc}")
        log.warning("TTS nie zadziałało: %s", exc)
        return None, None
    finally:
        timings["tts_ms"] = _ms(t0)


@app.get("/api/tts-chunk/{job}/{index}")
async def tts_chunk(job: str, index: int):
    """Kolejny fragment odpowiedzi (index od 1); czeka, aż synteza go skończy."""
    entry = TTS_JOBS.get(job)
    if entry is None or not 0 < index < len(entry[1]):
        raise HTTPException(status_code=404, detail="Nie ma takiego fragmentu audio.")
    try:
        wav = await asyncio.to_thread(entry[1][index].result, CHUNK_WAIT_S)
    except Exception as exc:  # noqa: BLE001
        log.warning("TTS fragment %s/%s: %s", job, index, exc)
        raise HTTPException(status_code=502, detail=f"TTS: {exc}")
    return {"audio_base64": _b64(wav), "last": index == len(entry[1]) - 1}


@app.get("/api/greeting")
async def get_greeting():
    """Zwraca nagranie powitania do jednorazowego odtworzenia przy starcie panelu."""
    timings, warnings = {}, []
    text = chat_history[0]["content"] if chat_history else greeting()
    audio = await asyncio.to_thread(_greeting_audio, text, timings, warnings)
    return {"reply": text, "audio_base64": audio, "warnings": warnings}


def _greeting_audio(text: str, timings: dict, warnings: list):
    """Powitanie jest zawsze to samo, więc po pierwszym razie wraca z pamięci podręcznej TTS."""
    try:
        futures = tts_client.start_speech(text, "pl")
        return _b64(tts_client.concat_wavs([f.result(timeout=CHUNK_WAIT_S) for f in futures]))
    except Exception as exc:  # noqa: BLE001
        warnings.append(f"TTS: {exc}")
        return None


def _finish(transcript: str, reply: str, intent: str, speak: bool, timings: dict, warnings: list, t0: float, model=None, lang: str = "pl", topic: str | None = None):
    if transcript:
        chat_history.append({"role": "user", "content": transcript})
    chat_history.append({"role": "assistant", "content": reply})
    operation_log.append(
        {"time": datetime.now().strftime("%H:%M:%S"), "function": intent, "result": reply}
    )
    audio_b64, audio_next = _speak(reply, timings, warnings, lang) if speak else (None, None)
    log.info("tura: %r -> [%s] %r | %s", transcript, intent, reply, timings)
    return {
        "transcript": transcript,
        "reply": reply,
        "audio_base64": audio_b64,
        "audio_next": audio_next,  # {"job", "count"}: kolejne fragmenty pod /api/tts-chunk/{job}/{i}
        "lang": lang,
        "state": current_state(),
        "latency_ms": _ms(t0),
        "timings": timings,
        "intent": intent,
        "topic": topic,
        "model": model,
        "warnings": warnings,
    }


def _reply_turn(transcript: str, speak: bool, timings: dict, warnings: list, t0: float, asr_lang: str | None = None):
    result = dialog.respond(transcript, asr_lang)
    timings["llm_ms"] = result.llm_ms
    if result.note:
        warnings.append(f"LLM: {result.note}")
    return _finish(transcript, result.reply, result.intent, speak, timings, warnings, t0, result.model, result.lang, result.topic)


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
        return _finish("", msg(dialog.lang, "no_speech"), "no_speech", True, timings, warnings, t0, lang=dialog.lang)

    t1 = time.perf_counter()
    try:
        result = asr_client.transcribe(wav)  # ASR_LANGUAGE=auto: model sam rozpoznaje polski i angielski
        detected = getattr(result, "language", None)
        loop = re.compile(r"(\w{1,4})\1{9,}", re.IGNORECASE)
        if loop.search(result.text):
            warnings.append("ASR: powtarzające się sylaby, ponowiono rozpoznawanie.")
            detected = detected if detected in ("pl", "en") else dialog.lang
            result = asr_client.transcribe(trim_quiet_edges(wav), language=detected)
        elif detected and detected not in ("pl", "en"):
            # Krótkie polskie wypowiedzi bywają rozpoznane jako inny język; ponawiamy z polskim.
            result = asr_client.transcribe(trim_quiet_edges(wav), language="pl")
            detected = "pl"
        transcript = "" if loop.search(result.text) else result.text
    except Exception as exc:  # noqa: BLE001
        warnings.append(f"ASR: {exc}")
        log.warning("ASR nie zadziałało: %s", exc)
        return _finish("", msg(dialog.lang, "asr_error"), "error", True, timings, warnings, t0, lang=dialog.lang)
    timings["asr_ms"] = _ms(t1)

    if not transcript:
        return _finish("", msg(dialog.lang, "no_speech"), "no_speech", True, timings, warnings, t0, lang=dialog.lang)
    return _reply_turn(transcript, True, timings, warnings, t0, detected)


@app.post("/api/turn-text")
async def turn_text(req: TextTurnRequest):
    """Endpoint do szybkiego testowania dialogu bez użycia mikrofonu."""
    return await asyncio.to_thread(_process_text, req.text, req.speak)


@app.post("/api/pin")
async def submit_pin(req: PinRequest):
    """Zatwierdzenie oczekującej operacji kodem PIN (albo jej anulowanie). PIN nie jest logowany ani zapisywany."""
    return await asyncio.to_thread(_process_pin, req)


def _process_pin(req: PinRequest) -> dict:
    t0 = time.perf_counter()
    if req.cancel:
        result = dialog.cancel_pending()
    elif not re.fullmatch(r"\d{4}", req.pin or ""):
        raise HTTPException(status_code=422, detail="PIN musi składać się z 4 cyfr.")
    else:
        result = dialog.submit_pin(req.pin)
    # Błędny PIN nie jest czytany na głos (tylko komunikat w oknie i na czacie); reszta jak zwykła tura.
    out = _finish("", result.reply, result.intent, result.intent != "pin_wrong", {}, [], t0, lang=result.lang)
    out["pin_ok"] = result.intent == "pin_ok"
    return out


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
