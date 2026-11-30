from fastapi import APIRouter
from app.core.config import get_settings
from app.db.database import use_postgres
from app.services.stt_engine import gemini_quota_status
from app.workers.queue_worker import queue_worker

router = APIRouter()


@router.get("/health")
@router.get("/api/health")
def health():
    settings = get_settings()
    return {
        "status": "ok",
        "gemini_enabled": bool(settings.GEMINI_API_KEY.strip()),
        "database": "postgresql" if use_postgres() else "sqlite",
        "queue": queue_worker.metrics(),
    }


@router.get("/api/metrics")
def metrics():
    settings = get_settings()
    return {
        "database": "postgresql" if use_postgres() else "sqlite",
        "gemini_enabled": bool(settings.GEMINI_API_KEY.strip()),
        **gemini_quota_status(),
        **queue_worker.metrics(),
    }
