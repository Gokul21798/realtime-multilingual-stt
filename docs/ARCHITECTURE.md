# System Architecture: Real-Time Multilingual STT & Translation Studio

## 1. High-Level Architecture

```mermaid
flowchart LR
    U["Browser Mic (Web Speech API / 3s MediaRecorder + Silence Skip)"] -->|"final_text or audio_chunk + session_id"| WS["FastAPI WebSocket Gateway (/ws/transcribe/{session_id})"]
    WS -->|"Auto-Detect audio_chunk"| STT["Gemini 3.8 Flash Audio + Cooldown"]
    WS -->|"Web Speech final_text / Fallback"| TR["Gemini / Free Translate Fallback"]
    STT -->|"On 429 Quota"| FB["Auto-Switch to Browser Speech (hi-IN)"]
    WS -->|"Stream segment_committed"| U
    WS -->|"Non-Blocking Enqueue (idempotency_key)"| Q["In-Process asyncio.Queue Worker"]
    Q -->|"3x Linear Retry (0.2s, 0.4s, 0.6s)"| DB[("SQLite Default / PostgreSQL 17 via DATABASE_URL")]
    Q -->|"On Exhausted Retries"| DLQ["In-Memory Dead Letter Queue (DLQ)"]
```

## 2. Two Speech-to-Text Paths
1. **Single-Language Mode (`ta-IN`, `hi-IN`, `te-IN`, `en-IN`):** Browser Web Speech API (`SpeechRecognition`) sends `final_text` frames over WebSocket for instant transcription and server-side translation without using Gemini audio quota.
2. **Auto-Detect Mode (Mixed TA / HI / TE / EN):** Browser `MediaRecorder` captures self-contained 3-second WebM clips, skips silent clips below the RMS threshold (`0.015`), and streams `audio_chunk` frames to `gemini-3.8-flash`. On HTTP 429 quota exhaustion, the backend activates a cooldown and the UI automatically switches to browser speech (`hi-IN`).

## 3. Database Schema (Normalized 2-Table Design)
1. **`transcription_sessions`**
   - `id` (`VARCHAR(64)` / `TEXT` PK), `title`, `input_language`, `target_language`, `status`, `avg_latency_ms`, `created_at`, `updated_at`
2. **`transcript_segments`**
   - `id` (`SERIAL` / `INTEGER` PK), `session_id` (FK → `transcription_sessions.id` `ON DELETE CASCADE`), `sequence_num`, `idempotency_key` (`UNIQUE`), `original_text`, `translated_text`, `detected_language`, `latency_ms`, `created_at`

## 4. Async Queue & Idempotency
- **Decoupled Latency:** `TranscriptionQueueWorker` uses a lazily bound `asyncio.Queue` so DB commits do not block live WebSocket responses.
- **Retry & DLQ:** Failed DB writes retry 3 times with linear backoff (`0.2s`, `0.4s`, `0.6s`) before moving to an in-memory DLQ exposed at `/api/metrics`.
- **Reconnect Safety:** Replayed frames carrying an existing `idempotency_key` are safely ignored via DB `UNIQUE` constraint.

## 5. Known Limitations
- **SQLite on Render Free Tier:** The ephemeral container filesystem resets on redeploy or restart; set `DATABASE_URL` to managed PostgreSQL (e.g., Neon, Supabase, or Render Postgres) for durable cloud storage.
- **In-Process Queue (Single Instance):** `asyncio.Queue` and the in-memory DLQ run inside the single FastAPI process, so horizontal scaling across multiple workers would require an external broker.
