"""Shapely geofencing and deterministic state machine for customers, waiters, and tables."""

from __future__ import annotations

import json
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from shapely.geometry import Point, Polygon

from .config import (
    CANDIDATE_FLICKER_GRACE_SECONDS,
    CUSTOMER_DWELL_SECONDS,
    LEAVE_GRACE_SECONDS,
    WAITER_MIN_UNIQUE_TABLES,
    WAITER_MIN_ZONE_DWELL_SECONDS,
    WAITER_OBSERVATION_WINDOW,
    WAITER_SERVE_SECONDS,
    ZONES_PATH,
)
from .db import DatabaseManager
from .tracker import TrackedPerson


@dataclass
class TableRuntime:
    """Mutable runtime state for a single configured table zone."""

    table_id: str
    table_name: str
    capacity: int
    norm_points: list[list[float]]
    status: str = "AVAILABLE"  # AVAILABLE | OCCUPIED | NEEDS_CLEANING
    status_before_occupied: str = "AVAILABLE"
    current_occupants: set[int] = field(default_factory=set)
    active_since: float | None = None
    total_completed_seconds: float = 0.0
    waiter_visits: int = 0
    marked_dirty_at: float | None = None
    last_cleaned_at: float | None = None


@dataclass
class ActiveOccupancySession:
    """Active seated customer session awaiting completion or waiter cancellation."""

    table_id: str
    track_id: int
    start_time: float


@dataclass
class TrackState:
    """Per-track customer and waiter state machine data."""

    track_id: int
    last_seen: float
    xyxy: tuple[float, float, float, float] = (0.0, 0.0, 0.0, 0.0)
    centroid_px: tuple[float, float] = (0.0, 0.0)

    # Customer state machine
    customer_state: str = "WALKING"  # WALKING | AT_TABLE
    candidate_table_id: str | None = None
    candidate_enter_time: float | None = None
    candidate_last_in_zone: float | None = None
    active_table_id: str | None = None
    leave_start_time: float | None = None

    # Waiter classification tracking
    is_waiter: bool = False
    zone_visit_table_id: str | None = None
    zone_visit_enter_time: float | None = None
    zone_visit_qualified_current: bool = False
    qualified_zone_visits: list[tuple[str, float]] = field(default_factory=list)

    # Waiter state machine
    waiter_state: str = "IDLE"  # IDLE | APPROACHING | SERVING
    waiter_table_id: str | None = None
    waiter_enter_time: float | None = None
    waiter_leave_start_time: float | None = None
    waiter_visit_db_id: int | None = None


