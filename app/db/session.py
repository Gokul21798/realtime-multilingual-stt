from typing import Generator, Optional, Tuple
from sqlalchemy import create_engine, event
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session, sessionmaker
from app.core.config import get_settings

_ENGINE_CACHE: Tuple[Optional[str], Optional[Engine], Optional[sessionmaker]] = (None, None, None)


@event.listens_for(Engine, "connect")
def _set_sqlite_pragma(dbapi_connection, connection_record):
    # Enable ON DELETE CASCADE and FK enforcement on every SQLite connection
    if dbapi_connection.__class__.__module__.startswith("sqlite3"):
        cursor = dbapi_connection.cursor()
        cursor.execute("PRAGMA foreign_keys=ON;")
        cursor.close()


def get_database_url() -> str:
    settings = get_settings()
    url = settings.DATABASE_URL.strip()
    if url:
        if url.startswith("postgres://"):
            return "postgresql://" + url[len("postgres://") :]
        return url
    sqlite_path = settings.SQLITE_PATH.strip()
    if sqlite_path:
        return f"sqlite:///{sqlite_path}"
    return "sqlite:///./transcriptions.db"


def use_postgres() -> bool:
    url = get_database_url()
    return url.startswith("postgresql://")


def _get_engine_and_maker() -> Tuple[Engine, sessionmaker]:
    global _ENGINE_CACHE
    url = get_database_url()
    cached_url, cached_engine, cached_maker = _ENGINE_CACHE
    if cached_engine is not None and cached_maker is not None and cached_url == url:
        return cached_engine, cached_maker

    connect_args = {"check_same_thread": False} if url.startswith("sqlite") else {}
    eng = create_engine(
        url,
        pool_pre_ping=True,
        connect_args=connect_args,
    )
    maker = sessionmaker(bind=eng, autoflush=False, autocommit=False, expire_on_commit=False)
    _ENGINE_CACHE = (url, eng, maker)
    return eng, maker


def get_engine() -> Engine:
    eng, _ = _get_engine_and_maker()
    return eng


def SessionLocal() -> Session:
    _, maker = _get_engine_and_maker()
    return maker()


def get_db() -> Generator[Session, None, None]:
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


def init_db() -> None:
    if not use_postgres():
        from app.db.models import Base

        Base.metadata.create_all(bind=get_engine())
