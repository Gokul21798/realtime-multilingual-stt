# System Architecture: Real-Time Multilingual STT & Translation Studio

## 1. High-Level Architecture

```mermaid
flowchart LR
    U["Browser Mic (MediaRecorder + Audio Analyser)"] -->|"Audio Chunks + session_id + target_lang"| WS["FastAPI WebSocket Gateway (/ws/transcribe/{session_id})"]
    WS -->|"1. Transcribe & Translate"| STT["Gemini 2.5 Audio / STT Engine"]
    STT -->|"2. Live Segment (<500ms)"| WS
    WS -->|"3. Stream to UI"| U
    WS -->|"4. Non-Blocking Enqueue (idempotency_key)"| Q["Async Queue / Redis Stream"]
    Q -->|"5. Background Worker + 3x Retry"| DB[("PostgreSQL 17 (Sessions + Segments)")]
    Q -->|"On Exhausted Retries"| DLQ["Dead Letter Queue (DLQ)"]
```

## 2. Database Schema (Normalized 2-Table Design)

1. **`transcription_sessions`**
   - `id` (UUID PK), `title`, `input_language`, `target_language`, `status` (`active` / `completed`), `avg_latency_ms`, `created_at`, `updated_at`
2. **`transcript_segments`**
   - `id` (Serial PK), `session_id` (FK → `transcription_sessions.id` CASCADE), `sequence_num`, `idempotency_key` (UNIQUE), `original_text`, `translated_text`, `detected_language`, `latency_ms`, `created_at`

## 3. Why Async Queue + Idempotency?
- **Decoupled Latency:** User sees live transcribed/translated text immediately without waiting for DB disk commits.
- **Concurrency Safety:** Multiple simultaneous users push to the queue in `O(1)` time while the worker manages PostgreSQL pool connections cleanly.
- **Reconnect Safety:** If a client reconnects and replays an unacknowledged segment, `idempotency_key` guarantees zero duplicate rows.
