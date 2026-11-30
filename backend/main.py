"""VoiceSahay backend (FastAPI). It
  1. serves the web page (../frontend)
  2. owns the conversation (dialog.py) and hides ASR / LLM / TTS providers behind /api/*
  3. loads the OmniVoice model ONCE at start-up (tts.py)
"""
import asyncio
import json
import logging
import uuid
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, Response
from fastapi.staticfiles import StaticFiles

from . import asr, dialog, llm, tts

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s: %(message)s")
ROOT = Path(__file__).resolve().parent.parent


@asynccontextmanager
async def lifespan(_app):
    tts.engine.start()          # returns immediately; the model loads in a background thread
    asyncio.create_task(llm.verify())      # is the LLM key accepted? does the model exist? (logged + shown in the page)
    yield


app = FastAPI(title="VoiceSahay", lifespan=lifespan)


@app.get("/api/health")
def health():
    return {"ok": True}


@app.get("/api/llm/test")
async def llm_test():
    """Open http://localhost:3000/api/llm/test to check that your API keys really work."""
    results = await llm.test()
    return {"configured": bool(results), "results": results,
            "hint": None if results else "No LLM key set. Put GEMINI_API_KEY=... in .env and restart."}


@app.get("/api/config")
def config():
    models = llm.info()
    t = tts.engine.info()
    notes = []
    if not asr.configured():
        notes.append("WISPR_API_KEY not set - using browser speech recognition")
    if not models:
        notes.append("No LLM key set (GEMINI_API_KEY / GROQ_API_KEY) - demo mode with simple rules")
    if t["status"] != "ready":
        notes.append("OmniVoice: " + (t["detail"] or t["status"]))
    return {"asr": "wispr" if asr.configured() else "browser", "llm": models, "tts": t, "notes": notes}


@app.post("/api/session")
async def start_session(request: Request):
    body = await request.json()
    s, reply = dialog.new_session(body["fields"], body.get("language", "en"))
    if tts.engine.status == "ready":    # pre-generate the opening line while the page is still loading
        asyncio.create_task(tts.engine.warm(s.lang, [reply]))
    return {"session": s.id, "reply": reply, "state": dialog.snapshot(s), "source": "rules"}


@app.post("/api/session/{sid}/turn")
async def session_turn(sid: str, request: Request):
    s = dialog.SESSIONS.get(sid)
    if not s:
        return JSONResponse({"error": "session expired - please start again"}, status_code=404)
    body = await request.json()
    return await dialog.turn(s, body.get("text", ""), body.get("event", ""))


@app.post("/api/transcribe")
async def transcribe(request: Request):
    if not asr.configured():
        return JSONResponse({"error": "WISPR_API_KEY not set"}, status_code=501)
    body = await request.json()
    try:
        return {"text": await asr.transcribe(body["audio"], body.get("language", "en"))}
    except Exception as e:  # noqa: BLE001
        return JSONResponse({"error": f"Wispr Flow request failed: {e}"}, status_code=502)


@app.post("/api/tts")
async def speak(request: Request):
    body = await request.json()
    try:
        wav = await tts.engine.synthesize(body["text"], body.get("language", "en"))
        return Response(wav, media_type="audio/wav", headers={"Cache-Control": "no-store"})
    except tts.NotReady as e:
        return JSONResponse({"error": f"OmniVoice not ready ({e})"}, status_code=503)
    except Exception as e:  # noqa: BLE001
        logging.getLogger("voicesahay.tts").exception("TTS failed for %r (%s)", body.get("text", "")[:40], body.get("language"))
        return JSONResponse({"error": f"OmniVoice failed: {e}"}, status_code=500)


@app.post("/api/submit")
async def submit(request: Request):
    """Used when someone fills the form by hand and presses the Submit button."""
    body = await request.json()
    ref = "VS-" + uuid.uuid4().hex[:6].upper()
    (ROOT / "data").mkdir(exist_ok=True)
    with open(ROOT / "data" / "submissions.jsonl", "a", encoding="utf-8") as f:
        f.write(json.dumps({"ref": ref, **body["data"]}, ensure_ascii=False) + "\n")
    return {"ref": ref}


app.mount("/", StaticFiles(directory=ROOT / "frontend", html=True), name="frontend")
