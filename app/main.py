import asyncio
import json
import os
import time
from typing import Optional

from dotenv import load_dotenv
from fastapi import Depends, FastAPI, HTTPException, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from google import genai
from google.genai import types
from pydantic import BaseModel
from sqlalchemy.orm import Session

from .db import Base, SessionLocal, Transcription, engine, get_db

load_dotenv()
Base.metadata.create_all(bind=engine)

app = FastAPI(title="VoiceScribe")

SAMPLE_RATE = 16000
CHUNK_BYTES = 3200  # 100 ms of 16 kHz, 16-bit mono audio (size Gemini recommends)
GEMINI_MODEL = os.getenv("GEMINI_MODEL", "gemini-3.5-transcribe-live")

# Language hints for Gemini. Empty list = automatic detection (handles code-switching).
LANG_CODES = {
    "auto": [],
    "hi": ["hi-IN", "en-IN"],  # Hindi + English
    "en": ["en-IN"],
}

_client = None


def get_client():
    global _client
    if _client is None:
        key = os.getenv("GEMINI_API_KEY")
        if not key:
            raise RuntimeError("GEMINI_API_KEY is missing. Add it to your .env file.")
        _client = genai.Client(
            api_key=key,
            http_options=types.HttpOptions(api_version="v1beta"),
        )
    return _client


# ---------------- Real-time WebSocket (browser <-> server <-> Gemini Live) ----------------
@app.websocket("/ws/transcribe")
async def ws_transcribe(ws: WebSocket, lang: str = "auto"):
    await ws.accept()
    if lang not in LANG_CODES:
        lang = "auto"

    finals: list[str] = []
    state = {"interim": "", "last": time.time()}
    total_bytes = 0

    async def push():
        await ws.send_json({"type": "partial", "final": " ".join(finals), "interim": state["interim"]})

    try:
        config = types.LiveConnectConfig(
            response_modalities=["TEXT"],
            input_audio_transcription=types.AudioTranscriptionConfig(language_codes=LANG_CODES[lang]),
        )
        async with get_client().aio.live.connect(model=GEMINI_MODEL, config=config) as session:

            async def receiver():
                while True:
                    async for resp in session.receive():
                        sc = resp.server_content
                        if not sc:
                            continue
                        changed = False
                        if sc.interim_input_transcription and sc.interim_input_transcription.text:
                            state["interim"] = sc.interim_input_transcription.text
                            changed = True
                        if sc.input_transcription and sc.input_transcription.text:
                            finals.append(sc.input_transcription.text.strip())
                            state["interim"] = ""
                            changed = True
                        if changed:
                            state["last"] = time.time()
                            await push()
                    await asyncio.sleep(0.05)

            rx = asyncio.create_task(receiver())

            # Forward microphone audio to Gemini until the user presses stop
            while True:
                msg = await ws.receive()
                if msg.get("bytes"):
                    data = msg["bytes"]
                    total_bytes += len(data)
                    for i in range(0, len(data), CHUNK_BYTES):
                        await session.send_realtime_input(
                            audio=types.Blob(data=data[i:i + CHUNK_BYTES], mime_type="audio/pcm;rate=16000")
                        )
                elif msg.get("text"):
                    if json.loads(msg["text"]).get("type") == "stop":
                        break
                elif msg.get("type") == "websocket.disconnect":
                    rx.cancel()
                    return

            # Tell Gemini the audio ended, then wait briefly for the last transcript
            await session.send_realtime_input(audio_stream_end=True)
            t0 = time.time()
            while True:
                now = time.time()
                if now - max(state["last"], t0) > 1.5 or now - t0 > 6:
                    break
                await asyncio.sleep(0.2)
            rx.cancel()
            if rx.done() and not rx.cancelled() and rx.exception():
                raise rx.exception()

        if state["interim"]:  # keep any text that was never finalized
            finals.append(state["interim"])
        text = " ".join(t for t in finals if t).strip()
        item = None
        if text:
            with SessionLocal() as db:
                row = Transcription(
                    title=" ".join(text.split()[:6]), text=text, language=lang,
                    duration=total_bytes / 2 / SAMPLE_RATE,
                )
                db.add(row)
                db.commit()
                db.refresh(row)
                item = row.to_dict()
        await ws.send_json({"type": "final", "item": item})
        await ws.close()
    except WebSocketDisconnect:
        pass
    except Exception as e:
        print("Gemini error:", repr(e))
        try:
            await ws.send_json({"type": "error", "message": str(e)[:300]})
            await ws.close()
        except Exception:
            pass


# ---------------- CRUD API ----------------
class TranscriptIn(BaseModel):
    title: Optional[str] = None
    text: str
    language: Optional[str] = "auto"


class TranscriptUpdate(BaseModel):
    title: Optional[str] = None
    text: Optional[str] = None
    language: Optional[str] = None


@app.get("/api/transcriptions")
def list_items(q: str = "", db: Session = Depends(get_db)):
    query = db.query(Transcription)
    if q:
        like = f"%{q}%"
        query = query.filter(Transcription.text.ilike(like) | Transcription.title.ilike(like))
    return [r.to_dict() for r in query.order_by(Transcription.created_at.desc()).all()]


@app.post("/api/transcriptions", status_code=201)
def create_item(body: TranscriptIn, db: Session = Depends(get_db)):
    row = Transcription(
        title=body.title or " ".join(body.text.split()[:6]) or "Untitled",
        text=body.text, language=body.language or "auto",
    )
    db.add(row)
    db.commit()
    db.refresh(row)
    return row.to_dict()


@app.get("/api/transcriptions/{item_id}")
def get_item(item_id: int, db: Session = Depends(get_db)):
    row = db.get(Transcription, item_id)
    if not row:
        raise HTTPException(404, "Not found")
    return row.to_dict()


@app.put("/api/transcriptions/{item_id}")
def update_item(item_id: int, body: TranscriptUpdate, db: Session = Depends(get_db)):
    row = db.get(Transcription, item_id)
    if not row:
        raise HTTPException(404, "Not found")
    for k, v in body.model_dump(exclude_none=True).items():
        setattr(row, k, v)
    db.commit()
    db.refresh(row)
    return row.to_dict()


@app.delete("/api/transcriptions/{item_id}")
def delete_item(item_id: int, db: Session = Depends(get_db)):
    row = db.get(Transcription, item_id)
    if not row:
        raise HTTPException(404, "Not found")
    db.delete(row)
    db.commit()
    return {"ok": True}


# ---------------- Frontend ----------------
app.mount("/static", StaticFiles(directory="static"), name="static")


@app.get("/")
def index():
    return FileResponse("static/index.html")