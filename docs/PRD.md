# Product Requirements Document (PRD): Real-Time Multilingual Speech-to-Text & Translation Studio

## 1. Objective
Build a real-time multilingual **Speech-to-Text (STT) & Translation** web application capable of handling concurrent users, Indian & mixed-language speech (Tamil, Hindi, Telugu, English), resilient WebSocket streaming with auto-resume, asynchronous queue-backed relational persistence, and full session CRUD management.

## 2. Core User Flows & Requirements

### 2.1 Hybrid Multilingual Speech → Selected Target Output Language
- **Input:** Users can select a specific spoken language (`ta-IN`, `hi-IN`, `te-IN`, `en-IN`) for instant browser Web Speech recognition, or `Auto-Detect` for mixed-language speech via Gemini `gemini-3.8-flash` (with automatic RMS silence skipping and automatic fallback to browser speech on HTTP 429 quota exhaustion).
- **Output Control:** User selects **Target Output Language** (`English`, `Tamil`, `Hindi`, `Telugu`, or `Keep Original`).

### 2.2 Resilient WebSocket Streaming & Session Resume
- Every recording session has a persistent `session_id` (UUID) and monotonic `sequence_num`.
- If the WebSocket disconnects mid-speech, the client **buffers unsent chunks in memory** and **auto-reconnects with exponential backoff** (`1s → 2s → 4s`, capped at `8s`).
- On reconnect, the server hydrates existing segments for `session_id` (`session_hydrated`) and continues appending seamlessly.
- Users can also click **Resume** on any saved session in the History Dashboard to append new speech.

### 2.3 Concurrent Multi-User Queue & Idempotent DB Persistence
- WebSocket handlers act as non-blocking **Producers**, pushing finalized segments with a unique `idempotency_key` into an in-process `asyncio.Queue`.
- A background **Consumer Worker** drains the queue into **SQLite** (default) or **PostgreSQL 17** (`DATABASE_URL`), enforcing idempotent inserts and a **3-retry (linear backoff) + in-memory Dead Letter Queue (DLQ)** policy.

### 2.4 Full CRUD Dashboard & Observability
- **CRUD:** Create sessions, search/filter history, view segment-level language tags & latency, inline-edit translated segments, delete sessions, and export `.txt` transcripts.
- **Observability:** Live telemetry bar displaying WebSocket state, Queue Depth, Avg STT Latency (ms), Database engine, and active STT mode (`Gemini Audio` / `WebSpeech`).
