"""SQLite persistence layer for occupancy sessions, waiter visits, and cleaning logs."""

from __future__ import annotations

import sqlite3
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .config import DB_PATH


class DatabaseManager:
    """Thread-safe SQLite storage manager for restaurant analytics."""

    def __init__(self, db_path: Path = DB_PATH) -> None:
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._conn = sqlite3.connect(str(self.db_path), check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        with self._lock:
            self._conn.execute("PRAGMA journal_mode=WAL;")
            self._conn.execute("PRAGMA foreign_keys=ON;")
        self.init_db()

    def init_db(self) -> None:
        """Create the 3 required tables if they do not already exist."""
        with self._lock:
            self._conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS occupancy_sessions (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    table_id TEXT NOT NULL,
                    track_id INTEGER NOT NULL,
                    start_time REAL NOT NULL,
                    end_time REAL NOT NULL,
                    duration_seconds REAL NOT NULL,
                    created_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS waiter_visits (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    table_id TEXT NOT NULL,
                    track_id INTEGER NOT NULL,
                    visit_time REAL NOT NULL,
                    duration_seconds REAL NOT NULL
                );

                CREATE TABLE IF NOT EXISTS cleaning_logs (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    table_id TEXT NOT NULL,
                    marked_dirty_at REAL NOT NULL,
                    cleaned_at REAL NOT NULL,
                    cleaning_duration_seconds REAL NOT NULL
                );

                CREATE INDEX IF NOT EXISTS idx_occupancy_table ON occupancy_sessions(table_id);
                CREATE INDEX IF NOT EXISTS idx_waiter_table ON waiter_visits(table_id);
                CREATE INDEX IF NOT EXISTS idx_cleaning_table ON cleaning_logs(table_id);
                """
            )
            self._conn.commit()

    def close(self) -> None:
        """Close the SQLite connection cleanly."""
        with self._lock:
            self._conn.close()

    @staticmethod
    def _iso_utc(ts: float) -> str:
        return datetime.fromtimestamp(ts, tz=timezone.utc).isoformat()

    def log_occupancy_session(
        self,
        table_id: str,
        track_id: int,
        start_time: float,
        end_time: float,
        duration_seconds: float,
    ) -> int:
        """Insert a completed customer occupancy session."""
        created_at = self._iso_utc(end_time)
        with self._lock:
            cur = self._conn.execute(
                """
                INSERT INTO occupancy_sessions (
                    table_id, track_id, start_time, end_time, duration_seconds, created_at
                ) VALUES (?, ?, ?, ?, ?, ?)
                """,
                (
                    table_id,
                    int(track_id),
                    float(start_time),
                    float(end_time),
                    round(max(0.0, float(duration_seconds)), 2),
                    created_at,
                ),
            )
            self._conn.commit()
            return int(cur.lastrowid)

    def log_waiter_visit(
        self,
        table_id: str,
        track_id: int,
        visit_time: float,
        duration_seconds: float,
    ) -> int:
        """Insert a confirmed waiter service visit."""
        with self._lock:
            cur = self._conn.execute(
                """
                INSERT INTO waiter_visits (
                    table_id, track_id, visit_time, duration_seconds
                ) VALUES (?, ?, ?, ?)
                """,
                (
                    table_id,
                    int(track_id),
                    float(visit_time),
                    round(max(0.0, float(duration_seconds)), 2),
                ),
            )
            self._conn.commit()
            return int(cur.lastrowid)

    def update_waiter_visit_duration(self, visit_id: int, duration_seconds: float) -> None:
        """Update duration of a waiter visit when the waiter leaves the table."""
        with self._lock:
            self._conn.execute(
                "UPDATE waiter_visits SET duration_seconds = ? WHERE id = ?",
                (round(max(0.0, float(duration_seconds)), 2), int(visit_id)),
            )
            self._conn.commit()

    def log_cleaning(
        self,
        table_id: str,
        marked_dirty_at: float,
        cleaned_at: float,
        cleaning_duration_seconds: float,
    ) -> int:
        """Insert a table cleaning confirmation record."""
        with self._lock:
            cur = self._conn.execute(
                """
                INSERT INTO cleaning_logs (
                    table_id, marked_dirty_at, cleaned_at, cleaning_duration_seconds
                ) VALUES (?, ?, ?, ?)
                """,
                (
                    table_id,
                    float(marked_dirty_at),
                    float(cleaned_at),
                    round(max(0.0, float(cleaning_duration_seconds)), 2),
                ),
            )
            self._conn.commit()
            return int(cur.lastrowid)

    def get_analytics(self, table_names: dict[str, str] | None = None) -> dict[str, Any]:
        """Compute summary analytics, per-table metrics, and recent history."""
        table_names = table_names or {}
        with self._lock:
            occ_rows = [
                dict(row)
                for row in self._conn.execute(
                    "SELECT * FROM occupancy_sessions ORDER BY end_time DESC"
                ).fetchall()
            ]
            waiter_rows = [
                dict(row)
                for row in self._conn.execute(
                    "SELECT * FROM waiter_visits ORDER BY visit_time DESC"
                ).fetchall()
            ]
            clean_rows = [
                dict(row)
                for row in self._conn.execute(
                    "SELECT * FROM cleaning_logs ORDER BY cleaned_at DESC"
                ).fetchall()
            ]

        per_table: dict[str, dict[str, Any]] = {}
        for tid, tname in table_names.items():
            per_table[tid] = {
                "table_id": tid,
                "table_name": tname,
                "session_count": 0,
                "total_occupancy_seconds": 0.0,
                "avg_dwell_seconds": 0.0,
                "waiter_visits": 0,
                "cleanings_count": 0,
                "avg_cleaning_seconds": 0.0,
                "_clean_total": 0.0,
            }

        def ensure_table(tid: str) -> dict[str, Any]:
            if tid not in per_table:
                per_table[tid] = {
                    "table_id": tid,
                    "table_name": table_names.get(tid, tid),
                    "session_count": 0,
                    "total_occupancy_seconds": 0.0,
                    "avg_dwell_seconds": 0.0,
                    "waiter_visits": 0,
                    "cleanings_count": 0,
                    "avg_cleaning_seconds": 0.0,
                    "_clean_total": 0.0,
                }
            return per_table[tid]

        for row in occ_rows:
            entry = ensure_table(row["table_id"])
            entry["session_count"] += 1
            entry["total_occupancy_seconds"] += float(row["duration_seconds"])

        for row in waiter_rows:
            entry = ensure_table(row["table_id"])
            entry["waiter_visits"] += 1

        for row in clean_rows:
            entry = ensure_table(row["table_id"])
            entry["cleanings_count"] += 1
            entry["_clean_total"] += float(row["cleaning_duration_seconds"])

        per_table_list: list[dict[str, Any]] = []
        for entry in per_table.values():
            if entry["session_count"] > 0:
                entry["avg_dwell_seconds"] = round(
                    entry["total_occupancy_seconds"] / entry["session_count"], 2
                )
            if entry["cleanings_count"] > 0:
                entry["avg_cleaning_seconds"] = round(
                    entry["_clean_total"] / entry["cleanings_count"], 2
                )
            entry["total_occupancy_seconds"] = round(entry["total_occupancy_seconds"], 2)
            entry.pop("_clean_total", None)
            per_table_list.append(entry)

        per_table_list.sort(key=lambda item: item["table_id"])

        total_sessions = len(occ_rows)
        total_occ_seconds = round(
            sum(float(r["duration_seconds"]) for r in occ_rows), 2
        )
        avg_dwell = (
            round(total_occ_seconds / total_sessions, 2) if total_sessions > 0 else 0.0
        )
        total_waiter_visits = len(waiter_rows)
        total_cleanings = len(clean_rows)
        avg_cleaning = (
            round(
                sum(float(r["cleaning_duration_seconds"]) for r in clean_rows)
                / total_cleanings,
                2,
            )
            if total_cleanings > 0
            else 0.0
        )

        # Format timestamps for UI readability
        recent_sessions = [
            {
                **r,
                "table_name": table_names.get(r["table_id"], r["table_id"]),
                "start_iso": self._iso_utc(r["start_time"]),
                "end_iso": self._iso_utc(r["end_time"]),
            }
            for r in occ_rows[:50]
        ]
        recent_waiter_visits = [
            {
                **r,
                "table_name": table_names.get(r["table_id"], r["table_id"]),
                "visit_iso": self._iso_utc(r["visit_time"]),
            }
            for r in waiter_rows[:50]
        ]
        recent_cleanings = [
            {
                **r,
                "table_name": table_names.get(r["table_id"], r["table_id"]),
                "cleaned_iso": self._iso_utc(r["cleaned_at"]),
            }
            for r in clean_rows[:50]
        ]

        return {
            "generated_at": time.time(),
            "summary": {
                "total_sessions": total_sessions,
                "total_occupancy_seconds": total_occ_seconds,
                "avg_dwell_seconds": avg_dwell,
                "total_waiter_visits": total_waiter_visits,
                "total_cleanings": total_cleanings,
                "avg_cleaning_seconds": avg_cleaning,
            },
            "per_table": per_table_list,
            "recent_sessions": recent_sessions,
            "recent_waiter_visits": recent_waiter_visits,
            "recent_cleanings": recent_cleanings,
        }

    def get_export_records(self) -> dict[str, list[dict[str, Any]]]:
        """Return all stored rows across the 3 tables for JSON/CSV export."""
        with self._lock:
            occ = [
                dict(r)
                for r in self._conn.execute(
                    "SELECT * FROM occupancy_sessions ORDER BY start_time ASC"
                ).fetchall()
            ]
            visits = [
                dict(r)
                for r in self._conn.execute(
                    "SELECT * FROM waiter_visits ORDER BY visit_time ASC"
                ).fetchall()
            ]
            cleanings = [
                dict(r)
                for r in self._conn.execute(
                    "SELECT * FROM cleaning_logs ORDER BY marked_dirty_at ASC"
                ).fetchall()
            ]
        return {
            "occupancy_sessions": occ,
            "waiter_visits": visits,
            "cleaning_logs": cleanings,
        }
