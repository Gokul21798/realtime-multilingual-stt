import asyncio
import logging
from typing import Dict, Any, List, Optional
from app.db.database import insert_segment_idempotent

logger = logging.getLogger("stt.queue")


class TranscriptionQueueWorker:
    """
    Non-blocking Producer-Consumer Queue for concurrent multi-user WebSocket streams.
    Decouples real-time STT response latency from PostgreSQL disk commits,
    with idempotency keys, 3x retry, and Dead Letter Queue (DLQ) fallback.
    """

    def __init__(self, max_retries: int = 3):
        self.queue: Optional[asyncio.Queue] = None
        self._loop: Optional[asyncio.AbstractEventLoop] = None
        self.dlq: List[Dict[str, Any]] = []
        self.max_retries = max_retries
        self.processed_count = 0
        self.duplicate_skips = 0
        self.failed_count = 0
        self._worker_task: Optional[asyncio.Task] = None

    def _ensure_loop_queue(self):
        loop = asyncio.get_running_loop()
        if self.queue is None or self._loop is not loop:
            self.queue = asyncio.Queue()
            self._loop = loop
            self._worker_task = None

    def start(self):
        self._ensure_loop_queue()
        if self._worker_task is None or self._worker_task.done():
            self._worker_task = asyncio.create_task(self._consume_loop())
            logger.info("Async DB Queue Worker started")

    async def stop(self):
        if self.queue is not None and self._worker_task and not self._worker_task.done():
            await self.queue.join()
            self._worker_task.cancel()

    async def enqueue(self, payload: Dict[str, Any]):
        self.start()
        await self.queue.put(payload)

    def metrics(self) -> Dict[str, Any]:
        return {
            "queue_depth": self.queue.qsize() if self.queue else 0,
            "processed_count": self.processed_count,
            "duplicate_skips": self.duplicate_skips,
            "dlq_depth": len(self.dlq),
            "failed_count": self.failed_count,
            "worker_running": bool(self._worker_task and not self._worker_task.done()),
        }

    async def _process_item(self, item: Dict[str, Any]):
        for attempt in range(1, self.max_retries + 1):
            try:
                inserted = await asyncio.to_thread(
                    insert_segment_idempotent,
                    session_id=item["session_id"],
                    sequence_num=item["sequence_num"],
                    idempotency_key=item["idempotency_key"],
                    original_text=item["original_text"],
                    translated_text=item["translated_text"],
                    detected_language=item["detected_language"],
                    latency_ms=item["latency_ms"],
                    title=item.get("title", "Live Multilingual Session"),
                    input_language=item.get("input_language", "auto"),
                    target_language=item.get("target_language", "English"),
                )
                if inserted is None:
                    self.duplicate_skips += 1
                else:
                    self.processed_count += 1
                return
            except Exception as exc:
                logger.warning(f"DB write attempt {attempt} failed: {exc}")
                if attempt == self.max_retries:
                    self.failed_count += 1
                    self.dlq.append({"item": item, "error": str(exc)})
                else:
                    await asyncio.sleep(0.2 * attempt)

    async def _consume_loop(self):
        while True:
            item = await self.queue.get()
            try:
                await self._process_item(item)
            finally:
                self.queue.task_done()


queue_worker = TranscriptionQueueWorker()
