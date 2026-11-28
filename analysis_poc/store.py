"""Separate SQLite store for optional analysis results (never edits the session DB)."""

from __future__ import annotations

from datetime import datetime, timezone
import json
import sqlite3
import threading
from pathlib import Path
from typing import Any

from .core import AnalysisResult


class AnalysisResultStore:
    def __init__(self, database_path: str | Path):
        self.database_path = str(Path(database_path).expanduser().resolve())
        Path(self.database_path).parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._db = sqlite3.connect(self.database_path, check_same_thread=False)
        self._db.execute("PRAGMA journal_mode=WAL")
        self._db.execute("PRAGMA synchronous=NORMAL")
        self._db.execute(
            """CREATE TABLE IF NOT EXISTS analysis_results (
                   event_id TEXT PRIMARY KEY,
                   status TEXT NOT NULL,
                   result_json TEXT,
                   error TEXT,
                   updated_utc TEXT NOT NULL
               )""")
        self._db.commit()

    @staticmethod
    def _now() -> str:
        return datetime.now(timezone.utc).isoformat()

    def complete(self, result: AnalysisResult) -> None:
        value = result.to_dict()
        value["created_utc"] = value.get("created_utc") or self._now()
        with self._lock:
            self._db.execute(
                """INSERT INTO analysis_results
                   (event_id, status, result_json, error, updated_utc)
                   VALUES (?, 'complete', ?, NULL, ?)
                   ON CONFLICT(event_id) DO UPDATE SET
                     status='complete', result_json=excluded.result_json,
                     error=NULL, updated_utc=excluded.updated_utc""",
                (result.event_id, json.dumps(value, sort_keys=True), self._now()),
            )
            self._db.commit()

    def fail(self, event_id: str, message: str) -> None:
        # Keep failure text short; callers should not persist audio or identity data.
        message = " ".join(str(message).split())[:500]
        with self._lock:
            self._db.execute(
                """INSERT INTO analysis_results
                   (event_id, status, result_json, error, updated_utc)
                   VALUES (?, 'failed', NULL, ?, ?)
                   ON CONFLICT(event_id) DO UPDATE SET
                     status='failed', result_json=NULL,
                     error=excluded.error, updated_utc=excluded.updated_utc""",
                (event_id, message, self._now()),
            )
            self._db.commit()

    def get(self, event_id: str) -> dict[str, Any] | None:
        with self._lock:
            row = self._db.execute(
                "SELECT status, result_json, error, updated_utc "
                "FROM analysis_results WHERE event_id=?", (event_id,)
            ).fetchone()
        if row is None:
            return None
        status, result_json, error, updated_utc = row
        return {
            "event_id": event_id,
            "status": status,
            "result": json.loads(result_json) if result_json else None,
            "error": error,
            "updated_utc": updated_utc,
        }

    def list(self) -> list[dict[str, Any]]:
        with self._lock:
            ids = [row[0] for row in self._db.execute(
                "SELECT event_id FROM analysis_results ORDER BY updated_utc, event_id"
            )]
        return [self.get(event_id) for event_id in ids]  # type: ignore[list-item]

    def close(self) -> None:
        with self._lock:
            self._db.close()
