"""Bounded background analysis worker; submit() is non-blocking for capture."""

from __future__ import annotations

import queue
import threading
from collections.abc import Callable

from .core import AnalysisResult, TransmissionEvent
from .store import AnalysisResultStore

Analyzer = Callable[[TransmissionEvent], AnalysisResult]


class BoundedAnalysisWorker:
    def __init__(self, analyzer: Analyzer, store: AnalysisResultStore,
                 *, max_pending: int = 64):
        if max_pending < 1:
            raise ValueError("max_pending must be at least 1")
        self.analyzer = analyzer
        self.store = store
        self._queue: queue.Queue[TransmissionEvent | None] = queue.Queue(max_pending)
        self._thread: threading.Thread | None = None
        self._lock = threading.Lock()
        self._accepting = False
        self.submitted = 0
        self.rejected = 0
        self.completed = 0
        self.failed = 0

    def start(self) -> None:
        with self._lock:
            if self._thread and self._thread.is_alive():
                return
            self._accepting = True
            self._thread = threading.Thread(
                target=self._run, name="frs-analysis", daemon=True)
            self._thread.start()

    def submit(self, event: TransmissionEvent) -> bool:
        """Enqueue without waiting; false means analysis skipped, not capture."""
        with self._lock:
            if not self._accepting:
                self.rejected += 1
                return False
            try:
                self._queue.put_nowait(event)
            except queue.Full:
                self.rejected += 1
                return False
            self.submitted += 1
            return True

    def stats(self) -> dict[str, int]:
        return {
            "pending": self._queue.qsize(),
            "capacity": self._queue.maxsize,
            "submitted": self.submitted,
            "rejected": self.rejected,
            "completed": self.completed,
            "failed": self.failed,
        }

    def _run(self) -> None:
        while True:
            event = self._queue.get()
            try:
                if event is None:
                    return
                try:
                    result = self.analyzer(event)
                    if result.event_id != event.event_id:
                        raise ValueError("analyzer returned a different event_id")
                    self.store.complete(result)
                    self.completed += 1
                except Exception as error:
                    self.store.fail(event.event_id, f"{type(error).__name__}: {error}")
                    self.failed += 1
            finally:
                self._queue.task_done()

    def join(self) -> None:
        self._queue.join()

    def stop(self, *, drain: bool = True, timeout: float = 5.0) -> bool:
        with self._lock:
            self._accepting = False
            thread = self._thread
        if thread is None:
            return True
        if drain:
            self._queue.join()
        try:
            self._queue.put(None, timeout=max(0.0, timeout))
        except queue.Full:
            return False
        thread.join(max(0.0, timeout))
        return not thread.is_alive()
