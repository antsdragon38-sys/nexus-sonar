from __future__ import annotations

import json
import math
import os
import sqlite3
import threading
import time
from pathlib import Path
from typing import Any


def _sanitize_json(value: Any) -> Any:
    if isinstance(value, float):
        return value if math.isfinite(value) else None
    if isinstance(value, dict):
        return {str(k): _sanitize_json(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_sanitize_json(v) for v in value]
    return value


class SonarStore:
    def __init__(self, db_path: str | None = None, max_snapshots: int = 5000) -> None:
        raw_path = db_path or os.environ.get("SONAR_DB_PATH", "data/sonar_history.db")
        self.db_path = Path(raw_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.max_snapshots = max(500, int(max_snapshots))
        self._lock = threading.Lock()
        self._init_db()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.db_path), timeout=15.0)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA busy_timeout=15000")
        return conn

    def _init_db(self) -> None:
        with self._lock:
            conn = self._connect()
            try:
                with conn:
                    conn.execute(
                        """
                        CREATE TABLE IF NOT EXISTS cycle_metrics (
                            id INTEGER PRIMARY KEY AUTOINCREMENT,
                            ts_epoch REAL NOT NULL,
                            cycle_num INTEGER NOT NULL UNIQUE,
                            duration_ms REAL NOT NULL,
                            cached_symbols INTEGER NOT NULL,
                            universe_size INTEGER NOT NULL,
                            pepites_count INTEGER NOT NULL,
                            error_text TEXT NOT NULL DEFAULT ''
                        )
                        """
                    )
                    conn.execute(
                        """
                        CREATE TABLE IF NOT EXISTS signal_snapshots (
                            id INTEGER PRIMARY KEY AUTOINCREMENT,
                            ts_epoch REAL NOT NULL,
                            symbol TEXT NOT NULL,
                            phase TEXT NOT NULL,
                            score_global REAL NOT NULL,
                            vol_ratio REAL NOT NULL,
                            risk_flag TEXT NOT NULL,
                            payload_json TEXT NOT NULL
                        )
                        """
                    )
                    conn.execute(
                        "CREATE INDEX IF NOT EXISTS idx_snapshots_symbol_ts ON signal_snapshots(symbol, ts_epoch)"
                    )
            finally:
                conn.close()

    def record_cycle(
        self,
        cycle_num: int,
        duration_ms: float,
        cached_symbols: int,
        universe_size: int,
        pepites: list[dict[str, Any]],
        error_text: str = "",
    ) -> None:
        now = time.time()
        safe_duration = max(0.0, float(duration_ms)) if math.isfinite(float(duration_ms)) else 0.0
        with self._lock:
            conn = self._connect()
            try:
                with conn:
                    cur = conn.execute(
                        """
                        INSERT OR IGNORE INTO cycle_metrics (
                            ts_epoch, cycle_num, duration_ms, cached_symbols, universe_size, pepites_count, error_text
                        ) VALUES (?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            now,
                            int(cycle_num),
                            safe_duration,
                            int(cached_symbols),
                            int(universe_size),
                            len(pepites),
                            str(error_text or "")[:300],
                        ),
                    )
                    if cur.rowcount == 0:
                        return
                    for item in pepites[:25]:
                        score_v = float(item.get("score_global") or 0.0)
                        vol_v = float(item.get("vol_ratio") or 0.0)
                        conn.execute(
                            """
                            INSERT INTO signal_snapshots (
                                ts_epoch, symbol, phase, score_global, vol_ratio, risk_flag, payload_json
                            ) VALUES (?, ?, ?, ?, ?, ?, ?)
                            """,
                            (
                                now,
                                str(item.get("symbol") or ""),
                                str(item.get("phase") or ""),
                                score_v if math.isfinite(score_v) else 0.0,
                                vol_v if math.isfinite(vol_v) else 0.0,
                                str(item.get("risk_flag") or ""),
                                json.dumps(_sanitize_json(item), ensure_ascii=False, allow_nan=False),
                            ),
                        )
                    conn.execute(
                        """
                        DELETE FROM signal_snapshots
                        WHERE id NOT IN (
                            SELECT id FROM signal_snapshots ORDER BY id DESC LIMIT ?
                        )
                        """,
                        (self.max_snapshots,),
                    )
            finally:
                conn.close()

    def stats(self) -> dict[str, Any]:
        with self._lock:
            conn = self._connect()
            try:
                row = conn.execute(
                    """
                    SELECT
                        COUNT(*) AS total_cycles,
                        COALESCE(AVG(duration_ms), 0.0) AS avg_cycle_ms,
                        COALESCE(MAX(duration_ms), 0.0) AS max_cycle_ms
                    FROM cycle_metrics
                    """
                ).fetchone()
                snap_count = conn.execute("SELECT COUNT(*) AS n FROM signal_snapshots").fetchone()
            finally:
                conn.close()
        return {
            "db_path": str(self.db_path),
            "persisted_cycles": int(row["total_cycles"]) if row else 0,
            "avg_cycle_ms": round(float(row["avg_cycle_ms"]), 1) if row else 0.0,
            "max_cycle_ms": round(float(row["max_cycle_ms"]), 1) if row else 0.0,
            "persisted_snapshots": int(snap_count["n"]) if snap_count else 0,
        }
