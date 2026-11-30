from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

from sqlalchemy import func, or_, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import selectinload

from app.db.models import TranscriptSegment, TranscriptionSession
from app.db.session import SessionLocal, use_postgres


def _iso(dt: Optional[datetime]) -> str:
    if dt is None:
        return datetime.now(timezone.utc).isoformat()
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc).isoformat()
    return dt.isoformat()


def _segment_to_dict(seg: TranscriptSegment) -> Dict[str, Any]:
    return {
        "id": seg.id,
        "session_id": seg.session_id,
        "sequence_num": seg.sequence_num,
        "idempotency_key": seg.idempotency_key,
        "original_text": seg.original_text,
        "translated_text": seg.translated_text,
        "detected_language": seg.detected_language,
        "latency_ms": seg.latency_ms,
        "created_at": _iso(seg.created_at),
    }


def _session_to_dict(sess: TranscriptionSession) -> Dict[str, Any]:
    segs = [_segment_to_dict(s) for s in sess.segments]
    return {
        "id": sess.id,
        "title": sess.title,
        "input_language": sess.input_language,
        "target_language": sess.target_language,
        "status": sess.status,
        "avg_latency_ms": sess.avg_latency_ms,
        "created_at": _iso(sess.created_at),
        "updated_at": _iso(sess.updated_at),
        "segments": segs,
        "combined_translated": " ".join(s["translated_text"] for s in segs).strip(),
        "combined_original": " ".join(s["original_text"] for s in segs).strip(),
    }


def ensure_session(
    session_id: str,
    title: str = "Live Multilingual Session",
    input_language: str = "auto",
    target_language: str = "English",
) -> Dict[str, Any]:
    with SessionLocal() as db:
        sess = db.get(TranscriptionSession, session_id)
        if not sess:
            sess = TranscriptionSession(
                id=session_id,
                title=title,
                input_language=input_language,
                target_language=target_language,
                status="active",
            )
            db.add(sess)
            try:
                db.commit()
                db.refresh(sess)
            except IntegrityError:
                db.rollback()
                sess = db.get(TranscriptionSession, session_id)
        return {
            "id": sess.id,
            "title": sess.title,
            "input_language": sess.input_language,
            "target_language": sess.target_language,
            "status": sess.status,
            "avg_latency_ms": sess.avg_latency_ms,
            "created_at": _iso(sess.created_at),
            "updated_at": _iso(sess.updated_at),
        }


def insert_segment_idempotent(
    session_id: str,
    sequence_num: int,
    idempotency_key: str,
    original_text: str,
    translated_text: str,
    detected_language: str,
    latency_ms: int,
    title: str = "Live Multilingual Session",
    input_language: str = "auto",
    target_language: str = "English",
) -> Optional[Dict[str, Any]]:
    ensure_session(session_id, title=title, input_language=input_language, target_language=target_language)
    with SessionLocal() as db:
        values = {
            "session_id": session_id,
            "sequence_num": sequence_num,
            "idempotency_key": idempotency_key,
            "original_text": original_text,
            "translated_text": translated_text,
            "detected_language": detected_language,
            "latency_ms": latency_ms,
        }
        try:
            dialect_insert = pg_insert if use_postgres() else sqlite_insert
            stmt = (
                dialect_insert(TranscriptSegment)
                .values(**values)
                .on_conflict_do_nothing(index_elements=["idempotency_key"])
                .returning(TranscriptSegment.id)
            )
            res = db.execute(stmt)
            inserted_id = res.scalar_one_or_none()

            # Recompute rolling average latency & bump session updated_at
            avg_val = db.scalar(
                select(func.coalesce(func.avg(TranscriptSegment.latency_ms), 0)).where(
                    TranscriptSegment.session_id == session_id
                )
            )
            sess = db.get(TranscriptionSession, session_id)
            if sess:
                sess.avg_latency_ms = int(avg_val or 0)
                sess.updated_at = datetime.now(timezone.utc)

            db.commit()
            if inserted_id is None:
                return None
            seg = db.get(TranscriptSegment, inserted_id)
            return _segment_to_dict(seg) if seg else None
        except IntegrityError:
            db.rollback()
            return None


def get_session_with_segments(session_id: str) -> Optional[Dict[str, Any]]:
    with SessionLocal() as db:
        stmt = (
            select(TranscriptionSession)
            .options(selectinload(TranscriptionSession.segments))
            .where(TranscriptionSession.id == session_id)
        )
        sess = db.scalar(stmt)
        return _session_to_dict(sess) if sess else None


def list_sessions(
    q: Optional[str] = None,
    limit: int = 50,
    offset: int = 0,
) -> List[Dict[str, Any]]:
    with SessionLocal() as db:
        stmt = (
            select(TranscriptionSession)
            .options(selectinload(TranscriptionSession.segments))
            .order_by(TranscriptionSession.updated_at.desc())
        )
        if q and q.strip():
            pattern = f"%{q.strip()}%"
            stmt = stmt.where(
                or_(
                    TranscriptionSession.title.ilike(pattern),
                    TranscriptionSession.target_language.ilike(pattern),
                    TranscriptionSession.segments.any(
                        or_(
                            TranscriptSegment.translated_text.ilike(pattern),
                            TranscriptSegment.original_text.ilike(pattern),
                        )
                    ),
                )
            )
        stmt = stmt.limit(limit).offset(offset)
        sessions = db.scalars(stmt).all()
        return [_session_to_dict(s) for s in sessions]


def update_session_meta(
    session_id: str,
    title: Optional[str] = None,
    target_language: Optional[str] = None,
    status: Optional[str] = None,
) -> Optional[Dict[str, Any]]:
    with SessionLocal() as db:
        stmt = (
            select(TranscriptionSession)
            .options(selectinload(TranscriptionSession.segments))
            .where(TranscriptionSession.id == session_id)
        )
        sess = db.scalar(stmt)
        if not sess:
            return None
        if title is not None:
            sess.title = title.strip()
        if target_language is not None:
            sess.target_language = target_language
        if status is not None:
            sess.status = status
        sess.updated_at = datetime.now(timezone.utc)
        db.commit()
        db.refresh(sess)
        return _session_to_dict(sess)


def update_segment_text(segment_id: int, translated_text: str) -> Optional[Dict[str, Any]]:
    with SessionLocal() as db:
        seg = db.get(TranscriptSegment, segment_id)
        if not seg:
            return None
        seg.translated_text = translated_text.strip()
        db.commit()
        db.refresh(seg)
        return _segment_to_dict(seg)


def delete_session(session_id: str) -> bool:
    with SessionLocal() as db:
        sess = db.get(TranscriptionSession, session_id)
        if not sess:
            return False
        db.delete(sess)
        db.commit()
        return True
