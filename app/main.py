from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse

from app.api.routes import health, sessions, ws
from app.core.config import get_settings
from app.core.logging import setup_logging
from app.db.database import init_db
from app.workers.queue_worker import queue_worker

STATIC_INDEX = Path(__file__).resolve().parent.parent / "static" / "index.html"


@asynccontextmanager
async def lifespan(app: FastAPI):
    setup_logging()
    init_db()
    queue_worker.start()
    try:
        yield
    finally:
        await queue_worker.stop()


def create_app() -> FastAPI:
    settings = get_settings()
    init_db()

    application = FastAPI(
        title="Procucev Real-Time Multilingual STT & Translation Studio",
        description="Concurrent WebSocket STT + Target-Language Translation with Async Queue, Idempotent Storage & Auto-Resume.",
        version="2.0.0",
        lifespan=lifespan,
    )

    origins = settings.cors_origins_list
    is_wildcard = origins == ["*"]
    application.add_middleware(
        CORSMiddleware,
        allow_origins=origins,
        allow_credentials=not is_wildcard,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    application.include_router(health.router)
    application.include_router(sessions.router)
    application.include_router(ws.router)

    @application.api_route("/", methods=["GET", "HEAD"])
    def serve_index():
        return FileResponse(str(STATIC_INDEX))

    return application


app = create_app()
