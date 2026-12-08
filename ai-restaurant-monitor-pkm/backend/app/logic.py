"""Shapely geofencing, 2D homography floor projection, and multi-view DFSM fusion."""

from __future__ import annotations

import json
import math
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import numpy as np
from shapely.geometry import Point, Polygon, box as shapely_box

from .config import (
    CANDIDATE_FLICKER_GRACE_SECONDS,
    CUSTOMER_DWELL_SECONDS,
    CUSTOMER_LONG_DWELL_LOCK_SECONDS,
    DEFAULT_CAMERAS,
    FLOOR_CONFIG_PATH,
    LEAVE_GRACE_SECONDS,
    WAITER_MIN_UNIQUE_TABLES,
    WAITER_MIN_ZONE_DWELL_SECONDS,
    WAITER_OBSERVATION_WINDOW,
    WAITER_SERVE_SECONDS,
    WAITER_VISIT_DEDUP_SECONDS,
    ZONES_PATH,
)
from .db import DatabaseManager
from .geometry import tidy_polygon
from .homography import (
    compute_homography,
    polygon_center,
    polygon_iou,
    project_polygon,
)
from .tracker import TrackedPerson


def _tidy_norm_points(raw_pts: list[list[float]]) -> list[list[float]]:
    if len(raw_pts) < 3:
        return raw_pts
    tupled = [(float(p[0]), float(p[1])) for p in raw_pts]
    fixed = tidy_polygon(tupled)
    return [[round(p[0], 6), round(p[1], 6)] for p in fixed]


@dataclass
class TableRuntime:
    """Mutable runtime state for a single canonical global table or service zone."""

    table_id: str
    table_name: str
    capacity: int
    norm_points: list[list[float]]
    kind: str = "table"  # table | service
    floor_points: list[list[float]] = field(default_factory=list)
    status: str = "AVAILABLE"  # AVAILABLE | OCCUPIED | NEEDS_CLEANING
    status_before_occupied: str = "AVAILABLE"
    occupants_by_cam: dict[str, set[int]] = field(default_factory=dict)
    primary_track_id: int | None = None
    active_since: float | None = None
    total_completed_seconds: float = 0.0
    waiter_visits: int = 0
    last_waiter_visit_ts: float | None = None
    marked_dirty_at: float | None = None
    last_cleaned_at: float | None = None

    @property
    def current_occupants(self) -> set[int]:
        merged: set[int] = set()
        for s in self.occupants_by_cam.values():
            merged.update(s)
        return merged

    @property
    def fused_occupant_count(self) -> int:
        if not self.occupants_by_cam:
            return 0
        return max((len(s) for s in self.occupants_by_cam.values()), default=0)


@dataclass
class PerspectiveRuntime:
    """Per-camera zone bindings and optional 2D floor homography calibration."""

    camera_id: str
    label: str
    camera_points: list[list[float]] = field(default_factory=list)
    floor_points: list[list[float]] = field(default_factory=list)
    homography: np.ndarray | None = None
    zone_bindings: dict[str, list[list[float]]] = field(default_factory=dict)
    poly_cache_dims: tuple[int, int] | None = None
    scaled_polygons: dict[str, Polygon] = field(default_factory=dict)


