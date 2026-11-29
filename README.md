# VoxFlow AI Studio
**Real-Time Multilingual Speech-to-Text & Translation — System Architecture & Technical Documentation**

Built for the **Procucev Enterprise Solutions — AI Tech Hiring Assignment** (Assignment 1: Real-time Transcription).

## 1. Project Overview & Links
VoxFlow AI Studio is a web application where a user speaks in real time — in **Tamil, Hindi, Telugu, English**, or a mix of them (e.g., **Hinglish / Tanglish**) — and the system transcribes and translates the speech live. Every transcription is stored in a relational database and can be viewed, searched, edited, exported, and deleted from the dashboard.

| Item | Link |
|---|---|
| **Live Application** | https://realtime-multilingual-stt-sno7.onrender.com |
| **GitHub Repository** | https://github.com/Gokul21798/realtime-multilingual-stt |
| **Health Check** | https://realtime-multilingual-stt-sno7.onrender.com/health |
| **Metrics** | https://realtime-multilingual-stt-sno7.onrender.com/api/metrics |
| **Saved Sessions (REST)** | https://realtime-multilingual-stt-sno7.onrender.com/api/sessions |

### Tech Stack
| Layer | Technology |
|---|---|
| **Frontend** | React 18 + Tailwind CSS (single-file CDN app served by FastAPI) |
| **Backend** | Python, FastAPI, WebSockets |
| **Speech-to-Text** | Gemini API (`google-genai` SDK) + Browser Web Speech API |
| **Database** | SQLite (Render free-tier / local dev) · PostgreSQL 17 (`DATABASE_URL` / `docker-compose.yml`) |
| **Hosting** | Render |

## 2. End-to-End Workflow
1. **Hybrid Audio Capture (`frontend/index.html`):**
   - **Single-language mode (`ta-IN`, `hi-IN`, `te-IN`, `en-IN`):** Uses Chrome's Web Speech API (`SpeechRecognition`) with continuous interim results for instant, unlimited word-by-word transcription without consuming Gemini quota.
   - **Auto-Detect mode (mixed TA / HI / TE / EN):** When `GEMINI_API_KEY` is configured, records complete self-contained 3-second WebM clips (`start()` → `stop()` cycle so every clip carries a valid EBML header) and streams base64 chunks over WebSocket.
   - **Reconnect Buffering:** Unsent chunks during a WebSocket drop are buffered in `unsentBufferRef` and flushed automatically upon reconnect using exponential backoff (`1s, 2s, 4s`, capped at `8s`).
2. **WebSocket Streaming & Session Hydration (`backend/main.py`):**
   - Endpoint: `/ws/transcribe/{session_id}`
   - On connect/reconnect, the server sends `session_hydrated` with existing DB segments so recording resumes seamlessly.
3. **STT & Translation Engine (`backend/stt_engine.py`):**
   - Audio STT + translation uses `gemini-3.8-flash` (configurable via `GEMINI_MODEL`).
   - Text translation falls back to `_free_translate_fallback()` when `GEMINI_API_KEY` is unset or hits HTTP 429 (demo fallback only).
4. **Async Queue & Idempotent Persistence (`backend/queue_worker.py` & `backend/database.py`):**
   - `TranscriptionQueueWorker` decouples WebSocket latency from DB writes via a lazily bound `asyncio.Queue` (`_ensure_loop_queue()`).
   - Enforces `idempotency_key` (`UNIQUE` constraint), 3x linear retry (`0.2s * attempt`), and an in-memory Dead Letter Queue (DLQ) exposed at `/api/metrics`.
5. **Normalized 2-Table Schema:**
   - `transcription_sessions` (`id`, `title`, `input_language`, `target_language`, `status`, `avg_latency_ms`, `created_at`, `updated_at`)
   - `transcript_segments` (`id`, `session_id` FK `ON DELETE CASCADE`, `sequence_num`, `idempotency_key` `UNIQUE`, `original_text`, `translated_text`, `detected_language`, `latency_ms`, `created_at`)

## 3. Running Locally
```bash
cd backend
python -m venv venv
source venv/bin/activate  # Windows: venv\Scripts\activate
pip install -r requirements.txt
uvicorn main:app --reload --port 8000
```
Open `http://localhost:8000` in Chrome and allow microphone access.

### Automated Tests
```bash
cd backend
pytest -v  # or: python3 test_main.py
```
All 3 tests pass: `test_health_and_metrics`, `test_idempotency_prevents_duplicates`, and `test_websocket_resume_and_crud`.
