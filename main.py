import os
import json
from datetime import datetime
from typing import List, Optional

from fastapi import FastAPI, Depends, HTTPException, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from database import Transcription, init_db, get_db

init_db()

app = FastAPI(
    title="Procucev Real-Time Multilingual Speech-to-Text Service",
    description="Real-time multilingual transcription with FastAPI WebSockets, Gemini API support, and PostgreSQL CRUD.",
    version="1.0.0",
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


class TranscriptionCreate(BaseModel):
    title: str = Field(default="Live Speech Session", max_length=200)
    language: str = Field(default="en-IN / hi-IN", max_length=50)
    transcript_text: str = Field(..., min_length=1)
    engine_used: str = Field(default="WebSpeech + FastAPI WebSocket", max_length=80)
    duration_seconds: int = Field(default=0, ge=0)


class TranscriptionUpdate(BaseModel):
    title: Optional[str] = Field(default=None, max_length=200)
    language: Optional[str] = Field(default=None, max_length=50)
    transcript_text: Optional[str] = Field(default=None, min_length=1)


class TranscriptionOut(BaseModel):
    id: int
    title: str
    language: str
    transcript_text: str
    engine_used: str
    duration_seconds: int
    created_at: datetime
    updated_at: datetime

    class Config:
        from_attributes = True


def refine_multilingual_with_gemini(raw_text: str, language: str) -> str:
    """
    Optional server-side Gemini API refinement/transcription cleanup for mixed-language speech
    (e.g., Hindi + English or Tamil + English). Falls back cleanly to raw_text if GEMINI_API_KEY is unset.
    """
    api_key = os.getenv("GEMINI_API_KEY", "").strip()
    if not api_key or not raw_text.strip():
        return raw_text
    try:
        from google import genai
        client = genai.Client(api_key=api_key)
        prompt = (
            f"Clean punctuation and preserve exact multilingual words ({language}) "
            f"without translating or inventing words:\n\n{raw_text}"
        )
        resp = client.models.generate_content(model="gemini-2.5-flash", contents=prompt)
        return (resp.text or raw_text).strip()
    except Exception:
        return raw_text


@app.get("/api/health")
def health():
    return {
        "status": "ok",
        "gemini_enabled": bool(os.getenv("GEMINI_API_KEY", "").strip()),
        "database": "postgresql" if "postgres" in os.getenv("DATABASE_URL", "") else "sqlite",
    }


@app.post("/api/transcriptions", response_model=TranscriptionOut, status_code=201)
def create_transcription(payload: TranscriptionCreate, db: Session = Depends(get_db)):
    item = Transcription(
        title=payload.title.strip() or "Live Speech Session",
        language=payload.language,
        transcript_text=payload.transcript_text.strip(),
        engine_used=payload.engine_used,
        duration_seconds=payload.duration_seconds,
    )
    db.add(item)
    db.commit()
    db.refresh(item)
    return item


@app.get("/api/transcriptions", response_model=List[TranscriptionOut])
def list_transcriptions(q: Optional[str] = None, db: Session = Depends(get_db)):
    query = db.query(Transcription).order_by(Transcription.created_at.desc())
    items = query.all()
    if q:
        q_low = q.strip().lower()
        items = [
            i for i in items
            if q_low in i.title.lower() or q_low in i.transcript_text.lower() or q_low in i.language.lower()
        ]
    return items


@app.get("/api/transcriptions/{item_id}", response_model=TranscriptionOut)
def get_transcription(item_id: int, db: Session = Depends(get_db)):
    item = db.query(Transcription).filter(Transcription.id == item_id).first()
    if not item:
        raise HTTPException(status_code=404, detail="Transcription not found")
    return item


@app.put("/api/transcriptions/{item_id}", response_model=TranscriptionOut)
def update_transcription(item_id: int, payload: TranscriptionUpdate, db: Session = Depends(get_db)):
    item = db.query(Transcription).filter(Transcription.id == item_id).first()
    if not item:
        raise HTTPException(status_code=404, detail="Transcription not found")
    if payload.title is not None:
        item.title = payload.title.strip()
    if payload.language is not None:
        item.language = payload.language
    if payload.transcript_text is not None:
        item.transcript_text = payload.transcript_text.strip()
    db.commit()
    db.refresh(item)
    return item


@app.delete("/api/transcriptions/{item_id}")
def delete_transcription(item_id: int, db: Session = Depends(get_db)):
    item = db.query(Transcription).filter(Transcription.id == item_id).first()
    if not item:
        raise HTTPException(status_code=404, detail="Transcription not found")
    db.delete(item)
    db.commit()
    return {"deleted": True, "id": item_id}


@app.websocket("/ws/transcribe")
async def websocket_transcribe(websocket: WebSocket):
    """
    Real-time bidirectional WebSocket endpoint.
    Receives live speech chunks/interim transcripts from the browser and echoes/refines
    them in real time, optionally persisting final transcripts to the database.
    """
    await websocket.accept()
    try:
        while True:
            raw = await websocket.receive_text()
            data = json.loads(raw)
            msg_type = data.get("type", "chunk")
            text = data.get("text", "")
            language = data.get("language", "en-IN / hi-IN")

            if msg_type == "interim":
                await websocket.send_text(json.dumps({
                    "type": "interim_ack",
                    "text": text,
                    "language": language,
                }))
            elif msg_type == "final":
                refined = refine_multilingual_with_gemini(text, language)
                await websocket.send_text(json.dumps({
                    "type": "final_transcript",
                    "text": refined,
                    "language": language,
                }))
    except WebSocketDisconnect:
        pass


frontend_dir = os.path.join(os.path.dirname(__file__), "..", "frontend")
if os.path.isdir(frontend_dir):
    @app.get("/")
    def serve_index():
        return FileResponse(os.path.join(frontend_dir, "index.html"))
    app.mount("/static", StaticFiles(directory=frontend_dir), name="static")