@dataclass
class TrackState:
    """Per-(camera_id, track_id) customer and waiter state machine data."""

    camera_id: str
    track_id: int
    first_seen: float
    last_seen: float
    xyxy: tuple[float, float, float, float] = (0.0, 0.0, 0.0, 0.0)
    centroid_px: tuple[float, float] = (0.0, 0.0)

    # Customer state machine
    customer_state: str = "WALKING"  # WALKING | AT_TABLE
    candidate_table_id: str | None = None
    candidate_enter_time: float | None = None
    candidate_last_in_zone: float | None = None
    active_table_id: str | None = None
    active_session_start: float | None = None
    leave_start_time: float | None = None
    customer_locked: bool = False  # True once seated >= 15s or manually marked customer

    # Waiter classification tracking
    is_waiter: bool = False
    manual_role: str | None = None  # None | "customer" | "waiter"
    visited_service_zone: bool = False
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
    """Multi-perspective geofencing, homography alignment, and DFSM fusion engine."""

    def __init__(
        self,
        db: DatabaseManager,
        zones_path: Path = ZONES_PATH,
        floor_config_path: Path | None = None,
    ) -> None:
        self.db = db
        self.zones_path = Path(zones_path)
        self.floor_config_path = (
            Path(floor_config_path)
            if floor_config_path is not None
            else (
                self.zones_path.parent / "floor_config.json"
                if self.zones_path != ZONES_PATH
                else FLOOR_CONFIG_PATH
            )
        )
        self._lock = threading.RLock()

        self.tables: dict[str, TableRuntime] = {}
        self.perspectives: dict[str, PerspectiveRuntime] = {}
        self._tracks: dict[tuple[str, int], TrackState] = {}
        self._last_update_ts: float | None = None

        self._ensure_default_perspectives()
        self.load_floor_config_from_disk()

    def _ensure_default_perspectives(self) -> None:
        for cam in DEFAULT_CAMERAS:
            cid = cam["camera_id"]
            if cid not in self.perspectives:
                self.perspectives[cid] = PerspectiveRuntime(
                    camera_id=cid,
                    label=cam["label"],
                )

    @property
    def tracks(self) -> dict[int, TrackState]:
        """Backward-compatible track view for primary camera cam1."""
        with self._lock:
            return {
                tid: ts
                for (cam_id, tid), ts in self._tracks.items()
                if cam_id == "cam1"
            }

    def load_floor_config_from_disk(self) -> dict[str, Any]:
        if self.floor_config_path.exists():
            raw = json.loads(self.floor_config_path.read_text(encoding="utf-8"))
            self.apply_floor_config(raw)
            return self.get_floor_config()

        self.load_zones_from_disk()
        return self.get_floor_config()

    def load_zones_from_disk(self) -> list[dict[str, Any]]:
        if not self.zones_path.exists():
            self.zones_path.parent.mkdir(parents=True, exist_ok=True)
            self.zones_path.write_text("[]", encoding="utf-8")
            self.reload_zones([])
            return []

        raw = json.loads(self.zones_path.read_text(encoding="utf-8"))
        zones = raw if isinstance(raw, list) else raw.get("zones", [])
        self.reload_zones(zones)
        return self.get_zones()

    def save_zones_to_disk(
        self,
        zones: list[dict[str, Any]],
        camera_id: str = "cam1",
    ) -> list[dict[str, Any]]:
        """Persist zones for a camera perspective and sync canonical floor config."""
        with self._lock:
            self._ensure_default_perspectives()
            normalized = []
            for z in zones:
                normalized.append(
                    {
                        "id": str(z["id"]),
                        "name": str(z["name"]),
                        "kind": str(z.get("kind", "table")),
                        "capacity": int(z.get("capacity", 4)),
                        "points": _tidy_norm_points(
                            [
                                [round(float(p[0]), 6), round(float(p[1]), 6)]
                                for p in z["points"]
                            ]
                        ),
                    }
                )

            if camera_id == "cam1":
                self.zones_path.parent.mkdir(parents=True, exist_ok=True)
                self.zones_path.write_text(
                    json.dumps(normalized, indent=2), encoding="utf-8"
                )

            persp = self.perspectives.get(camera_id)
            if persp is None:
                persp = PerspectiveRuntime(camera_id=camera_id, label=camera_id)
                self.perspectives[camera_id] = persp

            master_map: dict[str, dict[str, Any]] = {
                tid: {
                    "id": t.table_id,
                    "name": t.table_name,
                    "kind": t.kind,
                    "capacity": t.capacity,
                    "floor_points": t.floor_points,
                }
                for tid, t in self.tables.items()
            }

            new_bindings: list[dict[str, Any]] = []
            for z in normalized:
                tid = z["id"]
                pts = z["points"]
                floor_pts = (
                    project_polygon(persp.homography, pts)
                    if persp.homography is not None
                    else (master_map.get(tid, {}).get("floor_points") or pts)
                )
                master_map[tid] = {
                    "id": tid,
                    "name": z["name"],
                    "kind": z["kind"],
                    "capacity": z["capacity"],
                    "floor_points": floor_pts,
                }
                new_bindings.append({"table_id": tid, "points": pts})

            referenced_ids = {z["id"] for z in normalized}
            for cid, p in self.perspectives.items():
                if cid == camera_id:
                    continue
                referenced_ids.update(p.zone_bindings.keys())

            master_list = [
                m for tid, m in master_map.items() if tid in referenced_ids
            ]

            perspectives_payload = []
            for cid, p in self.perspectives.items():
                z_list = (
                    new_bindings
                    if cid == camera_id
                    else [
                        {"table_id": tid, "points": pts}
                        for tid, pts in p.zone_bindings.items()
                    ]
                )
                perspectives_payload.append(
                    {
                        "camera_id": p.camera_id,
                        "label": p.label,
                        "calibration": {
                            "camera_points": p.camera_points,
                            "floor_points": p.floor_points,
                        },
                        "zones": z_list,
                    }
                )

            self.save_floor_config_to_disk(
                {
                    "master_tables": master_list,
                    "perspectives": perspectives_payload,
                }
            )
            return self.get_zones(camera_id=camera_id)

    def save_floor_config_to_disk(self, config_data: dict[str, Any]) -> dict[str, Any]:
        """Persist full multi-perspective floor_config.json and reload state."""
        # Tidy polygon vertex ordering before saving
        for p in config_data.get("perspectives", []):
            for z in p.get("zones", []):
                z["points"] = _tidy_norm_points(z["points"])
        for m in config_data.get("master_tables", []):
            if m.get("floor_points"):
                m["floor_points"] = _tidy_norm_points(m["floor_points"])

        self.floor_config_path.parent.mkdir(parents=True, exist_ok=True)
        self.floor_config_path.write_text(
            json.dumps(config_data, indent=2), encoding="utf-8"
        )
        self.apply_floor_config(config_data)

        cam1_zones = self.get_zones(camera_id="cam1")
        self.zones_path.parent.mkdir(parents=True, exist_ok=True)
        self.zones_path.write_text(json.dumps(cam1_zones, indent=2), encoding="utf-8")
        return self.get_floor_config()

    def apply_floor_config(self, config_data: dict[str, Any]) -> None:
        """Reload canonical master tables, camera perspectives, and homographies."""
        with self._lock:
            self.finalize()
            old_tables = self.tables
            new_tables: dict[str, TableRuntime] = {}

            master_list = config_data.get("master_tables", [])
            persp_list = config_data.get("perspectives", [])

            new_perspectives: dict[str, PerspectiveRuntime] = {}
            for p_raw in persp_list:
                cid = str(p_raw["camera_id"])
                cal = p_raw.get("calibration", {}) or {}
                cam_pts = [[float(x[0]), float(x[1])] for x in cal.get("camera_points", [])]
                flr_pts = [[float(x[0]), float(x[1])] for x in cal.get("floor_points", [])]
                H = compute_homography(cam_pts, flr_pts) if len(cam_pts) >= 4 else None

                bindings: dict[str, list[list[float]]] = {}
                for z in p_raw.get("zones", []):
                    tid = str(z["table_id"])
                    bindings[tid] = _tidy_norm_points(
                        [[float(pt[0]), float(pt[1])] for pt in z["points"]]
                    )

                new_perspectives[cid] = PerspectiveRuntime(
                    camera_id=cid,
                    label=str(p_raw.get("label", cid)),
                    camera_points=cam_pts,
                    floor_points=flr_pts,
                    homography=H,
                    zone_bindings=bindings,
                )

            for cam in DEFAULT_CAMERAS:
                cid = cam["camera_id"]
                if cid not in new_perspectives:
                    new_perspectives[cid] = PerspectiveRuntime(
                        camera_id=cid,
                        label=cam["label"],
                    )

            cam1 = new_perspectives.get("cam1")
            for m in master_list:
                tid = str(m["id"])
                prev = old_tables.get(tid)
                floor_pts = [[float(p[0]), float(p[1])] for p in m.get("floor_points", [])]
                cam1_pts = cam1.zone_bindings.get(tid, []) if cam1 else []
                if not floor_pts and cam1_pts:
                    floor_pts = (
                        project_polygon(cam1.homography, cam1_pts)
                        if cam1 and cam1.homography is not None
                        else cam1_pts
                    )
                new_tables[tid] = TableRuntime(
                    table_id=tid,
                    table_name=str(m["name"]),
                    kind=str(m.get("kind", "table")),
                    capacity=int(m.get("capacity", 4)),
                    norm_points=cam1_pts or floor_pts,
                    floor_points=floor_pts,
                    status=prev.status if prev and prev.status != "OCCUPIED" else "AVAILABLE",
                    status_before_occupied="AVAILABLE",
                    total_completed_seconds=prev.total_completed_seconds if prev else 0.0,
                    waiter_visits=prev.waiter_visits if prev else 0,
                    last_waiter_visit_ts=prev.last_waiter_visit_ts if prev else None,
                    marked_dirty_at=prev.marked_dirty_at if prev else None,
                    last_cleaned_at=prev.last_cleaned_at if prev else None,
                )

            self.tables = new_tables
            self.perspectives = new_perspectives

    def reload_zones(self, zones: list[dict[str, Any]], camera_id: str = "cam1") -> None:
        with self._lock:
            self._ensure_default_perspectives()
            master_tables = []
            bindings = []
            persp = self.perspectives.get(camera_id)
            H = persp.homography if persp else None
            for z in zones:
                tid = str(z["id"])
                pts = _tidy_norm_points(
                    [[float(p[0]), float(p[1])] for p in z["points"]]
                )
                floor_pts = project_polygon(H, pts) if H is not None else pts
                master_tables.append(
                    {
                        "id": tid,
                        "name": str(z["name"]),
                        "kind": str(z.get("kind", "table")),
                        "capacity": int(z.get("capacity", 4)),
                        "floor_points": floor_pts,
                    }
                )
                bindings.append({"table_id": tid, "points": pts})

            perspectives_payload = [
                {
                    "camera_id": cid,
                    "label": p.label,
                    "calibration": {
                        "camera_points": p.camera_points,
                        "floor_points": p.floor_points,
                    },
                    "zones": bindings
                    if cid == camera_id
                    else [
                        {"table_id": tid, "points": pts}
                        for tid, pts in p.zone_bindings.items()
                    ],
                }
                for cid, p in self.perspectives.items()
            ]
            self.apply_floor_config(
                {"master_tables": master_tables, "perspectives": perspectives_payload}
            )

    def match_zone_to_master_table(
        self,
        camera_id: str,
        camera_points: list[list[float]],
    ) -> dict[str, Any]:
        with self._lock:
            persp = self.perspectives.get(camera_id)
            if persp is None or persp.homography is None:
                return {
                    "matched": False,
                    "table_id": None,
                    "table_name": None,
                    "score": 0.0,
                    "floor_points": camera_points,
                    "message": f"Camera '{camera_id}' has no 4-point homography calibration yet.",
                }

            proj_pts = project_polygon(persp.homography, camera_points)
            proj_cx, proj_cy = polygon_center(proj_pts)

            best_tid: str | None = None
            best_score = 0.0
            for tid, tbl in self.tables.items():
                if tbl.kind != "table":
                    continue
                target = tbl.floor_points or tbl.norm_points
                if len(target) < 3:
                    continue
                iou = polygon_iou(proj_pts, target)
                tcx, tcy = polygon_center(target)
                dist = math.hypot(proj_cx - tcx, proj_cy - tcy)
                dist_score = max(0.0, 1.0 - (dist / 0.14))
                score = max(iou, dist_score * 0.75)
                if (iou >= 0.18 or dist <= 0.09) and score > best_score:
                    best_score = score
                    best_tid = tid

            if best_tid is not None:
                return {
                    "matched": True,
                    "table_id": best_tid,
                    "table_name": self.tables[best_tid].table_name,
                    "score": round(best_score, 3),
                    "floor_points": proj_pts,
                    "message": f"Matched to global table {best_tid} ({self.tables[best_tid].table_name}).",
                }

            return {
                "matched": False,
                "table_id": None,
                "table_name": None,
                "score": 0.0,
                "floor_points": proj_pts,
                "message": "No overlapping global table found on 2D floor; safe to register as a new table.",
            }

    def merge_multi_camera_detections(
        self,
        detections_by_camera: dict[str, list[dict[str, Any]]],
    ) -> dict[str, Any]:
        """Deduplicate auto-detected tables across multiple cameras using 2D homography."""
        with self._lock:
            self._ensure_default_perspectives()
            master_tables: list[dict[str, Any]] = []
            bindings_by_cam: dict[str, list[dict[str, Any]]] = {
                cid: [] for cid in self.perspectives
            }

            next_idx = 1
            for cid, det_zones in detections_by_camera.items():
                persp = self.perspectives.get(cid)
                H = persp.homography if persp else None
                for z in det_zones:
                    pts = z["points"]
                    proj_pts = project_polygon(H, pts) if H is not None else pts
                    proj_cx, proj_cy = polygon_center(proj_pts)

                    matched_tid: str | None = None
                    if H is not None:
                        best_score = 0.0
                        for m in master_tables:
                            m_pts = m["floor_points"]
                            iou = polygon_iou(proj_pts, m_pts)
                            mcx, mcy = polygon_center(m_pts)
                            dist = math.hypot(proj_cx - mcx, proj_cy - mcy)
                            if (iou >= 0.18 or dist <= 0.09) and max(iou, 1.0 - dist) > best_score:
                                best_score = max(iou, 1.0 - dist)
                                matched_tid = m["id"]

                    if matched_tid is None:
                        matched_tid = f"T{next_idx}"
                        master_tables.append(
                            {
                                "id": matched_tid,
                                "name": f"Table {next_idx}",
                                "kind": str(z.get("kind", "table")),
                                "capacity": int(z.get("capacity", 4)),
                                "floor_points": proj_pts,
                            }
                        )
                        next_idx += 1

                    bindings_by_cam.setdefault(cid, []).append(
                        {"table_id": matched_tid, "points": pts}
                    )

            perspectives_payload = [
                {
                    "camera_id": p.camera_id,
                    "label": p.label,
                    "calibration": {
                        "camera_points": p.camera_points,
                        "floor_points": p.floor_points,
                    },
                    "zones": bindings_by_cam.get(p.camera_id, []),
                }
                for p in self.perspectives.values()
            ]
            return self.save_floor_config_to_disk(
                {
                    "master_tables": master_tables,
                    "perspectives": perspectives_payload,
                }
            )

    def _get_scaled_polygons(
        self,
        camera_id: str,
        width: int,
        height: int,
    ) -> dict[str, Polygon]:
        persp = self.perspectives.get(camera_id)
        if persp is None:
            return {}

        dims = (max(1, int(width)), max(1, int(height)))
        if persp.poly_cache_dims == dims and persp.scaled_polygons:
            return persp.scaled_polygons

        scaled: dict[str, Polygon] = {}
        w, h = dims
        for tid, norm_pts in persp.zone_bindings.items():
            if tid not in self.tables or len(norm_pts) < 3:
                continue
            pts_px = [(pt[0] * w, pt[1] * h) for pt in norm_pts]
            poly = Polygon(pts_px)
            if not poly.is_valid:
                poly = poly.buffer(0)
            if not poly.is_empty:
                scaled[tid] = poly

        persp.poly_cache_dims = dims
        persp.scaled_polygons = scaled
        return scaled

    def _find_containing_zone(
        self,
        person: TrackedPerson,
        scaled_polygons: dict[str, Polygon],
        frame_width: int,
        frame_height: int,
    ) -> str | None:
        """Match centroid, upper-torso anchor, edge cushion, or >=28% torso bbox overlap."""
        if not scaled_polygons:
            return None

        centroid_pt = Point(person.centroid_px[0], person.centroid_px[1])
        for tid, poly in scaled_polygons.items():
            if poly.covers(centroid_pt):
                return tid

        # Upper-torso anchor helps when legs/chair are outside or occluded
        x1, y1, x2, y2 = person.xyxy
        torso_pt = Point((x1 + x2) / 2.0, y1 + 0.38 * max(1.0, y2 - y1))
        for tid, poly in scaled_polygons.items():
            if poly.covers(torso_pt):
                return tid

        # Edge cushion (~1.5% of frame min dimension)
        margin = max(6.0, 0.015 * min(frame_width, frame_height))
        best_tid: str | None = None
        best_dist = margin
        for tid, poly in scaled_polygons.items():
            dist = poly.distance(centroid_pt)
            if dist <= best_dist:
                best_dist = dist
                best_tid = tid
        if best_tid is not None:
            return best_tid

        # Fallback: >= 28% bounding box overlap for seated edge diners
        if x2 > x1 and y2 > y1:
            pbox = shapely_box(x1, y1, x2, y2)
            box_area = max(1e-6, pbox.area)
            best_ratio = 0.28
            for tid, poly in scaled_polygons.items():
                if not pbox.intersects(poly):
                    continue
                ratio = pbox.intersection(poly).area / box_area
                if ratio >= best_ratio:
                    best_ratio = ratio
                    best_tid = tid
        return best_tid

    def _close_occupancy(
        self,
        table_id: str,
        camera_id: str,
        track_id: int,
        end_time: float,
        cancelled_as_waiter: bool = False,
    ) -> None:
        table = self.tables.get(table_id)
        if table is None or table.kind != "table":
            return

        cam_set = table.occupants_by_cam.get(camera_id)
        if cam_set is not None:
            cam_set.discard(track_id)
            if not cam_set:
                table.occupants_by_cam.pop(camera_id, None)

        remaining_total = sum(len(s) for s in table.occupants_by_cam.values())
        if remaining_total == 0:
            if cancelled_as_waiter:
                table.active_since = None
                table.primary_track_id = None
                table.status = table.status_before_occupied
            else:
                if table.active_since is not None:
                    duration = max(0.0, end_time - table.active_since)
                    self.db.log_occupancy_session(
                        table_id=table_id,
                        track_id=table.primary_track_id or track_id,
                        start_time=table.active_since,
                        end_time=end_time,
                        duration_seconds=duration,
                    )
                    table.total_completed_seconds += duration
                    table.active_since = None
                table.primary_track_id = None
                table.status = "NEEDS_CLEANING"
                table.marked_dirty_at = end_time

    def _close_waiter_visit(self, ts: TrackState, end_time: float) -> None:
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

    def _promote_to_waiter(
        self,
        ts: TrackState,
        current_table_id: str | None,
        now: float,
    ) -> None:
        ts.is_waiter = True
        if ts.customer_state == "AT_TABLE" and ts.active_table_id is not None:
            self._close_occupancy(
                table_id=ts.active_table_id,
                camera_id=ts.camera_id,
                track_id=ts.track_id,
                end_time=now,
                cancelled_as_waiter=True,
            )
        ts.customer_state = "WALKING"
        ts.active_table_id = None
        ts.active_session_start = None
        ts.candidate_table_id = None
        ts.candidate_enter_time = None
        ts.candidate_last_in_zone = None
        ts.leave_start_time = None

        if current_table_id is not None and self.tables.get(current_table_id) is not None:
            if self.tables[current_table_id].kind == "table":
                ts.waiter_state = "APPROACHING"
                ts.waiter_table_id = current_table_id
                ts.waiter_enter_time = ts.zone_visit_enter_time or now
                ts.waiter_leave_start_time = None

    def _update_waiter_classification(
        self,
        ts: TrackState,
        current_zone_id: str | None,
        now: float,
    ) -> None:
        if ts.manual_role is not None:
            return

        cutoff = now - WAITER_OBSERVATION_WINDOW
        ts.qualified_zone_visits = [
            (tid, seen_ts)
            for (tid, seen_ts) in ts.qualified_zone_visits
            if seen_ts >= cutoff
        ]

        zone_obj = self.tables.get(current_zone_id) if current_zone_id else None
        is_service_zone = zone_obj is not None and zone_obj.kind == "service"
        dining_table_id = (
            current_zone_id
            if (zone_obj is not None and zone_obj.kind == "table")
            else None
        )

        if current_zone_id is not None:
            if ts.zone_visit_table_id != current_zone_id:
                ts.zone_visit_table_id = current_zone_id
                ts.zone_visit_enter_time = now
                ts.zone_visit_qualified_current = False
            elif (
                not ts.zone_visit_qualified_current
                and ts.zone_visit_enter_time is not None
                and (now - ts.zone_visit_enter_time) >= WAITER_MIN_ZONE_DWELL_SECONDS
            ):
                ts.zone_visit_qualified_current = True
                if is_service_zone:
                    ts.visited_service_zone = True
                elif dining_table_id is not None:
                    ts.qualified_zone_visits.append((dining_table_id, now))
        else:
            ts.zone_visit_table_id = None
            ts.zone_visit_enter_time = None
            ts.zone_visit_qualified_current = False

        if not ts.is_waiter and not ts.customer_locked:
            unique_tables = {tid for tid, _ in ts.qualified_zone_visits}
            # Waiter if: visited >= 3 distinct dining tables OR visited service/bar zone + >= 1 dining table
            if len(unique_tables) >= WAITER_MIN_UNIQUE_TABLES or (
                ts.visited_service_zone and len(unique_tables) >= 1
            ):
                self._promote_to_waiter(ts, dining_table_id, now)

    def _update_customer_state(
        self,
        ts: TrackState,
        current_table_id: str | None,
        is_visible: bool,
        now: float,
    ) -> None:
        # Ignore service/bar zones for customer seating
        table_obj = self.tables.get(current_table_id) if current_table_id else None
        dining_table_id = (
            current_table_id
            if (table_obj is not None and table_obj.kind == "table")
            else None
        )

        if ts.customer_state == "WALKING":
            if is_visible and dining_table_id is not None:
                if ts.candidate_table_id != dining_table_id:
                    ts.candidate_table_id = dining_table_id
                    ts.candidate_enter_time = now
                    ts.candidate_last_in_zone = now
                else:
                    ts.candidate_last_in_zone = now
                    if (
                        ts.candidate_enter_time is not None
                        and (now - ts.candidate_enter_time) >= CUSTOMER_DWELL_SECONDS
                    ):
                        table = self.tables.get(dining_table_id)
                        if table is not None and table.kind == "table":
                            ts.customer_state = "AT_TABLE"
                            ts.active_table_id = dining_table_id
                            ts.active_session_start = ts.candidate_enter_time
                            ts.leave_start_time = None
                            if (now - ts.active_session_start) >= CUSTOMER_LONG_DWELL_LOCK_SECONDS:
                                ts.customer_locked = True

                            start_ts = ts.candidate_enter_time
                            was_empty = (
                                sum(len(s) for s in table.occupants_by_cam.values()) == 0
                            )
                            if was_empty:
                                table.status_before_occupied = table.status
                                table.active_since = start_ts
                                table.primary_track_id = ts.track_id
                                table.status = "OCCUPIED"
                            table.occupants_by_cam.setdefault(ts.camera_id, set()).add(
                                ts.track_id
                            )
            else:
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
            if (
                ts.active_session_start is not None
                and (now - ts.active_session_start) >= CUSTOMER_LONG_DWELL_LOCK_SECONDS
            ):
                ts.customer_locked = True

            if is_visible and dining_table_id == ts.active_table_id:
                ts.leave_start_time = None
            else:
                if ts.leave_start_time is None:
                    ts.leave_start_time = now
                if (now - ts.leave_start_time) >= LEAVE_GRACE_SECONDS:
                    if ts.active_table_id is not None:
                        self._close_occupancy(
                            table_id=ts.active_table_id,
                            camera_id=ts.camera_id,
                            track_id=ts.track_id,
                            end_time=now,
                            cancelled_as_waiter=False,
                        )
                    ts.customer_state = "WALKING"
                    ts.active_table_id = None
                    ts.active_session_start = None
                    ts.leave_start_time = None
                    if is_visible and dining_table_id is not None:
                        ts.candidate_table_id = dining_table_id
                        ts.candidate_enter_time = now
                        ts.candidate_last_in_zone = now
                    else:
                        ts.candidate_table_id = None
                        ts.candidate_enter_time = None
                        ts.candidate_last_in_zone = None

    def _update_waiter_state(
        self,
        ts: TrackState,
        current_zone_id: str | None,
        is_visible: bool,
        now: float,
    ) -> None:
        zone_obj = self.tables.get(current_zone_id) if current_zone_id else None
        dining_table_id = (
            current_zone_id
            if (zone_obj is not None and zone_obj.kind == "table")
            else None
        )

        if ts.waiter_state == "IDLE":
            if is_visible and dining_table_id is not None:
                ts.waiter_state = "APPROACHING"
                ts.waiter_table_id = dining_table_id
                ts.waiter_enter_time = now
                ts.waiter_leave_start_time = None

        elif ts.waiter_state == "APPROACHING":
            if is_visible and dining_table_id == ts.waiter_table_id:
                ts.waiter_leave_start_time = None
                if (
                    ts.waiter_enter_time is not None
                    and (now - ts.waiter_enter_time) >= WAITER_SERVE_SECONDS
                ):
                    ts.waiter_state = "SERVING"
                    table = (
                        self.tables.get(ts.waiter_table_id)
                        if ts.waiter_table_id is not None
                        else None
                    )
                    if table is not None and table.kind == "table":
                        is_dup = (
                            table.last_waiter_visit_ts is not None
                            and (now - table.last_waiter_visit_ts)
                            < WAITER_VISIT_DEDUP_SECONDS
                        )
                        if not is_dup:
                            table.waiter_visits += 1
                            table.last_waiter_visit_ts = now
                            dur = now - ts.waiter_enter_time
                            ts.waiter_visit_db_id = self.db.log_waiter_visit(
                                table_id=table.table_id,
                                track_id=ts.track_id,
                                visit_time=now,
                                duration_seconds=dur,
                            )
            elif is_visible and dining_table_id is not None:
                ts.waiter_table_id = dining_table_id
                ts.waiter_enter_time = now
                ts.waiter_leave_start_time = None
            elif is_visible and dining_table_id is None:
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
            if is_visible and dining_table_id == ts.waiter_table_id:
                ts.waiter_leave_start_time = None
            elif is_visible and dining_table_id is not None:
                self._close_waiter_visit(ts, now)
                ts.waiter_state = "APPROACHING"
                ts.waiter_table_id = dining_table_id
                ts.waiter_enter_time = now
            elif is_visible and dining_table_id is None:
                self._close_waiter_visit(ts, now)
            else:
                if ts.waiter_leave_start_time is None:
                    ts.waiter_leave_start_time = now
                if (now - ts.waiter_leave_start_time) >= LEAVE_GRACE_SECONDS:
                    self._close_waiter_visit(ts, now)

    def set_track_role(
        self,
        camera_id: str,
        track_id: int,
        role: str,
        now_ts: float | None = None,
    ) -> dict[str, Any]:
        """Manually override an active track's role between customer and waiter."""
        with self._lock:
            now = (
                self._last_update_ts
                if (now_ts is None and self._last_update_ts is not None)
                else (time.time() if now_ts is None else float(now_ts))
            )
            ts = self._tracks.get((camera_id, track_id))
            if ts is None:
                raise KeyError(
                    f"Track #{track_id} on '{camera_id}' is not currently active."
                )

            ts.manual_role = role
            if role == "waiter":
                ts.customer_locked = False
                if not ts.is_waiter:
                    self._promote_to_waiter(ts, ts.active_table_id or ts.candidate_table_id, now)
            else:
                if ts.is_waiter:
                    self._close_waiter_visit(ts, now)
                ts.is_waiter = False
                ts.customer_locked = True
                ts.customer_state = "WALKING"

            return {
                "ok": True,
                "camera_id": camera_id,
                "track_id": track_id,
                "role": role,
            }

    def update(
        self,
        tracked_persons: list[TrackedPerson],
        frame_width: int,
        frame_height: int,
        now_ts: float | None = None,
        camera_id: str = "cam1",
    ) -> dict[str, Any]:
        now = time.time() if now_ts is None else float(now_ts)
        with self._lock:
            self._last_update_ts = now
            scaled_polygons = self._get_scaled_polygons(
                camera_id, frame_width, frame_height
            )
            visible_map: dict[int, TrackedPerson] = {
                p.track_id: p for p in tracked_persons
            }

            for tid, person in visible_map.items():
                key = (camera_id, tid)
                ts = self._tracks.get(key)
                if ts is None:
                    ts = TrackState(
                        camera_id=camera_id,
                        track_id=tid,
                        first_seen=now,
                        last_seen=now,
                    )
                    self._tracks[key] = ts

                ts.last_seen = now
                ts.xyxy = person.xyxy
                ts.centroid_px = person.centroid_px

                current_zone_id = self._find_containing_zone(
                    person, scaled_polygons, frame_width, frame_height
                )
                self._update_waiter_classification(ts, current_zone_id, now)

                if ts.is_waiter:
                    self._update_waiter_state(ts, current_zone_id, True, now)
                else:
                    self._update_customer_state(ts, current_zone_id, True, now)

            stale_keys: list[tuple[str, int]] = []
            for key, ts in list(self._tracks.items()):
                if key[0] != camera_id or key[1] in visible_map:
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
                        stale_keys.append(key)

            for key in stale_keys:
                self._tracks.pop(key, None)

            return self.get_state(now_ts=now)

    def confirm_cleaned(self, table_id: str, now_ts: float | None = None) -> dict[str, Any]:
        with self._lock:
            now = (
                self._last_update_ts
                if (now_ts is None and self._last_update_ts is not None)
                else (time.time() if now_ts is None else float(now_ts))
            )
            table = self.tables.get(table_id)
            if table is None or table.kind != "table":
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

    def finalize(self, now_ts: float | None = None, camera_id: str | None = None) -> None:
        with self._lock:
            now = (
                self._last_update_ts
                if (now_ts is None and self._last_update_ts is not None)
                else (time.time() if now_ts is None else float(now_ts))
            )
            for (cam, tid), ts in list(self._tracks.items()):
                if camera_id is not None and cam != camera_id:
                    continue
                if ts.customer_state == "AT_TABLE" and ts.active_table_id is not None:
                    self._close_occupancy(
                        table_id=ts.active_table_id,
                        camera_id=cam,
                        track_id=tid,
                        end_time=now,
                        cancelled_as_waiter=False,
                    )
                if ts.is_waiter and ts.waiter_state == "SERVING":
                    self._close_waiter_visit(ts, now)
                self._tracks.pop((cam, tid), None)

            if camera_id is None:
                self._last_update_ts = None

    def get_zones(self, camera_id: str = "cam1") -> list[dict[str, Any]]:
        with self._lock:
            persp = self.perspectives.get(camera_id)
            if persp is None:
                return []
            zones = []
            for tid, pts in persp.zone_bindings.items():
                tbl = self.tables.get(tid)
                if tbl is None:
                    continue
                zones.append(
                    {
                        "id": tid,
                        "name": tbl.table_name,
                        "kind": tbl.kind,
                        "capacity": tbl.capacity,
                        "points": [list(p) for p in pts],
                    }
                )
            return zones

    def get_floor_config(self) -> dict[str, Any]:
        with self._lock:
            return {
                "master_tables": [
                    {
                        "id": t.table_id,
                        "name": t.table_name,
                        "kind": t.kind,
                        "capacity": t.capacity,
                        "floor_points": [list(p) for p in t.floor_points],
                    }
                    for t in self.tables.values()
                ],
                "perspectives": [
                    {
                        "camera_id": p.camera_id,
                        "label": p.label,
                        "calibration": {
                            "camera_points": [list(pt) for pt in p.camera_points],
                            "floor_points": [list(pt) for pt in p.floor_points],
                        },
                        "zones": [
                            {"table_id": tid, "points": [list(pt) for pt in pts]}
                            for tid, pts in p.zone_bindings.items()
                        ],
                    }
                    for p in self.perspectives.values()
                ],
            }

    def get_table_names_map(self) -> dict[str, str]:
        with self._lock:
            return {
                tid: t.table_name
                for tid, t in self.tables.items()
                if t.kind == "table"
            }

    def _track_role(self, ts: TrackState, now: float) -> str:
        if ts.is_waiter or ts.manual_role == "waiter":
            return "waiter"
        if (
            ts.manual_role == "customer"
            or ts.customer_state == "AT_TABLE"
            or ts.customer_locked
        ):
            return "customer"
        # Stay in "observing" until person proves customer seating (>= 5s/locked)
        # or waiter routing (service zone + table, or >= 3 unique tables).
        return "observing"

    def get_state(self, now_ts: float | None = None) -> dict[str, Any]:
        with self._lock:
            now = (
                self._last_update_ts
                if (now_ts is None and self._last_update_ts is not None)
                else (time.time() if now_ts is None else float(now_ts))
            )
            tables_state: list[dict[str, Any]] = []
            for t in self.tables.values():
                if t.kind != "table":
                    continue
                current_elapsed = (
                    max(0.0, now - t.active_since)
                    if t.active_since is not None
                    else 0.0
                )
                live_occupied = t.total_completed_seconds + current_elapsed
                observed_cams = [
                    cid
                    for cid, p in self.perspectives.items()
                    if t.table_id in p.zone_bindings
                ]
                tables_state.append(
                    {
                        "table_id": t.table_id,
                        "table_name": t.table_name,
                        "capacity": t.capacity,
                        "status": t.status,
                        "occupant_count": t.fused_occupant_count,
                        "occupant_track_ids": sorted(t.current_occupants),
                        "observed_by_cameras": observed_cams,
                        "floor_points": [list(p) for p in t.floor_points],
                        "current_session_seconds": round(current_elapsed, 1),
                        "total_completed_seconds": round(t.total_completed_seconds, 1),
                        "live_occupied_seconds": round(live_occupied, 1),
                        "waiter_visits": t.waiter_visits,
                        "marked_dirty_at": t.marked_dirty_at,
                        "last_cleaned_at": t.last_cleaned_at,
                    }
                )

            visible_recent = [
                ts
                for ts in self._tracks.values()
                if (now - ts.last_seen) <= LEAVE_GRACE_SECONDS
            ]
            active_customers = sum(
                1 for ts in visible_recent if self._track_role(ts, now) == "customer"
            )
            active_waiters = sum(1 for ts in visible_recent if ts.is_waiter)

            active_tracks = []
            for ts in sorted(
                visible_recent, key=lambda item: (item.camera_id, item.track_id)
            )[:24]:
                role = self._track_role(ts, now)
                active_tracks.append(
                    {
                        "camera_id": ts.camera_id,
                        "track_id": ts.track_id,
                        "role": role,
                        "state": ts.waiter_state if ts.is_waiter else ts.customer_state,
                        "table_id": (
                            ts.waiter_table_id
                            if ts.is_waiter
                            else (ts.active_table_id or ts.candidate_table_id)
                        ),
                        "manual_override": ts.manual_role is not None,
                    }
                )

            return {
                "timestamp": now,
                "active_customers": active_customers,
                "active_waiters": active_waiters,
                "total_tracks": len(visible_recent),
                "active_tracks": active_tracks,
                "tables": tables_state,
            }

    def get_render_snapshot(
        self,
        now_ts: float | None = None,
        camera_id: str = "cam1",
    ) -> dict[str, Any]:
        with self._lock:
            now = (
                self._last_update_ts
                if (now_ts is None and self._last_update_ts is not None)
                else (time.time() if now_ts is None else float(now_ts))
            )
            persp = self.perspectives.get(camera_id)
            bindings = persp.zone_bindings if persp else {}

            tables_render = []
            for tid, norm_pts in bindings.items():
                t = self.tables.get(tid)
                if t is None:
                    continue
                current_elapsed = (
                    max(0.0, now - t.active_since)
                    if t.active_since is not None
                    else 0.0
                )
                tables_render.append(
                    {
                        "table_id": t.table_id,
                        "table_name": t.table_name,
                        "kind": t.kind,
                        "status": t.status,
                        "norm_points": [list(p) for p in norm_pts],
                        "occupant_count": t.fused_occupant_count,
                        "live_occupied_seconds": t.total_completed_seconds + current_elapsed,
                        "waiter_visits": t.waiter_visits,
                    }
                )

            tracks_render = []
            for (cam, _tid), ts in self._tracks.items():
                if cam != camera_id or (now - ts.last_seen) > 0.75:
                    continue
                role = self._track_role(ts, now)
                if role == "waiter":
                    state_label = f"WAITER [{ts.waiter_state}]"
                elif role == "observing":
                    state_label = "OBSERVING"
                else:
                    state_label = f"CUST [{ts.customer_state}]"

                tracks_render.append(
                    {
                        "track_id": ts.track_id,
                        "xyxy": ts.xyxy,
                        "centroid_px": ts.centroid_px,
                        "role": role,
                        "is_waiter": ts.is_waiter,
                        "state_label": state_label,
                    }
                )

            return {"tables": tables_render, "tracks": tracks_render}
