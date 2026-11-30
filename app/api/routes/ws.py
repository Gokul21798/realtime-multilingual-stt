import json
import uuid
import asyncio

from fastapi import APIRouter, WebSocket, WebSocketDisconnect

from app.db.database import get_session_with_segments
from app.services.stt_engine import process_audio_chunk, translate_and_refine_text
from app.workers.queue_worker import queue_worker

router = APIRouter()


@router.websocket("/ws/transcribe/{session_id}")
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
                "translation_failed": bool(res.get("translation_failed", False)),
                "engine": res["engine"],
                "queue": queue_worker.metrics(),
            }))
    except WebSocketDisconnect:
        pass
