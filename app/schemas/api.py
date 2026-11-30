from typing import List, Optional
from pydantic import BaseModel, ConfigDict, Field


class SessionCreate(BaseModel):
    """Request payload to create or initialize a transcription session."""

    session_id: Optional[str] = None
    title: str = Field(default="Live Multilingual Session", max_length=200)
    input_language: str = Field(default="auto", max_length=50)
    target_language: str = Field(default="English", max_length=50)


class SessionUpdate(BaseModel):
    """Request payload to update session metadata."""

    title: Optional[str] = Field(default=None, max_length=200)
    target_language: Optional[str] = Field(default=None, max_length=50)
    status: Optional[str] = Field(default=None, max_length=30)


class SegmentUpdate(BaseModel):
    """Request payload to update a segment's translated text."""

    translated_text: str = Field(..., min_length=1)


class ManualSegmentCreate(BaseModel):
    """Request payload to manually submit a text segment for translation and storage."""

    title: str = Field(default="Live Multilingual Session", max_length=200)
    input_language: str = Field(default="auto", max_length=50)
    target_language: str = Field(default="English", max_length=50)
    text: str = Field(..., min_length=1)


class SegmentOut(BaseModel):
    """Serialized transcript segment returned by REST endpoints."""

    model_config = ConfigDict(from_attributes=True)

    id: int
    session_id: str
    sequence_num: int
    idempotency_key: str
    original_text: str
    translated_text: str
    detected_language: str
    latency_ms: int
    created_at: str


class SessionOut(BaseModel):
    """Serialized transcription session with nested segments and combined text."""

    model_config = ConfigDict(from_attributes=True)

    id: str
    title: str
    input_language: str
    target_language: str
    status: str
    avg_latency_ms: int
    created_at: str
    updated_at: str
    segments: List[SegmentOut] = Field(default_factory=list)
    combined_translated: str = ""
    combined_original: str = ""


class DeleteSessionOut(BaseModel):
    """Confirmation payload after deleting a session."""

    deleted: bool
    session_id: str


class QueueMetricsOut(BaseModel):
    """Background worker queue telemetry."""

    queue_depth: int
    processed_count: int
    duplicate_skips: int
    dlq_depth: int
    failed_count: int
    worker_running: bool


class HealthOut(BaseModel):
    """Service health response schema."""

    status: str
    gemini_enabled: bool
    database: str
    queue: QueueMetricsOut


class MetricsOut(BaseModel):
    """Service observability metrics response schema."""

    database: str
    gemini_enabled: bool
    gemini_quota_exhausted: bool
    gemini_retry_after_s: int
    gemini_text_quota_exhausted: bool = False
    queue_depth: int
    processed_count: int
    duplicate_skips: int
    dlq_depth: int
    failed_count: int
    worker_running: bool
