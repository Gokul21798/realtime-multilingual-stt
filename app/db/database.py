import os
import sqlite3
from app.core.config import get_settings
from datetime import datetime, timezone
from typing import List, Optional, Dict, Any

def _db_url() -> str:
    return get_settings().DATABASE_URL.strip()


def _sqlite_path() -> str:
    cfg_path = get_settings().SQLITE_PATH.strip()
    return cfg_path or os.path.join(os.path.dirname(__file__), "transcriptions.db")


def use_postgres() -> bool:
    url = _db_url()
    return url.startswith("postgres://") or url.startswith("postgresql://")


def _get_pg_conn():
    import psycopg2
    from psycopg2.extras import RealDictCursor
    return psycopg2.connect(_db_url(), cursor_factory=RealDictCursor)


def _get_sqlite_conn():
    conn = sqlite3.connect(_sqlite_path(), check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON;")
    return conn


def init_db():
    if use_postgres():
        conn = _get_pg_conn()
        try:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    CREATE TABLE IF NOT EXISTS transcription_sessions (
                        id VARCHAR(64) PRIMARY KEY,
                        title VARCHAR(200) NOT NULL DEFAULT 'Live Multilingual Session',
                        input_language VARCHAR(50) NOT NULL DEFAULT 'auto',
                        target_language VARCHAR(50) NOT NULL DEFAULT 'English',
                        status VARCHAR(30) NOT NULL DEFAULT 'active',
                        avg_latency_ms INTEGER NOT NULL DEFAULT 0,
                        created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
                        updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
                    );
                    """
                )
                cur.execute(
                    """
                    CREATE TABLE IF NOT EXISTS transcript_segments (
                        id SERIAL PRIMARY KEY,
                        session_id VARCHAR(64) NOT NULL REFERENCES transcription_sessions(id) ON DELETE CASCADE,
                        sequence_num INTEGER NOT NULL DEFAULT 1,
                        idempotency_key VARCHAR(120) UNIQUE NOT NULL,
                        original_text TEXT NOT NULL,
                        translated_text TEXT NOT NULL,
                        detected_language VARCHAR(30) NOT NULL DEFAULT 'AUTO',
                        latency_ms INTEGER NOT NULL DEFAULT 0,
                        created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
                    );
                    """
                )
            conn.commit()
        finally:
            conn.close()
    else:
        conn = _get_sqlite_conn()
        try:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS transcription_sessions (
                    id TEXT PRIMARY KEY,
                    title TEXT NOT NULL DEFAULT 'Live Multilingual Session',
                    input_language TEXT NOT NULL DEFAULT 'auto',
                    target_language TEXT NOT NULL DEFAULT 'English',
                    status TEXT NOT NULL DEFAULT 'active',
                    avg_latency_ms INTEGER NOT NULL DEFAULT 0,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );
                """
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS transcript_segments (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    session_id TEXT NOT NULL REFERENCES transcription_sessions(id) ON DELETE CASCADE,
                    sequence_num INTEGER NOT NULL DEFAULT 1,
                    idempotency_key TEXT UNIQUE NOT NULL,
                    original_text TEXT NOT NULL,
                    translated_text TEXT NOT NULL,
                    detected_language TEXT NOT NULL DEFAULT 'AUTO',
                    latency_ms INTEGER NOT NULL DEFAULT 0,
                    created_at TEXT NOT NULL
                );
                """
            )
            conn.commit()
        finally:
            conn.close()


def ensure_session(session_id: str, title: str = "Live Multilingual Session", input_language: str = "auto", target_language: str = "English") -> Dict[str, Any]:
    now_iso = datetime.now(timezone.utc).isoformat()
    if use_postgres():
        conn = _get_pg_conn()
        try:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    INSERT INTO transcription_sessions (id, title, input_language, target_language)
                    VALUES (%s, %s, %s, %s)
                    ON CONFLICT (id) DO NOTHING;
                    """,
                    (session_id, title, input_language, target_language),
                )
                cur.execute("SELECT * FROM transcription_sessions WHERE id = %s;", (session_id,))
                row = dict(cur.fetchone())
            conn.commit()
            return row
        finally:
            conn.close()
    else:
        conn = _get_sqlite_conn()
        try:
            conn.execute(
                """
                INSERT OR IGNORE INTO transcription_sessions (id, title, input_language, target_language, status, avg_latency_ms, created_at, updated_at)
                VALUES (?, ?, ?, ?, 'active', 0, ?, ?);
                """,
                (session_id, title, input_language, target_language, now_iso, now_iso),
            )
            conn.commit()
            row = conn.execute("SELECT * FROM transcription_sessions WHERE id = ?;", (session_id,)).fetchone()
            return dict(row)
        finally:
            conn.close()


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
    now_iso = datetime.now(timezone.utc).isoformat()
    if use_postgres():
        conn = _get_pg_conn()
        try:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    INSERT INTO transcript_segments (session_id, sequence_num, idempotency_key, original_text, translated_text, detected_language, latency_ms)
                    VALUES (%s, %s, %s, %s, %s, %s, %s)
                    ON CONFLICT (idempotency_key) DO NOTHING
                    RETURNING *;
                    """,
                    (session_id, sequence_num, idempotency_key, original_text, translated_text, detected_language, latency_ms),
                )
                inserted = cur.fetchone()
                cur.execute(
                    """
                    UPDATE transcription_sessions
                    SET updated_at = NOW(),
                        avg_latency_ms = COALESCE((SELECT AVG(latency_ms)::INTEGER FROM transcript_segments WHERE session_id = %s), 0)
                    WHERE id = %s;
                    """,
                    (session_id, session_id),
                )
            conn.commit()
            return dict(inserted) if inserted else None
        finally:
            conn.close()
    else:
        conn = _get_sqlite_conn()
        try:
            cur = conn.execute(
                """
                INSERT OR IGNORE INTO transcript_segments (session_id, sequence_num, idempotency_key, original_text, translated_text, detected_language, latency_ms, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?);
                """,
                (session_id, sequence_num, idempotency_key, original_text, translated_text, detected_language, latency_ms, now_iso),
            )
            conn.execute(
                """
                UPDATE transcription_sessions
                SET updated_at = ?,
                    avg_latency_ms = COALESCE((SELECT CAST(AVG(latency_ms) AS INTEGER) FROM transcript_segments WHERE session_id = ?), 0)
                WHERE id = ?;
                """,
                (now_iso, session_id, session_id),
            )
            conn.commit()
            if cur.rowcount == 0:
                return None
            row = conn.execute("SELECT * FROM transcript_segments WHERE idempotency_key = ?;", (idempotency_key,)).fetchone()
            return dict(row) if row else None
        finally:
            conn.close()


def get_session_with_segments(session_id: str) -> Optional[Dict[str, Any]]:
    if use_postgres():
        conn = _get_pg_conn()
        try:
            with conn.cursor() as cur:
                cur.execute("SELECT * FROM transcription_sessions WHERE id = %s;", (session_id,))
                sess = cur.fetchone()
                if not sess:
                    return None
                cur.execute("SELECT * FROM transcript_segments WHERE session_id = %s ORDER BY sequence_num ASC, id ASC;", (session_id,))
                segs = [dict(r) for r in cur.fetchall()]
                res = dict(sess)
                res["segments"] = segs
                res["combined_translated"] = " ".join(s["translated_text"] for s in segs).strip()
                res["combined_original"] = " ".join(s["original_text"] for s in segs).strip()
                return res
        finally:
            conn.close()
    else:
        conn = _get_sqlite_conn()
        try:
            sess = conn.execute("SELECT * FROM transcription_sessions WHERE id = ?;", (session_id,)).fetchone()
            if not sess:
                return None
            segs = [dict(r) for r in conn.execute("SELECT * FROM transcript_segments WHERE session_id = ? ORDER BY sequence_num ASC, id ASC;", (session_id,)).fetchall()]
            res = dict(sess)
            res["segments"] = segs
            res["combined_translated"] = " ".join(s["translated_text"] for s in segs).strip()
            res["combined_original"] = " ".join(s["original_text"] for s in segs).strip()
            return res
        finally:
            conn.close()


def list_sessions(q: Optional[str] = None) -> List[Dict[str, Any]]:
    if use_postgres():
        conn = _get_pg_conn()
        try:
            with conn.cursor() as cur:
                cur.execute("SELECT * FROM transcription_sessions ORDER BY updated_at DESC;")
                sessions = [dict(r) for r in cur.fetchall()]
        finally:
            conn.close()
    else:
        conn = _get_sqlite_conn()
        try:
            sessions = [dict(r) for r in conn.execute("SELECT * FROM transcription_sessions ORDER BY updated_at DESC;").fetchall()]
        finally:
            conn.close()

    enriched = []
    for s in sessions:
        full = get_session_with_segments(s["id"])
        if full:
            enriched.append(full)
    if q:
        q_low = q.strip().lower()
        enriched = [
            item for item in enriched
            if q_low in item["title"].lower()
            or q_low in item["combined_translated"].lower()
            or q_low in item["combined_original"].lower()
            or q_low in item["target_language"].lower()
        ]
    return enriched


def update_session_meta(session_id: str, title: Optional[str] = None, target_language: Optional[str] = None, status: Optional[str] = None) -> Optional[Dict[str, Any]]:
    sess = get_session_with_segments(session_id)
    if not sess:
        return None
    new_title = title.strip() if title is not None else sess["title"]
    new_target = target_language if target_language is not None else sess["target_language"]
    new_status = status if status is not None else sess["status"]
    now_iso = datetime.now(timezone.utc).isoformat()
    if use_postgres():
        conn = _get_pg_conn()
        try:
            with conn.cursor() as cur:
                cur.execute(
                    "UPDATE transcription_sessions SET title = %s, target_language = %s, status = %s, updated_at = NOW() WHERE id = %s;",
                    (new_title, new_target, new_status, session_id),
                )
            conn.commit()
        finally:
            conn.close()
    else:
        conn = _get_sqlite_conn()
        try:
            conn.execute(
                "UPDATE transcription_sessions SET title = ?, target_language = ?, status = ?, updated_at = ? WHERE id = ?;",
                (new_title, new_target, new_status, now_iso, session_id),
            )
            conn.commit()
        finally:
            conn.close()
    return get_session_with_segments(session_id)


def update_segment_text(segment_id: int, translated_text: str) -> Optional[Dict[str, Any]]:
    if use_postgres():
        conn = _get_pg_conn()
        try:
            with conn.cursor() as cur:
                cur.execute(
                    "UPDATE transcript_segments SET translated_text = %s WHERE id = %s RETURNING *;",
                    (translated_text.strip(), segment_id),
                )
                row = cur.fetchone()
            conn.commit()
            return dict(row) if row else None
        finally:
            conn.close()
    else:
        conn = _get_sqlite_conn()
        try:
            cur = conn.execute("UPDATE transcript_segments SET translated_text = ? WHERE id = ?;", (translated_text.strip(), segment_id))
            conn.commit()
            if cur.rowcount == 0:
                return None
            row = conn.execute("SELECT * FROM transcript_segments WHERE id = ?;", (segment_id,)).fetchone()
            return dict(row) if row else None
        finally:
            conn.close()


def delete_session(session_id: str) -> bool:
    sess = get_session_with_segments(session_id)
    if not sess:
        return False
    if use_postgres():
        conn = _get_pg_conn()
        try:
            with conn.cursor() as cur:
                cur.execute("DELETE FROM transcription_sessions WHERE id = %s;", (session_id,))
            conn.commit()
        finally:
            conn.close()
    else:
        conn = _get_sqlite_conn()
        try:
            conn.execute("DELETE FROM transcription_sessions WHERE id = ?;", (session_id,))
            conn.commit()
        finally:
            conn.close()
    return True
