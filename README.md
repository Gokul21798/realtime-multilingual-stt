# VoxFlow AI Studio
**Real-Time Multilingual Speech-to-Text & Translation — System Architecture & Technical Documentation**

Built for the **Procucev Enterprise Solutions — AI Tech Hiring Assignment** (Assignment 1: Real-time Transcription).

## 1. Project Overview & Links
VoxFlow AI Studio is a web application where a user speaks in real time — in **Tamil, Hindi, Telugu, English**, or a mix of them (for example **Hinglish** or **Tanglish**) — and the system transcribes (and optionally translates) the speech live. Every transcription is stored in a relational database and can be viewed, searched, edited, exported, and deleted from a dashboard.

| Item | Link |
|---|---|
| **Live application** | https://realtime-multilingual-stt-sno7.onrender.com |
| **GitHub repository** | https://github.com/Gokul21798/realtime-multilingual-stt |
| **Health check** | https://realtime-multilingual-stt-sno7.onrender.com/health |
| **Metrics** | https://realtime-multilingual-stt-sno7.onrender.com/api/metrics |
| **Saved sessions (REST)** | https://realtime-multilingual-stt-sno7.onrender.com/api/sessions |

> **Note:** The app runs on Render's free tier, which sleeps when idle. The first request may take 30–60 seconds while the instance wakes up.

### Tech Stack
| Layer | Technology |
|---|---|
| **Frontend** | React 18 + Tailwind CSS (single-file CDN app served by FastAPI) |
| **Backend** | Python, FastAPI, WebSockets |
| **Speech-to-Text** | Gemini API (`google-genai` SDK) + browser Web Speech API |
| **Database** | SQLite (current Render free-tier deployment & local dev) / PostgreSQL 17 (supported via `DATABASE_URL` & `docker-compose.yml`) |
| **Hosting** | Render |

## 2. End-to-End Workflow
- **Single-language mode (`ta-IN`, `hi-IN`, `te-IN`, `en-IN`):** Uses the browser's Web Speech API (`SpeechRecognition`) with continuous interim results (zero Gemini quota used).
- **Auto-Detect mode (mixed TA / HI / TE / EN):** Uses `MediaRecorder` in separate 3-second `start()` → `stop()` clips (valid EBML header on every clip) streamed over `/ws/transcribe/{session_id}` to `gemini-3.8-flash`.
- **Gemini Quota Fallback & Silence Skip:** Client-side RMS silence detection skips silent 3-second clips so no Gemini quota is wasted. If Gemini returns HTTP 429 (`RESOURCE_EXHAUSTED`), the backend enters a cooldown (`GEMINI_QUOTA_COOLDOWN_SECONDS`, default 900s) and the frontend automatically switches Auto-Detect to browser speech (`hi-IN`) with `_free_translate_fallback()` so live transcription continues uninterrupted.
- **Reconnect buffering:** Unsent chunks during WebSocket drops buffer in `unsentBufferRef` and flush on reconnect with exponential backoff (`1s, 2s, 4s`, capped at `8s`).
- **Async queue & idempotent persistence (`queue_worker.py` & `database.py`):** Lazily bound `asyncio.Queue`, `idempotency_key` (`UNIQUE`), 3x linear retry (`0.2s * attempt`), and in-memory DLQ exposed at `/api/metrics`.

## 3. Running Locally
```bash
python -m venv venv
source venv/bin/activate        # Windows: venv\Scripts\activate
pip install -r requirements.txt
uvicorn main:app --reload --port 8000
```
Open `http://localhost:8000` in Chrome and allow microphone access.

### With PostgreSQL (Optional)
- **Option A (Full stack via Docker Compose):**
  ```bash
  docker compose up -d --build
  ```
- **Option B (Postgres container + local Uvicorn):**
  ```bash
  docker compose up -d db
  export DATABASE_URL=postgresql://stt_user:stt_password@localhost:5432/stt_db
  uvicorn main:app --reload --port 8000
  ```

### Automated Tests
```bash
pytest -v         # or: python3 test_main.py
```
All 4 tests pass (`test_health_and_metrics`, `test_idempotency_prevents_duplicates`, `test_websocket_resume_and_crud`, `test_quota_cooldown_skips_gemini`).