class RestaurantLogic:
    """Core deterministic state machine and Shapely polygon geofencing engine."""

    def __init__(
        self,
        db: DatabaseManager,
        zones_path: Path = ZONES_PATH,
    ) -> None:
        self.db = db
        self.zones_path = Path(zones_path)
        self._lock = threading.RLock()

        self.tables: dict[str, TableRuntime] = {}
        self.tracks: dict[int, TrackState] = {}
        self.active_sessions: dict[tuple[str, int], ActiveOccupancySession] = {}
        self._last_update_ts: float | None = None

        # Cache scaled Shapely polygons per (width, height)
        self._poly_cache_dims: tuple[int, int] | None = None
        self._scaled_polygons: dict[str, Polygon] = {}

        self.load_zones_from_disk()

    def load_zones_from_disk(self) -> list[dict[str, Any]]:
        """Load normalized zones from zones.json; create an empty file if missing."""
        if not self.zones_path.exists():
            self.zones_path.parent.mkdir(parents=True, exist_ok=True)
            self.zones_path.write_text("[]", encoding="utf-8")
            self.reload_zones([])
            return []

        raw = json.loads(self.zones_path.read_text(encoding="utf-8"))
        zones = raw if isinstance(raw, list) else raw.get("zones", [])
        self.reload_zones(zones)
        return self.get_zones()

    def save_zones_to_disk(self, zones: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """Persist normalized zones to zones.json and reload state cleanly."""
        self.zones_path.parent.mkdir(parents=True, exist_ok=True)
        normalized = []
        for z in zones:
            normalized.append(
                {
                    "id": str(z["id"]),
                    "name": str(z["name"]),
                    "capacity": int(z.get("capacity", 4)),
                    "points": [
                        [round(float(p[0]), 6), round(float(p[1]), 6)]
                        for p in z["points"]
                    ],
                }
            )
        self.zones_path.write_text(
            json.dumps(normalized, indent=2), encoding="utf-8"
        )
        self.reload_zones(normalized)
        return self.get_zones()

    def reload_zones(self, zones: list[dict[str, Any]]) -> None:
        """Reload table zones while preserving non-active stats for unchanged table IDs."""
        with self._lock:
            self.finalize()
            old_tables = self.tables
            new_tables: dict[str, TableRuntime] = {}
            for z in zones:
                tid = str(z["id"])
                prev = old_tables.get(tid)
                points = [[float(p[0]), float(p[1])] for p in z["points"]]
                new_tables[tid] = TableRuntime(
                    table_id=tid,
                    table_name=str(z["name"]),
                    capacity=int(z.get("capacity", 4)),
                    norm_points=points,
                    status=prev.status if prev and prev.status != "OCCUPIED" else "AVAILABLE",
                    status_before_occupied="AVAILABLE",
                    total_completed_seconds=prev.total_completed_seconds if prev else 0.0,
                    waiter_visits=prev.waiter_visits if prev else 0,
                    marked_dirty_at=prev.marked_dirty_at if prev else None,
                    last_cleaned_at=prev.last_cleaned_at if prev else None,
                )
            self.tables = new_tables
            self._poly_cache_dims = None
            self._scaled_polygons = {}

    def _get_scaled_polygons(self, width: int, height: int) -> dict[str, Polygon]:
        """Scale normalized [0.0, 1.0] polygons to actual frame pixel dimensions."""
        dims = (max(1, int(width)), max(1, int(height)))
        if self._poly_cache_dims == dims and self._scaled_polygons:
            return self._scaled_polygons

        scaled: dict[str, Polygon] = {}
        w, h = dims
        for tid, table in self.tables.items():
            if len(table.norm_points) < 3:
                continue
            pts_px = [(pt[0] * w, pt[1] * h) for pt in table.norm_points]
            poly = Polygon(pts_px)
            if not poly.is_valid:
                poly = poly.buffer(0)
            if not poly.is_empty:
                scaled[tid] = poly

        self._poly_cache_dims = dims
        self._scaled_polygons = scaled
        return scaled

    def _find_containing_table(
        self,
        centroid_px: tuple[float, float],
        scaled_polygons: dict[str, Polygon],
        frame_width: int,
        frame_height: int,
    ) -> str | None:
        """Return the table_id containing the geometric centroid (with minor chair-edge margin)."""
        point = Point(centroid_px[0], centroid_px[1])
        for tid, poly in scaled_polygons.items():
            if poly.covers(point):
                return tid

        # Slight seating-edge cushion (~1% of frame min dimension) for chair-edge centroids
        margin = max(4.0, 0.01 * min(frame_width, frame_height))
        best_tid: str | None = None
        best_dist = margin
        for tid, poly in scaled_polygons.items():
            dist = poly.distance(point)
            if dist <= best_dist:
                best_dist = dist
                best_tid = tid
        return best_tid

    def _close_occupancy(
        self,
        table_id: str,
        track_id: int,
        end_time: float,
        cancelled_as_waiter: bool = False,
    ) -> None:
        """Close an active occupancy session, update table state, and persist to SQLite."""
        key = (table_id, track_id)
        session = self.active_sessions.pop(key, None)
        table = self.tables.get(table_id)

        if session is not None and not cancelled_as_waiter:
            duration = max(0.0, end_time - session.start_time)
            self.db.log_occupancy_session(
                table_id=table_id,
                track_id=track_id,
                start_time=session.start_time,
                end_time=end_time,
                duration_seconds=duration,
            )

        if table is None:
            return

        table.current_occupants.discard(track_id)

        if len(table.current_occupants) == 0:
            if cancelled_as_waiter:
                table.active_since = None
                table.status = table.status_before_occupied
            else:
                if table.active_since is not None:
                    table.total_completed_seconds += max(0.0, end_time - table.active_since)
                    table.active_since = None
                table.status = "NEEDS_CLEANING"
                table.marked_dirty_at = end_time

    def _close_waiter_visit(self, ts: TrackState, end_time: float) -> None:
        """Finalize waiter SERVING state and update SQLite duration if needed."""
        if (
            ts.waiter_state == "SERVING"
            and ts.waiter_visit_db_id is not None
            and ts.waiter_enter_time is not None
        ):
            dur = max(0.0, end_time - ts.waiter_enter_time)
            self.db.update_waiter_visit_duration(ts.waiter_visit_db_id, dur)
        ts.waiter_state = "IDLE"
        ts.waiter_table_id = None
        ts.waiter_enter_time = None
        ts.waiter_leave_start_time = None
        ts.waiter_visit_db_id = None

    def _update_waiter_classification(
        self,
        ts: TrackState,
        current_table_id: str | None,
        now: float,
    ) -> None:
        """Evaluate anti false-positive waiter classification and handle status promotion."""
        cutoff = now - WAITER_OBSERVATION_WINDOW
        ts.qualified_zone_visits = [
            (tid, seen_ts)
            for (tid, seen_ts) in ts.qualified_zone_visits
            if seen_ts >= cutoff
        ]

        if current_table_id is not None:
            if ts.zone_visit_table_id != current_table_id:
                ts.zone_visit_table_id = current_table_id
                ts.zone_visit_enter_time = now
                ts.zone_visit_qualified_current = False
            elif (
                not ts.zone_visit_qualified_current
                and ts.zone_visit_enter_time is not None
                and (now - ts.zone_visit_enter_time) >= WAITER_MIN_ZONE_DWELL_SECONDS
            ):
                ts.zone_visit_qualified_current = True
                ts.qualified_zone_visits.append((current_table_id, now))
        else:
            ts.zone_visit_table_id = None
            ts.zone_visit_enter_time = None
            ts.zone_visit_qualified_current = False

        if not ts.is_waiter:
            unique_tables = {tid for tid, _ in ts.qualified_zone_visits}
            if len(unique_tables) >= WAITER_MIN_UNIQUE_TABLES:
                ts.is_waiter = True
                if ts.customer_state == "AT_TABLE" and ts.active_table_id is not None:
                    self._close_occupancy(
                        table_id=ts.active_table_id,
                        track_id=ts.track_id,
                        end_time=now,
                        cancelled_as_waiter=True,
                    )
                ts.customer_state = "WALKING"
                ts.active_table_id = None
                ts.candidate_table_id = None
                ts.candidate_enter_time = None
                ts.candidate_last_in_zone = None
                ts.leave_start_time = None

                if current_table_id is not None:
                    ts.waiter_state = "APPROACHING"
                    ts.waiter_table_id = current_table_id
                    ts.waiter_enter_time = ts.zone_visit_enter_time or now
                    ts.waiter_leave_start_time = None

    def _update_customer_state(
        self,
        ts: TrackState,
        current_table_id: str | None,
        is_visible: bool,
        now: float,
    ) -> None:
        """Advance customer WALKING <-> AT_TABLE state machine with flicker tolerance."""
        if ts.customer_state == "WALKING":
            if is_visible and current_table_id is not None:
                if ts.candidate_table_id != current_table_id:
                    ts.candidate_table_id = current_table_id
                    ts.candidate_enter_time = now
                    ts.candidate_last_in_zone = now
                else:
                    ts.candidate_last_in_zone = now
                    if (
                        ts.candidate_enter_time is not None
                        and (now - ts.candidate_enter_time) >= CUSTOMER_DWELL_SECONDS
                    ):
                        table = self.tables.get(current_table_id)
                        if table is not None:
                            ts.customer_state = "AT_TABLE"
                            ts.active_table_id = current_table_id
                            ts.leave_start_time = None

                            start_ts = ts.candidate_enter_time
                            self.active_sessions[(current_table_id, ts.track_id)] = (
                                ActiveOccupancySession(
                                    table_id=current_table_id,
                                    track_id=ts.track_id,
                                    start_time=start_ts,
                                )
                            )
                            if len(table.current_occupants) == 0:
                                table.status_before_occupied = table.status
                                table.active_since = start_ts
                                table.status = "OCCUPIED"
                            table.current_occupants.add(ts.track_id)
            else:
                # Allow short detection/edge flicker (<1.0s) without wiping 5s dwell progress
                if (
                    ts.candidate_table_id is not None
                    and ts.candidate_last_in_zone is not None
                    and (now - ts.candidate_last_in_zone) < CANDIDATE_FLICKER_GRACE_SECONDS
                ):
                    return
                ts.candidate_table_id = None
                ts.candidate_enter_time = None
                ts.candidate_last_in_zone = None

        elif ts.customer_state == "AT_TABLE":
            if is_visible and current_table_id == ts.active_table_id:
                ts.leave_start_time = None
            else:
                if ts.leave_start_time is None:
                    ts.leave_start_time = now
                if (now - ts.leave_start_time) >= LEAVE_GRACE_SECONDS:
                    if ts.active_table_id is not None:
                        self._close_occupancy(
                            table_id=ts.active_table_id,
                            track_id=ts.track_id,
                            end_time=now,
                            cancelled_as_waiter=False,
                        )
                    ts.customer_state = "WALKING"
                    ts.active_table_id = None
                    ts.leave_start_time = None
                    if is_visible and current_table_id is not None:
                        ts.candidate_table_id = current_table_id
                        ts.candidate_enter_time = now
                        ts.candidate_last_in_zone = now
                    else:
                        ts.candidate_table_id = None
                        ts.candidate_enter_time = None
                        ts.candidate_last_in_zone = None

    def _update_waiter_state(
        self,
        ts: TrackState,
        current_table_id: str | None,
        is_visible: bool,
        now: float,
    ) -> None:
        """Advance waiter IDLE -> APPROACHING -> SERVING -> IDLE state machine."""
        if ts.waiter_state == "IDLE":
            if is_visible and current_table_id is not None:
                ts.waiter_state = "APPROACHING"
                ts.waiter_table_id = current_table_id
                ts.waiter_enter_time = now
                ts.waiter_leave_start_time = None

        elif ts.waiter_state == "APPROACHING":
            if is_visible and current_table_id == ts.waiter_table_id:
                ts.waiter_leave_start_time = None
                if (
                    ts.waiter_enter_time is not None
                    and (now - ts.waiter_enter_time) >= WAITER_SERVE_SECONDS
                ):
                    ts.waiter_state = "SERVING"
                    table = self.tables.get(ts.waiter_table_id)
                    if table is not None:
                        table.waiter_visits += 1
                        dur = now - ts.waiter_enter_time
                        ts.waiter_visit_db_id = self.db.log_waiter_visit(
                            table_id=table.table_id,
                            track_id=ts.track_id,
                            visit_time=now,
                            duration_seconds=dur,
                        )
            elif is_visible and current_table_id is not None:
                ts.waiter_table_id = current_table_id
                ts.waiter_enter_time = now
                ts.waiter_leave_start_time = None
            elif is_visible and current_table_id is None:
                ts.waiter_state = "IDLE"
                ts.waiter_table_id = None
                ts.waiter_enter_time = None
            else:
                if ts.waiter_leave_start_time is None:
                    ts.waiter_leave_start_time = now
                if (now - ts.waiter_leave_start_time) >= LEAVE_GRACE_SECONDS:
                    ts.waiter_state = "IDLE"
                    ts.waiter_table_id = None
                    ts.waiter_enter_time = None

        elif ts.waiter_state == "SERVING":
            if is_visible and current_table_id == ts.waiter_table_id:
                ts.waiter_leave_start_time = None
            elif is_visible and current_table_id is not None:
                self._close_waiter_visit(ts, now)
                ts.waiter_state = "APPROACHING"
                ts.waiter_table_id = current_table_id
                ts.waiter_enter_time = now
            elif is_visible and current_table_id is None:
                self._close_waiter_visit(ts, now)
            else:
                if ts.waiter_leave_start_time is None:
                    ts.waiter_leave_start_time = now
                if (now - ts.waiter_leave_start_time) >= LEAVE_GRACE_SECONDS:
                    self._close_waiter_visit(ts, now)

    def update(
        self,
        tracked_persons: list[TrackedPerson],
        frame_width: int,
        frame_height: int,
        now_ts: float | None = None,
    ) -> dict[str, Any]:
        """Update geofencing and all state machines (MUST be called even on 0 detections)."""
        now = time.time() if now_ts is None else float(now_ts)
        with self._lock:
            self._last_update_ts = now
            scaled_polygons = self._get_scaled_polygons(frame_width, frame_height)
            visible_map: dict[int, TrackedPerson] = {
                p.track_id: p for p in tracked_persons
            }

            for tid, person in visible_map.items():
                ts = self.tracks.get(tid)
                if ts is None:
                    ts = TrackState(track_id=tid, last_seen=now)
                    self.tracks[tid] = ts

                ts.last_seen = now
                ts.xyxy = person.xyxy
                ts.centroid_px = person.centroid_px

                current_table_id = self._find_containing_table(
                    person.centroid_px, scaled_polygons, frame_width, frame_height
                )
                self._update_waiter_classification(ts, current_table_id, now)

                if ts.is_waiter:
                    self._update_waiter_state(ts, current_table_id, True, now)
                else:
                    self._update_customer_state(ts, current_table_id, True, now)

            stale_ids: list[int] = []
            for tid, ts in list(self.tracks.items()):
                if tid in visible_map:
                    continue

                if ts.is_waiter:
                    self._update_waiter_state(ts, None, False, now)
                else:
                    self._update_customer_state(ts, None, False, now)

                if (
                    ts.customer_state == "WALKING"
                    and ts.waiter_state == "IDLE"
                    and (now - ts.last_seen) > max(LEAVE_GRACE_SECONDS * 3, 10.0)
                ):
                    if not ts.is_waiter or (now - ts.last_seen) > WAITER_OBSERVATION_WINDOW:
                        stale_ids.append(tid)

            for tid in stale_ids:
                self.tracks.pop(tid, None)

            return self.get_state(now_ts=now)

    def confirm_cleaned(self, table_id: str, now_ts: float | None = None) -> dict[str, Any]:
        """Mark a NEEDS_CLEANING table as AVAILABLE and record cleaning log."""
        now = (
            self._last_update_ts
            if (now_ts is None and self._last_update_ts is not None)
            else (time.time() if now_ts is None else float(now_ts))
        )
        with self._lock:
            table = self.tables.get(table_id)
            if table is None:
                raise KeyError(f"Unknown table_id: {table_id}")
            if table.status == "OCCUPIED":
                raise ValueError(
                    f"Table '{table_id}' is currently OCCUPIED and cannot be marked cleaned."
                )

            previous_status = table.status
            dirty_at = table.marked_dirty_at or now
            cleaning_duration = max(0.0, now - dirty_at)

            if previous_status == "NEEDS_CLEANING":
                self.db.log_cleaning(
                    table_id=table_id,
                    marked_dirty_at=dirty_at,
                    cleaned_at=now,
                    cleaning_duration_seconds=cleaning_duration,
                )

            table.status = "AVAILABLE"
            table.marked_dirty_at = None
            table.last_cleaned_at = now

            return {
                "ok": True,
                "table_id": table_id,
                "previous_status": previous_status,
                "new_status": table.status,
                "cleaning_duration_seconds": round(cleaning_duration, 2),
                "cleaned_at": now,
            }

    def finalize(self, now_ts: float | None = None) -> None:
        """Close all open sessions cleanly when stopping or switching video sources."""
        now = (
            self._last_update_ts
            if (now_ts is None and self._last_update_ts is not None)
            else (time.time() if now_ts is None else float(now_ts))
        )
        with self._lock:
            for (table_id, track_id) in list(self.active_sessions.keys()):
                self._close_occupancy(
                    table_id=table_id,
                    track_id=track_id,
                    end_time=now,
                    cancelled_as_waiter=False,
                )
            for ts in self.tracks.values():
                if ts.is_waiter and ts.waiter_state == "SERVING":
                    self._close_waiter_visit(ts, now)
            self.tracks.clear()
            self._last_update_ts = None

    def get_zones(self) -> list[dict[str, Any]]:
        """Return all configured table zones with normalized coordinates."""
        with self._lock:
            return [
                {
                    "id": t.table_id,
                    "name": t.table_name,
                    "capacity": t.capacity,
                    "points": [list(p) for p in t.norm_points],
                }
                for t in self.tables.values()
            ]

    def get_table_names_map(self) -> dict[str, str]:
        """Return mapping of table_id -> table_name."""
        with self._lock:
            return {tid: t.table_name for tid, t in self.tables.items()}

    def get_state(self, now_ts: float | None = None) -> dict[str, Any]:
        """Return full real-time state including live_occupied_seconds per table."""
        with self._lock:
            now = (
                self._last_update_ts
                if (now_ts is None and self._last_update_ts is not None)
                else (time.time() if now_ts is None else float(now_ts))
            )
            tables_state: list[dict[str, Any]] = []
            for t in self.tables.values():
                current_elapsed = (
                    max(0.0, now - t.active_since)
                    if t.active_since is not None
                    else 0.0
                )
                live_occupied = t.total_completed_seconds + current_elapsed
                tables_state.append(
                    {
                        "table_id": t.table_id,
                        "table_name": t.table_name,
                        "capacity": t.capacity,
                        "status": t.status,
                        "occupant_count": len(t.current_occupants),
                        "occupant_track_ids": sorted(t.current_occupants),
                        "current_session_seconds": round(current_elapsed, 1),
                        "total_completed_seconds": round(t.total_completed_seconds, 1),
                        "live_occupied_seconds": round(live_occupied, 1),
                        "waiter_visits": t.waiter_visits,
                        "marked_dirty_at": t.marked_dirty_at,
                        "last_cleaned_at": t.last_cleaned_at,
                    }
                )

            visible_recent = [
                ts for ts in self.tracks.values() if (now - ts.last_seen) <= LEAVE_GRACE_SECONDS
            ]
            active_customers = sum(1 for ts in visible_recent if not ts.is_waiter)
            active_waiters = sum(1 for ts in visible_recent if ts.is_waiter)

            return {
                "timestamp": now,
                "active_customers": active_customers,
                "active_waiters": active_waiters,
                "total_tracks": len(visible_recent),
                "tables": tables_state,
            }

    def get_render_snapshot(self, now_ts: float | None = None) -> dict[str, Any]:
        """Return lightweight data needed by annotator.py to draw zones and tracks."""
        with self._lock:
            now = (
                self._last_update_ts
                if (now_ts is None and self._last_update_ts is not None)
                else (time.time() if now_ts is None else float(now_ts))
            )
            tables_render = []
            for t in self.tables.values():
                current_elapsed = (
                    max(0.0, now - t.active_since)
                    if t.active_since is not None
                    else 0.0
                )
                tables_render.append(
                    {
                        "table_id": t.table_id,
                        "table_name": t.table_name,
                        "status": t.status,
                        "norm_points": [list(p) for p in t.norm_points],
                        "occupant_count": len(t.current_occupants),
                        "live_occupied_seconds": t.total_completed_seconds + current_elapsed,
                        "waiter_visits": t.waiter_visits,
                    }
                )

            tracks_render = []
            for ts in self.tracks.values():
                if (now - ts.last_seen) > 0.75:
                    continue
                tracks_render.append(
                    {
                        "track_id": ts.track_id,
                        "xyxy": ts.xyxy,
                        "centroid_px": ts.centroid_px,
                        "is_waiter": ts.is_waiter,
                        "state_label": (
                            f"WAITER [{ts.waiter_state}]"
                            if ts.is_waiter
                            else f"CUST [{ts.customer_state}]"
                        ),
                    }
                )

            return {"tables": tables_render, "tracks": tracks_render}
