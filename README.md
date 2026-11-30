# VoxFlow AI Studio

Real-time multilingual Speech-to-Text & Translation studio built with FastAPI, WebSockets, SQLAlchemy 2.0, and React 18.

[![CI](https://github.com/Gokul21798/realtime-multilingual-stt/actions/workflows/ci.yml/badge.svg)](https://github.com/Gokul21798/realtime-multilingual-stt/actions/workflows/ci.yml)
![Python](https://img.shields.io/badge/Python-3.11%2B-3776AB?logo=python&logoColor=white)
![FastAPI](https://img.shields.io/badge/FastAPI-0.115-009688?logo=fastapi&logoColor=white)
![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)

## Live Demo

- **Application:** https://realtime-multilingual-stt-sno7.onrender.com
- **Swagger API Docs:** https://realtime-multilingual-stt-sno7.onrender.com/docs

> **Note (Render Free Tier & Quota):**
> - The hosted demo runs on Render's free tier, which sleeps when idle; the first request may take **30–60 seconds** while the instance wakes up.
> - **Auto-Detect** mode uses the Gemini API (`gemini-3.8-flash`) free tier. When the daily free quota is reached (HTTP 429), the backend enters a cooldown and the UI automatically switches to **browser Web Speech (`hi-IN`)** + translation fallback so live transcription continues uninterrupted.

## Features

- **Hybrid Multilingual STT:**
  - *Single-language mode* (`ta-IN`, `hi-IN`, `te-IN`, `en-IN`) uses the browser Web Speech API (`SpeechRecognition`) for instant word-by-word transcription with zero Gemini quota usage.
  - *Auto-Detect mode* records self-contained 3-second WebM clips (skipping silent clips client-side via RMS threshold) and transcribes + translates via Gemini `gemini-3.8-flash` structured JSON output.
- **Live Target Translation:** Translates spoken input into `English`, `Tamil`, `Hindi`, `Telugu`, or `Keep Original`, including mid-session target language switching.
- **Resilient WebSocket Streaming:** Auto-reconnects with exponential backoff (`1s → 2s → 4s`, capped at `8s`), buffers unsent chunks in memory, and hydrates existing segments (`session_hydrated`) on reconnect.
- **Async Producer-Consumer Queue:** Non-blocking `asyncio.Queue` worker decouples WebSocket latency from DB writes, with `idempotency_key` deduplication, 3 linear retries (`0.2s`, `0.4s`, `0.6s`), and an in-memory Dead Letter Queue (DLQ).
- **Session History & CRUD Dashboard:** Create sessions, search transcripts in SQL, resume prior sessions, inline-edit translated segments, delete sessions (cascading to segments), and export `.txt` transcripts.

## Architecture

```mermaid
flowchart LR
    B["Browser (Web Speech / 3s MediaRecorder + Silence Skip)"] -->|"WebSocket /ws/transcribe/{session_id}"| WS["FastAPI WebSocket Gateway"]
    WS -->|"audio_chunk (Auto-Detect)"| GEM["Gemini 3.8 Flash (Structured JSON)"]
    WS -->|"final_text / Quota Fallback"| TR["Gemini / Free Translate Fallback"]
    GEM -->|"Enqueue Segment (idempotency_key)"| Q["Async Queue Worker (3x Linear Retry + DLQ)"]
    TR -->|"Enqueue Segment (idempotency_key)"| Q
    Q -->|"SQLAlchemy 2.0 ORM"| DB[("SQLite / PostgreSQL 17")]
```

Detailed docs: [Architecture](docs/ARCHITECTURE.md) · [Product Requirements (PRD)](docs/PRD.md)

## Screenshots

| Live Transcription & Translation | Session History & Telemetry |
|---|---|
| ![Live Studio](docs/screenshots/live.png) | ![Dashboard](docs/screenshots/dashboard.png) |

## Project Structure

```text
realtime-multilingual-stt/
├── app/
│   ├── api/routes/        # health.py, sessions.py, ws.py
│   ├── core/              # config.py (pydantic-settings), logging.py
│   ├── db/                # models.py, session.py, repository.py
│   ├── schemas/           # Pydantic v2 request/response schemas
│   ├── services/          # stt_engine.py (Gemini + fallback + quota cooldown)
│   ├── workers/           # queue_worker.py (asyncio.Queue + retry + DLQ)
│   └── main.py            # create_app(), lifespan, CORS, static index
├── docs/
│   ├── ARCHITECTURE.md
│   ├── PRD.md
│   └── screenshots/
├── migrations/            # Alembic environment & initial migration
├── static/index.html      # Single-file React 18 + Tailwind CSS UI
├── tests/                 # conftest.py, test_api.py
├── .github/
│   ├── workflows/ci.yml   # Ruff lint/format + pytest (SQLite & Postgres 17)
│   └── pull_request_template.md
├── .env.example
├── .pre-commit-config.yaml
├── alembic.ini
├── docker-compose.yml
├── Dockerfile
├── pyproject.toml
├── requirements.txt
└── requirements-dev.txt
```

## Database Schema

Normalized 2-table relational schema managed with **SQLAlchemy 2.0** and **Alembic**:

```mermaid
erDiagram
    TRANSCRIPTION_SESSIONS ||--o{ TRANSCRIPT_SEGMENTS : contains
    TRANSCRIPTION_SESSIONS {
        string id PK
        string title
        string input_language
        string target_language
        string status
        int avg_latency_ms
        datetime created_at
        datetime updated_at
    }
    TRANSCRIPT_SEGMENTS {
        int id PK
        string session_id FK
        int sequence_num
        string idempotency_key UK
        text original_text
        text translated_text
        string detected_language
        int latency_ms
        datetime created_at
    }
```

- **Indexes:**
  - `ix_sessions_updated_at` on `transcription_sessions(updated_at)` — accelerates `ORDER BY updated_at DESC` and pagination (`limit`/`offset`).
  - `ix_segments_session_seq` on `transcript_segments(session_id, sequence_num)` — accelerates ordered `selectinload` hydration on session resume.
- **Migrations:** Run `alembic upgrade head` against SQLite or PostgreSQL (`DATABASE_URL`).

## API

Interactive OpenAPI / Swagger UI is available at [`/docs`](https://realtime-multilingual-stt-sno7.onrender.com/docs).

| Method | Path | Description |
|---|---|---|
| `GET` | `/health`, `/api/health` | Service health, DB engine, Gemini status, and queue metrics |
| `GET` | `/api/metrics` | DB engine, Gemini quota cooldown, and async queue/DLQ metrics |
| `POST` | `/api/sessions` | Create or retrieve a transcription session |
| `GET` | `/api/sessions` | List sessions (`?q=` SQL search, `limit` 1–200, `offset`) |
| `GET` | `/api/sessions/{session_id}` | Get a session with ordered segments & combined text |
| `PUT` | `/api/sessions/{session_id}` | Update session title, target language, or status |
| `DELETE` | `/api/sessions/{session_id}` | Delete a session (cascades to all segments) |
| `PUT` | `/api/segments/{segment_id}` | Edit a segment's translated text |
| `POST` | `/api/sessions/{session_id}/segments` | Manually submit text for translation and persistence |
| `WS` | `/ws/transcribe/{session_id}` | Real-time audio/text streaming with session hydration |

## Running Locally

### Option A — Python Virtualenv (SQLite)
```bash
python -m venv venv
source venv/bin/activate        # Windows: venv\Scripts\activate
pip install -r requirements.txt
alembic upgrade head
uvicorn app.main:app --reload --port 8000
```
Open `http://localhost:8000` in Chrome and allow microphone access.

### Option B — Docker Compose (App + PostgreSQL 17)
```bash
docker compose up -d --build
```

### Option C — PostgreSQL Container + Local Uvicorn
```bash
docker compose up -d db
export DATABASE_URL=postgresql://stt_user:stt_password@localhost:5432/stt_db
alembic upgrade head
uvicorn app.main:app --reload --port 8000
```

## Testing

```bash
pip install -r requirements-dev.txt
ruff check .
ruff format --check .
pytest -v
```
GitHub Actions CI (`.github/workflows/ci.yml`) runs Ruff lint/format checks and all 9 tests in `tests/test_api.py` against both **SQLite** and **PostgreSQL 17**.

## Design Decisions & Trade-offs

- **Hybrid STT (Web Speech + Gemini):** Browser Web Speech delivers instant, quota-free word-by-word transcription when the spoken language is known; Gemini handles mixed-language Auto-Detect where Web Speech falls short.
- **3-Second Self-Contained WebM Clips:** Recording discrete `start()` → `stop()` clips guarantees every chunk carries a valid EBML header (unlike `MediaRecorder.start(timeslice)`), trading ~3s cadence for reliable decoding.
- **Async Queue + Idempotency Key:** Decouples WebSocket latency from DB commits and prevents duplicate rows across retries/reconnects.

## Known Limitations & Roadmap

- **Render Free-Tier Ephemeral SQLite:** Local SQLite resets on redeploy/restart; set `DATABASE_URL` to managed PostgreSQL (e.g., Neon, Supabase, Render Postgres) for durable persistence.
- **In-Process Queue & DLQ:** Single-instance `asyncio.Queue` and in-memory DLQ; multi-worker scaling requires an external broker/DB-backed DLQ.
- **No Authentication:** Sessions are currently shared without user login; roadmap includes auth + per-user isolation and optional Text-to-Speech playback.
