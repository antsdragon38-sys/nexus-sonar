from __future__ import annotations

import json
import os
import sqlite3
import threading
import time
from pathlib import Path
from typing import Any


class SonarStore:
    def __init__(self, db_path: str | None = None) -> None:
        raw_path = db_path or os.environ.get("SONAR_DB_PATH", "data/sonar_history.db")
        self.db_path = Path(raw_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        self._init_db()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.db_path), timeout=10.0)
        conn.row_factory = sqlite3.Row
        return conn

    def _init_db(self) -> None:
        with self._lock, self._connect() as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS cycle_metrics (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    ts_epoch REAL NOT NULL,
                    cycle_num INTEGER NOT NULL,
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
        with self._lock, self._connect() as conn:
            conn.execute(
                """
                INSERT INTO cycle_metrics (
                    ts_epoch, cycle_num, duration_ms, cached_symbols, universe_size, pepites_count, error_text
                ) VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    now,
                    int(cycle_num),
                    max(0.0, float(duration_ms)),
                    int(cached_symbols),
                    int(universe_size),
                    len(pepites),
                    str(error_text or "")[:300],
                ),
            )
            for item in pepites[:25]:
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
                        float(item.get("score_global") or 0.0),
                        float(item.get("vol_ratio") or 0.0),
                        str(item.get("risk_flag") or ""),
                        json.dumps(item, ensure_ascii=False),
                    ),
                )

    def stats(self) -> dict[str, Any]:
        with self._lock, self._connect() as conn:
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
        return {
            "db_path": str(self.db_path),
            "persisted_cycles": int(row["total_cycles"]) if row else 0,
            "avg_cycle_ms": round(float(row["avg_cycle_ms"]), 1) if row else 0.0,
            "max_cycle_ms": round(float(row["max_cycle_ms"]), 1) if row else 0.0,
            "persisted_snapshots": int(snap_count["n"]) if snap_count else 0,
        }
