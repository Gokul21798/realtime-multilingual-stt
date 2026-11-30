from fastapi import APIRouter
from app.core.config import get_settings
from app.db.database import use_postgres
from app.schemas import HealthOut, MetricsOut
from app.services.stt_engine import gemini_quota_status
from app.workers.queue_worker import queue_worker

router = APIRouter()


@router.get("/health", response_model=HealthOut)
@router.get("/api/health", response_model=HealthOut)
def health() -> HealthOut:
    """Return service health, active DB engine, Gemini availability, and queue status."""
    settings = get_settings()
    return HealthOut(
        status="ok",
        gemini_enabled=bool(settings.GEMINI_API_KEY.strip()),
        database="postgresql" if use_postgres() else "sqlite",
        queue=queue_worker.metrics(),
    )


@router.get("/api/metrics", response_model=MetricsOut)
def metrics() -> MetricsOut:
    """Return runtime database, Gemini quota cooldown, and async queue metrics."""
    settings = get_settings()
    return MetricsOut(
        database="postgresql" if use_postgres() else "sqlite",
        gemini_enabled=bool(settings.GEMINI_API_KEY.strip()),
        **gemini_quota_status(),
        **queue_worker.metrics(),
    )
