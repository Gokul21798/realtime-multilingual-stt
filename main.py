import os
import json
import uuid
import asyncio
from typing import Optional

from fastapi import FastAPI, HTTPException, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field

from database import (
    init_db,
    use_postgres,
    ensure_session,
    get_session_with_segments,
    list_sessions,
    update_session_meta,
    update_segment_text,
    delete_session,
)
from queue_worker import queue_worker
from stt_engine import process_audio_chunk, translate_and_refine_text, gemini_quota_status

init_db()

app = FastAPI(
    title="Procucev Real-Time Multilingual STT & Translation Studio",
    description="Concurrent WebSocket STT + Target-Language Translation with Async Queue, Idempotent PostgreSQL Storage & Auto-Resume.",
    version="2.0.0",
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.on_event("startup")
async def on_startup():
    queue_worker.start()


@app.on_event("shutdown")
async def on_shutdown():
    await queue_worker.stop()


class SessionCreate(BaseModel):
    session_id: Optional[str] = None
    title: str = Field(default="Live Multilingual Session", max_length=200)
    input_language: str = Field(default="auto", max_length=50)
    target_language: str = Field(default="English", max_length=50)


class SessionUpdate(BaseModel):
    title: Optional[str] = Field(default=None, max_length=200)
    target_language: Optional[str] = Field(default=None, max_length=50)
    status: Optional[str] = Field(default=None, max_length=30)


class SegmentUpdate(BaseModel):
    translated_text: str = Field(..., min_length=1)


class ManualSegmentCreate(BaseModel):
    title: str = Field(default="Live Multilingual Session", max_length=200)
    input_language: str = Field(default="auto", max_length=50)
    target_language: str = Field(default="English", max_length=50)
    text: str = Field(..., min_length=1)


@app.get("/health")
@app.get("/api/health")
def health():
    return {
        "status": "ok",
        "gemini_enabled": bool(os.getenv("GEMINI_API_KEY", "").strip()),
        "database": "postgresql" if use_postgres() else "sqlite",
        "queue": queue_worker.metrics(),
    }


@app.get("/api/metrics")
def metrics():
    return {
        "database": "postgresql" if use_postgres() else "sqlite",
        "gemini_enabled": bool(os.getenv("GEMINI_API_KEY", "").strip()),
        **gemini_quota_status(),
        **queue_worker.metrics(),
    }


@app.post("/api/sessions", status_code=201)
def create_session(payload: SessionCreate):
    sid = payload.session_id or str(uuid.uuid4())
    ensure_session(
        session_id=sid,
        title=payload.title,
        input_language=payload.input_language,
        target_language=payload.target_language,
    )
    return get_session_with_segments(sid)


@app.get("/api/sessions")
def get_all_sessions(q: Optional[str] = None):
    return list_sessions(q=q)


@app.get("/api/sessions/{session_id}")
def get_one_session(session_id: str):
    sess = get_session_with_segments(session_id)
    if not sess:
        raise HTTPException(status_code=404, detail="Session not found")
    return sess


@app.put("/api/sessions/{session_id}")
def edit_session(session_id: str, payload: SessionUpdate):
    sess = update_session_meta(
        session_id=session_id,
        title=payload.title,
        target_language=payload.target_language,
        status=payload.status,
    )
    if not sess:
        raise HTTPException(status_code=404, detail="Session not found")
    return sess


@app.delete("/api/sessions/{session_id}")
def remove_session(session_id: str):
    if not delete_session(session_id):
        raise HTTPException(status_code=404, detail="Session not found")
    return {"deleted": True, "session_id": session_id}


@app.put("/api/segments/{segment_id}")
def edit_segment(segment_id: int, payload: SegmentUpdate):
    seg = update_segment_text(segment_id=segment_id, translated_text=payload.translated_text)
    if not seg:
        raise HTTPException(status_code=404, detail="Segment not found")
    return seg


@app.post("/api/sessions/{session_id}/segments", status_code=201)
async def add_manual_segment(session_id: str, payload: ManualSegmentCreate):
    queue_worker.start()
    existing = get_session_with_segments(session_id)
    seq = (existing["segments"][-1]["sequence_num"] + 1) if (existing and existing["segments"]) else 1
    result = await asyncio.to_thread(
        translate_and_refine_text,
        payload.text,
        payload.input_language,
        payload.target_language,
    )
    idem_key = f"{session_id}:{seq}:{uuid.uuid4().hex[:8]}"
    await queue_worker.enqueue({
        "session_id": session_id,
        "sequence_num": seq,
        "idempotency_key": idem_key,
        "original_text": result["original_text"],
        "translated_text": result["translated_text"],
        "detected_language": result["detected_language"],
        "latency_ms": result["latency_ms"],
        "title": payload.title,
        "input_language": payload.input_language,
        "target_language": payload.target_language,
    })
    await queue_worker.queue.join()
    return get_session_with_segments(session_id)


@app.websocket("/ws/transcribe/{session_id}")
async def websocket_transcribe(websocket: WebSocket, session_id: str):
    """
    Resilient WebSocket endpoint with Session Resume & Async Queue Persistence.
    - On connect/reconnect: hydrates existing segments for session_id so work never restarts from zero.
    - Streams live audio chunks or text chunks, translates into target_language, and enqueues DB writes.
    """
    queue_worker.start()
    await websocket.accept()

    existing = get_session_with_segments(session_id)
    last_seq = existing["segments"][-1]["sequence_num"] if (existing and existing["segments"]) else 0
    await websocket.send_text(json.dumps({
        "type": "session_hydrated",
        "session_id": session_id,
        "last_sequence": last_seq,
        "segments": existing["segments"] if existing else [],
        "queue": queue_worker.metrics(),
    }))

    try:
        while True:
            raw = await websocket.receive_text()
            data = json.loads(raw)
            msg_type = data.get("type", "final_text")
            title = data.get("title", "Live Multilingual Session")
            input_lang = data.get("input_language", "auto")
            target_lang = data.get("target_language", "English")

            if msg_type == "interim":
                await websocket.send_text(json.dumps({
                    "type": "interim_ack",
                    "text": data.get("text", ""),
                    "queue": queue_worker.metrics(),
                }))
                continue

            if msg_type == "audio_chunk":
                res = await asyncio.to_thread(
                    process_audio_chunk,
                    data.get("audio_b64", ""),
                    data.get("mime_type", "audio/webm"),
                    input_lang,
                    target_lang,
                )
            else:
                res = await asyncio.to_thread(
                    translate_and_refine_text,
                    data.get("text", ""),
                    input_lang,
                    target_lang,
                )

            if not res.get("translated_text"):
                await websocket.send_text(json.dumps({
                    "type": "chunk_ignored",
                    "reason": res.get("detected_language", "EMPTY"),
                    "error": res.get("error", ""),
                    "engine": res.get("engine", ""),
                    "queue": queue_worker.metrics(),
                }))
                continue

            last_seq += 1
            idem_key = data.get("idempotency_key") or f"{session_id}:{last_seq}:{uuid.uuid4().hex[:8]}"

            await queue_worker.enqueue({
                "session_id": session_id,
                "sequence_num": last_seq,
                "idempotency_key": idem_key,
                "original_text": res["original_text"],
                "translated_text": res["translated_text"],
                "detected_language": res["detected_language"],
                "latency_ms": res["latency_ms"],
                "title": title,
                "input_language": input_lang,
                "target_language": target_lang,
            })

            await websocket.send_text(json.dumps({
                "type": "segment_committed",
                "session_id": session_id,
                "sequence_num": last_seq,
                "idempotency_key": idem_key,
                "original_text": res["original_text"],
                "translated_text": res["translated_text"],
                "detected_language": res["detected_language"],
                "latency_ms": res["latency_ms"],
                "engine": res["engine"],
                "queue": queue_worker.metrics(),
            }))
    except WebSocketDisconnect:
        pass


@app.api_route("/", methods=["GET", "HEAD"])
def serve_index():
    root_index = os.path.join(os.path.dirname(__file__), "index.html")
    if os.path.isfile(root_index):
        return FileResponse(root_index)
    return FileResponse(os.path.join(os.path.dirname(__file__), "..", "frontend", "index.html"))