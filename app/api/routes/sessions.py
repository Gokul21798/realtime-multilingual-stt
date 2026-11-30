import uuid
import asyncio
from typing import Optional

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from app.db.database import (
    ensure_session,
    get_session_with_segments,
    list_sessions,
    update_session_meta,
    update_segment_text,
    delete_session,
)
from app.services.stt_engine import translate_and_refine_text
from app.workers.queue_worker import queue_worker

router = APIRouter()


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


@router.post("/api/sessions", status_code=201)
def create_session(payload: SessionCreate):
    sid = payload.session_id or str(uuid.uuid4())
    ensure_session(
        session_id=sid,
        title=payload.title,
        input_language=payload.input_language,
        target_language=payload.target_language,
    )
    return get_session_with_segments(sid)


@router.get("/api/sessions")
def get_all_sessions(q: Optional[str] = None):
    return list_sessions(q=q)


@router.get("/api/sessions/{session_id}")
def get_one_session(session_id: str):
    sess = get_session_with_segments(session_id)
    if not sess:
        raise HTTPException(status_code=404, detail="Session not found")
    return sess


@router.put("/api/sessions/{session_id}")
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


@router.delete("/api/sessions/{session_id}")
def remove_session(session_id: str):
    if not delete_session(session_id):
        raise HTTPException(status_code=404, detail="Session not found")
    return {"deleted": True, "session_id": session_id}


@router.put("/api/segments/{segment_id}")
def edit_segment(segment_id: int, payload: SegmentUpdate):
    seg = update_segment_text(segment_id=segment_id, translated_text=payload.translated_text)
    if not seg:
        raise HTTPException(status_code=404, detail="Segment not found")
    return seg


@router.post("/api/sessions/{session_id}/segments", status_code=201)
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
