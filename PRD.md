# Product Requirements Document (PRD): Real-Time Multilingual Speech-to-Text & Translation Studio

## 1. Objective
Build a production-grade, real-time multilingual **Speech-to-Text (STT) & Translation** web application capable of handling concurrent users, mixed-language Indian speech (Tamil, Hindi, Telugu, English), resilient WebSocket streaming with auto-resume, asynchronous queue-backed PostgreSQL persistence, and full CRUD management.

## 2. Core User Flows & Requirements

### 2.1 Any-Language Speech → Selected Target Output Language
- **Input:** User may speak in **Tamil, Hindi, Telugu, English, or code-mixed speech** (e.g., Tanglish / Hinglish).
- **Output Control:** User selects **Target Output Language** (`English`, `Tamil`, `Hindi`, `Telugu`, or `Keep Original`).
- **Behavior:** Regardless of the spoken language, the STT engine transcribes the original utterance, detects the spoken language (`TA`, `HI`, `TE`, `EN`), and **translates/outputs it into the selected Target Output Language** in real time.

### 2.2 Resilient WebSocket Streaming & Session Resume
- **Problem:** Network blips or free-tier timeouts can drop WebSocket connections mid-speech.
- **Solution:**
  - Every recording session is assigned a persistent `session_id` (UUID) and monotonic `sequence_num`.
  - If the WebSocket disconnects mid-speech, the client **buffers chunks in memory** and **auto-reconnects with exponential backoff** (`1s → 2s → 4s`).
  - On reconnect, the server hydrates existing segments for `session_id` and **continues appending seamlessly** without losing prior text or restarting from scratch.
  - Users can also click **Resume** on any saved session in the History Dashboard to append new speech to it.

### 2.3 Concurrent Multi-User Queue & Idempotent DB Persistence
- **Problem:** Direct synchronous DB writes inside WebSocket handlers exhaust PostgreSQL connection pools and spike audio latency under concurrent load.
- **Solution (`Producer → Queue → Worker → DB`):**
  - WebSocket handler acts as a non-blocking **Producer**, pushing finalized segments with a unique `idempotency_key` into an async queue (`asyncio.Queue` / Redis-ready).
  - A background **Consumer Worker** drains the queue into **PostgreSQL 17** (with SQLite fallback for local dev), enforcing idempotent inserts (`ON CONFLICT DO NOTHING`) and a **3-retry + Dead Letter Queue (DLQ)** policy.

### 2.4 Full CRUD Dashboard & Observability
- **CRUD:** Create sessions, search/filter history, view segment-level language tags & timestamps, inline-edit transcripts, delete sessions/segments, and export `.txt` / `.json`.
- **Observability:** Live telemetry bar displaying WebSocket state, Queue Depth, Processed Count, Avg STT Latency (ms), and Database engine.
