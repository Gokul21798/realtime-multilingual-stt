import asyncio
import uuid
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, HTTPException, Query

from app.db.repository import (
    delete_session,
    ensure_session,
    get_session_with_segments,
    list_sessions,
    update_segment_text,
    update_session_meta,
)
from app.schemas import (
    DeleteSessionOut,
    ManualSegmentCreate,
    SegmentOut,
    SegmentUpdate,
    SessionCreate,
    SessionOut,
    SessionUpdate,
)
from app.services.stt_engine import translate_and_refine_text
from app.workers.queue_worker import queue_worker

router = APIRouter()


@router.post("/api/sessions", status_code=201, response_model=SessionOut)
def create_session(payload: SessionCreate) -> Dict[str, Any]:
    """Create a new transcription session or return an existing one by ID."""
    sid = payload.session_id or str(uuid.uuid4())
    ensure_session(
        session_id=sid,
        title=payload.title,
        input_language=payload.input_language,
        target_language=payload.target_language,
    )
    sess = get_session_with_segments(sid)
    if not sess:
        raise HTTPException(status_code=404, detail="Session not found")
    return sess


@router.get("/api/sessions", response_model=List[SessionOut])
def get_all_sessions(
    q: Optional[str] = None,
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
) -> List[Dict[str, Any]]:
    """List transcription sessions with optional SQL search and pagination."""
    return list_sessions(q=q, limit=limit, offset=offset)


@router.get("/api/sessions/{session_id}", response_model=SessionOut)
def get_one_session(session_id: str) -> Dict[str, Any]:
    """Retrieve a single session and its ordered transcript segments."""
    sess = get_session_with_segments(session_id)
    if not sess:
        raise HTTPException(status_code=404, detail="Session not found")
    return sess


@router.put("/api/sessions/{session_id}", response_model=SessionOut)
def edit_session(session_id: str, payload: SessionUpdate) -> Dict[str, Any]:
    """Update session metadata such as title, target language, or status."""
    sess = update_session_meta(
        session_id=session_id,
        title=payload.title,
        target_language=payload.target_language,
        status=payload.status,
    )
    if not sess:
        raise HTTPException(status_code=404, detail="Session not found")
    return sess


@router.delete("/api/sessions/{session_id}", response_model=DeleteSessionOut)
def remove_session(session_id: str) -> DeleteSessionOut:
    """Delete a session and cascade-remove all associated segments."""
    if not delete_session(session_id):
        raise HTTPException(status_code=404, detail="Session not found")
    return DeleteSessionOut(deleted=True, session_id=session_id)


@router.put("/api/segments/{segment_id}", response_model=SegmentOut)
def edit_segment(segment_id: int, payload: SegmentUpdate) -> Dict[str, Any]:
    """Edit the translated text of an individual transcript segment."""
    seg = update_segment_text(segment_id=segment_id, translated_text=payload.translated_text)
    if not seg:
        raise HTTPException(status_code=404, detail="Segment not found")
    return seg


@router.post("/api/sessions/{session_id}/segments", status_code=201, response_model=SessionOut)
async def add_manual_segment(session_id: str, payload: ManualSegmentCreate) -> Dict[str, Any]:
    """Translate a manually submitted text segment and enqueue it for persistence."""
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
    sess = get_session_with_segments(session_id)
    if not sess:
        raise HTTPException(status_code=404, detail="Session not found")
    return sess
