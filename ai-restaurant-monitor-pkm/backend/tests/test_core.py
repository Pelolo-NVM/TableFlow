"""Verification tests for Backend CV Core, Multi-Perspective Homography, DB, and FastAPI."""

from __future__ import annotations

import json
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

import numpy as np
import supervision as sv

from app.annotator import FrameAnnotator
from app.db import DatabaseManager
from app.geometry import self_intersects, suggest_table_outlines, tidy_polygon
from app.logic import RestaurantLogic
from app.pipeline import MultiCameraPipelineManager, VideoPipeline
from app.schemas import FloorConfigPayload, StreamSourceRequest, TrackRoleRequest, ZonesPayload
from app.tracker import PersonTracker, TrackedPerson, compute_centroid


def make_person(
    track_id: int,
    cx: float,
    cy: float,
    w: int = 1000,
    h: int = 1000,
    box_size: float = 40.0,
) -> TrackedPerson:
    half = box_size / 2.0
    return TrackedPerson(
        track_id=track_id,
        xyxy=(cx - half, cy - half, cx + half, cy + half),
        confidence=0.85,
        centroid_px=(cx, cy),
        centroid_norm=(cx / w, cy / h),
    )


ZONES_FIXTURE = [
    {
        "id": "T1",
        "name": "Table 1",
        "capacity": 4,
        "points": [[0.1, 0.1], [0.3, 0.1], [0.3, 0.3], [0.1, 0.3]],
    },
    {
        "id": "T2",
        "name": "Table 2",
        "capacity": 4,
        "points": [[0.4, 0.1], [0.6, 0.1], [0.6, 0.3], [0.4, 0.3]],
    },
    {
        "id": "T3",
        "name": "Table 3",
        "capacity": 4,
        "points": [[0.7, 0.1], [0.9, 0.1], [0.9, 0.3], [0.7, 0.3]],
    },
]


class DummyDetector:
    model_name = "yolov8n.pt"
    device = "cpu"

    def detect(self, frame: np.ndarray) -> sv.Detections:
        return sv.Detections.empty()

    def detect_table_zones(self, frames: list[np.ndarray]) -> list[dict]:
        return []

    def detect_people_points(self, frame: np.ndarray) -> list[list[float]]:
        return [[0.2, 0.2]]


class DummyCapture:
    """Finite in-memory VideoCapture mock (never loops endlessly)."""

    def __init__(self, total_frames: int = 4) -> None:
        self.total_frames = total_frames
        self.idx = 0
        self.released = False

    def isOpened(self) -> bool:
        return True

    def set(self, prop: int, value: float) -> bool:
        return True

    def get(self, prop: int) -> float:
        return 30.0

    def read(self) -> tuple[bool, np.ndarray | None]:
        if self.idx >= self.total_frames:
            return False, None
        self.idx += 1
        return True, np.zeros((360, 640, 3), dtype=np.uint8)

    def release(self) -> None:
        self.released = True


class TestRestaurantCVCore(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp_dir = tempfile.TemporaryDirectory()
        self.db_path = Path(self.tmp_dir.name) / "test.db"
        self.zones_path = Path(self.tmp_dir.name) / "zones.json"
        self.db = DatabaseManager(self.db_path)
        self.logic = RestaurantLogic(self.db, zones_path=self.zones_path)
        self.logic.save_zones_to_disk(ZONES_FIXTURE)

    def tearDown(self) -> None:
        self.logic.finalize()
        self.db.close()
        self.tmp_dir.cleanup()

    def test_tracker_bytetrack_and_centroid(self) -> None:
        self.assertEqual(sv.__version__, "0.25.1")
        tracker = PersonTracker()
        dets = sv.Detections(
            xyxy=np.array([[100.0, 200.0, 160.0, 320.0]], dtype=np.float32),
            confidence=np.array([0.75], dtype=np.float32),
            class_id=np.array([0], dtype=int),
        )
        tracked = tracker.update(dets)
        persons = PersonTracker.extract_tracked_persons(tracked, 1000, 1000)
        self.assertEqual(len(persons), 1)
        self.assertEqual(compute_centroid([100, 200, 160, 320]), (130.0, 260.0))
        self.assertEqual(persons[0].centroid_px, (130.0, 260.0))

        empty_tracked = tracker.update(sv.Detections.empty())
        self.assertEqual(
            len(PersonTracker.extract_tracked_persons(empty_tracked, 1000, 1000)), 0
        )

    def test_customer_dwell_empty_frame_grace_and_cleaning_lifecycle(self) -> None:
        p1 = make_person(1, 200.0, 200.0)
        state = self.logic.update([p1], 1000, 1000, now_ts=100.0)
        self.assertEqual(state["tables"][0]["status"], "AVAILABLE")

        state = self.logic.update([p1], 1000, 1000, now_ts=105.0)
        t1 = state["tables"][0]
        self.assertEqual(t1["status"], "OCCUPIED")
        self.assertEqual(t1["occupant_count"], 1)
        self.assertGreaterEqual(t1["live_occupied_seconds"], 5.0)

        state = self.logic.update([p1], 1000, 1000, now_ts=110.0)
        self.assertAlmostEqual(
            state["tables"][0]["live_occupied_seconds"], 10.0, places=1
        )

        state = self.logic.update([], 1000, 1000, now_ts=111.0)
        self.assertEqual(state["tables"][0]["status"], "OCCUPIED")

        state = self.logic.update([], 1000, 1000, now_ts=113.0)
        self.assertEqual(state["tables"][0]["status"], "NEEDS_CLEANING")
        self.assertEqual(state["tables"][0]["occupant_count"], 0)

        state = self.logic.update([], 1000, 1000, now_ts=130.0)
        self.assertEqual(state["tables"][0]["status"], "NEEDS_CLEANING")

        clean_res = self.logic.confirm_cleaned("T1", now_ts=135.0)
        self.assertEqual(clean_res["previous_status"], "NEEDS_CLEANING")
        self.assertEqual(clean_res["new_status"], "AVAILABLE")

        analytics = self.db.get_analytics(self.logic.get_table_names_map())
        self.assertEqual(analytics["summary"]["total_sessions"], 1)

    def test_geometry_separation_and_bowtie_repair(self) -> None:
        bowtie = [(0.1, 0.1), (0.3, 0.3), (0.3, 0.1), (0.1, 0.3)]
        self.assertTrue(self_intersects(bowtie))
        fixed = tidy_polygon(bowtie)
        self.assertFalse(self_intersects(fixed))

        # Two adjacent tables with chairs in between should separate cleanly (non-overlapping)
        outlines = suggest_table_outlines(
            table_boxes=np.array([[100, 100, 200, 200], [240, 100, 340, 200]], dtype=float),
            table_scores=np.array([0.9, 0.85]),
            chair_boxes=np.array([[195, 130, 245, 170]], dtype=float),
            people_points=np.array([[220, 150]], dtype=float),
            frame_size=(1000, 1000),
        )
        self.assertEqual(len(outlines), 2)
        t1_max_x = max(p[0] for p in outlines[0])
        t2_min_x = min(p[0] for p in outlines[1])
        self.assertLessEqual(t1_max_x, t2_min_x + 1e-6)

    def test_service_zone_waiter_signal_long_dwell_lock_and_two_diners(self) -> None:
        self.logic.save_zones_to_disk(
            [
                *ZONES_FIXTURE,
                {
                    "id": "BAR1",
                    "name": "Bar Counter",
                    "kind": "service",
                    "capacity": 2,
                    "points": [[0.02, 0.6], [0.2, 0.6], [0.2, 0.9], [0.02, 0.9]],
                },
            ]
        )
        # Dining tables count remains 3 (BAR1 excluded from dining tables list)
        state = self.logic.get_state(now_ts=1.0)
        self.assertEqual(len(state["tables"]), 3)

        # Two diners sit at T1 (one centered at 200,200, second on chair edge at 305,200)
        diner_a = make_person(21, 200.0, 200.0)
        diner_b = make_person(22, 305.0, 200.0, box_size=60.0)
        self.logic.update([diner_a, diner_b], 1000, 1000, now_ts=10.0)
        state = self.logic.update([diner_a, diner_b], 1000, 1000, now_ts=26.0)
        self.assertEqual(state["tables"][0]["occupant_count"], 2)
        # Diner A sat >= 15s -> customer_locked=True, so walking past T2 & T3 won't promote to waiter
        self.assertTrue(self.logic.tracks[21].customer_locked)
        self.logic.update([make_person(21, 500.0, 200.0)], 1000, 1000, now_ts=29.0)
        self.logic.update([make_person(21, 500.0, 200.0)], 1000, 1000, now_ts=31.0)
        self.logic.update([make_person(21, 800.0, 200.0)], 1000, 1000, now_ts=32.0)
        self.logic.update([make_person(21, 800.0, 200.0)], 1000, 1000, now_ts=34.0)
        self.assertFalse(self.logic.tracks[21].is_waiter)

        # Waiter visits BAR1 (1.6s) then T2 (1.6s) -> promoted to waiter immediately!
        w_bar = make_person(30, 100.0, 750.0)
        w_t2 = make_person(30, 500.0, 200.0)
        self.logic.update([w_bar], 1000, 1000, now_ts=40.0)
        self.logic.update([w_bar], 1000, 1000, now_ts=41.7)
        self.logic.update([w_t2], 1000, 1000, now_ts=42.0)
        self.logic.update([w_t2], 1000, 1000, now_ts=43.7)
        self.assertTrue(self.logic.tracks[30].is_waiter)

        # Manual override flips track 30 back to customer
        self.logic.set_track_role("cam1", 30, "customer", now_ts=44.0)
        self.assertFalse(self.logic.tracks[30].is_waiter)
        self.assertEqual(analytics["summary"]["total_cleanings"], 1)

    def test_customer_dwell_survives_short_detection_flicker(self) -> None:
        p2 = make_person(2, 500.0, 200.0)
        self.logic.update([p2], 1000, 1000, now_ts=200.0)
        self.logic.update([p2], 1000, 1000, now_ts=203.0)
        self.logic.update([], 1000, 1000, now_ts=203.5)
        state = self.logic.update([p2], 1000, 1000, now_ts=205.2)
        self.assertEqual(self.logic.tracks[2].customer_state, "AT_TABLE")
        self.assertEqual(state["tables"][1]["status"], "OCCUPIED")

    def test_waiter_promotion_bug_fix_and_serving_visits(self) -> None:
        p9_t2 = make_person(9, 500.0, 200.0)
        p9_t3 = make_person(9, 800.0, 200.0)
        p9_t1 = make_person(9, 200.0, 200.0)

        self.logic.update([p9_t2], 1000, 1000, now_ts=25.0)
        self.logic.update([p9_t2], 1000, 1000, now_ts=26.6)
        self.logic.update([p9_t3], 1000, 1000, now_ts=27.0)
        self.logic.update([p9_t3], 1000, 1000, now_ts=28.6)
        self.logic.update([p9_t1], 1000, 1000, now_ts=29.0)
        state = self.logic.update([p9_t1], 1000, 1000, now_ts=30.6)
        self.assertTrue(self.logic.tracks[9].is_waiter)
        self.assertEqual(self.logic.tracks[9].customer_state, "WALKING")

        state = self.logic.update([p9_t1], 1000, 1000, now_ts=33.7)
        self.assertEqual(self.logic.tracks[9].waiter_state, "SERVING")
        self.assertGreaterEqual(state["tables"][0]["waiter_visits"], 1)

        p10_t2 = make_person(10, 500.0, 200.0)
        p10_t1 = make_person(10, 200.0, 200.0)
        p10_t3 = make_person(10, 800.0, 200.0)

        self.logic.update([p10_t2], 1000, 1000, now_ts=50.0)
        self.logic.update([p10_t2], 1000, 1000, now_ts=51.6)
        self.logic.update([p10_t1], 1000, 1000, now_ts=52.0)
        state = self.logic.update([p10_t1], 1000, 1000, now_ts=57.2)
        self.assertEqual(self.logic.tracks[10].customer_state, "AT_TABLE")
        self.assertEqual(state["tables"][0]["status"], "OCCUPIED")
        self.assertIn(10, state["tables"][0]["occupant_track_ids"])

        self.logic.update([p10_t3], 1000, 1000, now_ts=57.5)
        state = self.logic.update([p10_t3], 1000, 1000, now_ts=59.1)
        self.assertTrue(self.logic.tracks[10].is_waiter)
        self.assertEqual(self.logic.tracks[10].customer_state, "WALKING")
        self.assertNotIn(10, state["tables"][0]["occupant_track_ids"])
        self.assertEqual(state["tables"][0]["status"], "AVAILABLE")

        frame = np.zeros((720, 1280, 3), dtype=np.uint8)
        annotated = FrameAnnotator.annotate(
            frame,
            self.logic.get_render_snapshot(now_ts=59.1),
            fps=30.0,
            device="cpu",
            source_label="test.mp4",
        )
        self.assertEqual(annotated.shape, frame.shape)

    def test_homography_prevents_table_index_collision(self) -> None:
        # Calibrate cam1 (identity floor) and cam2 (horizontally mirrored side camera)
        floor_corners = [[0.1, 0.1], [0.9, 0.1], [0.9, 0.9], [0.1, 0.9]]
        cam2_mirrored_corners = [[0.9, 0.1], [0.1, 0.1], [0.1, 0.9], [0.9, 0.9]]

        self.logic.save_floor_config_to_disk(
            {
                "master_tables": [],
                "perspectives": [
                    {
                        "camera_id": "cam1",
                        "label": "Main",
                        "calibration": {
                            "camera_points": floor_corners,
                            "floor_points": floor_corners,
                        },
                        "zones": [],
                    },
                    {
                        "camera_id": "cam2",
                        "label": "Side Mirrored",
                        "calibration": {
                            "camera_points": cam2_mirrored_corners,
                            "floor_points": floor_corners,
                        },
                        "zones": [],
                    },
                ],
            }
        )

        # Cam1 detects table on left [0.15..0.35, 0.2..0.4]; Cam2 sees same physical table on right [0.65..0.85, 0.2..0.4]
        cam1_det = [
            {
                "id": "T1",
                "name": "Table 1",
                "capacity": 4,
                "points": [[0.15, 0.2], [0.35, 0.2], [0.35, 0.4], [0.15, 0.4]],
            }
        ]
        cam2_det = [
            {
                "id": "T1",
                "name": "Table 1",
                "capacity": 4,
                "points": [[0.65, 0.2], [0.85, 0.2], [0.85, 0.4], [0.65, 0.4]],
            }
        ]

        merged = self.logic.merge_multi_camera_detections(
            {"cam1": cam1_det, "cam2": cam2_det}
        )
        # Must merge into ONE canonical global table T1 bound to both perspectives!
        self.assertEqual(len(merged["master_tables"]), 1)
        self.assertEqual(merged["master_tables"][0]["id"], "T1")
        cam1_ids = [z["table_id"] for z in merged["perspectives"][0]["zones"]]
        cam2_ids = [z["table_id"] for z in merged["perspectives"][1]["zones"]]
        self.assertEqual(cam1_ids, ["T1"])
        self.assertEqual(cam2_ids, ["T1"])

    def test_multi_view_occlusion_fusion_and_no_double_counting(self) -> None:
        # Both cam1 and cam2 watch canonical T1
        self.logic.save_floor_config_to_disk(
            {
                "master_tables": [
                    {
                        "id": "T1",
                        "name": "Table 1",
                        "capacity": 4,
                        "floor_points": [[0.1, 0.1], [0.3, 0.1], [0.3, 0.3], [0.1, 0.3]],
                    }
                ],
                "perspectives": [
                    {
                        "camera_id": "cam1",
                        "label": "Cam 1",
                        "calibration": {"camera_points": [], "floor_points": []},
                        "zones": [
                            {
                                "table_id": "T1",
                                "points": [[0.1, 0.1], [0.3, 0.1], [0.3, 0.3], [0.1, 0.3]],
                            }
                        ],
                    },
                    {
                        "camera_id": "cam2",
                        "label": "Cam 2",
                        "calibration": {"camera_points": [], "floor_points": []},
                        "zones": [
                            {
                                "table_id": "T1",
                                "points": [[0.7, 0.1], [0.9, 0.1], [0.9, 0.3], [0.7, 0.3]],
                            }
                        ],
                    },
                ],
            }
        )

        # Same guest (track #1 on cam1, track #1 on cam2) sits for 5s
        c1 = make_person(1, 200.0, 200.0)
        c2 = make_person(1, 800.0, 200.0)
        self.logic.update([c1], 1000, 1000, now_ts=10.0, camera_id="cam1")
        self.logic.update([c2], 1000, 1000, now_ts=10.0, camera_id="cam2")
        self.logic.update([c1], 1000, 1000, now_ts=15.2, camera_id="cam1")
        state = self.logic.update([c2], 1000, 1000, now_ts=15.2, camera_id="cam2")

        # Fused occupant_count must be max across cameras = 1 (not 2!)
        self.assertEqual(state["tables"][0]["status"], "OCCUPIED")
        self.assertEqual(state["tables"][0]["occupant_count"], 1)
        self.assertEqual(state["tables"][0]["observed_by_cameras"], ["cam1", "cam2"])

        # Cam1 is occluded (0 detections) for 4 seconds, while Cam2 still sees the guest!
        self.logic.update([], 1000, 1000, now_ts=19.5, camera_id="cam1")
        state = self.logic.update([c2], 1000, 1000, now_ts=19.5, camera_id="cam2")
        self.assertEqual(state["tables"][0]["status"], "OCCUPIED")
        self.assertEqual(state["tables"][0]["occupant_count"], 1)

        # Now BOTH Cam1 and Cam2 see empty; grace period (2.0s) starts at t=22.0 and completes at t=24.1
        self.logic.update([], 1000, 1000, now_ts=22.0, camera_id="cam1")
        self.logic.update([], 1000, 1000, now_ts=22.0, camera_id="cam2")
        self.logic.update([], 1000, 1000, now_ts=24.1, camera_id="cam1")
        state = self.logic.update([], 1000, 1000, now_ts=24.1, camera_id="cam2")
        self.assertEqual(state["tables"][0]["status"], "NEEDS_CLEANING")
        analytics = self.db.get_analytics(self.logic.get_table_names_map())
        self.assertEqual(analytics["summary"]["total_sessions"], 1)

    def test_geometry_separation_and_bowtie_repair(self) -> None:
        bowtie = [(0.1, 0.1), (0.3, 0.3), (0.3, 0.1), (0.1, 0.3)]
        self.assertTrue(self_intersects(bowtie))
        fixed = tidy_polygon(bowtie)
        self.assertFalse(self_intersects(fixed))

        # Two adjacent tables with chairs in between should separate cleanly (non-overlapping)
        outlines = suggest_table_outlines(
            table_boxes=np.array([[100, 100, 200, 200], [240, 100, 340, 200]], dtype=float),
            table_scores=np.array([0.9, 0.85]),
            chair_boxes=np.array([[195, 130, 245, 170]], dtype=float),
            people_points=np.array([[220, 150]], dtype=float),
            frame_size=(1000, 1000),
        )
        self.assertEqual(len(outlines), 2)
        t1_max_x = max(p[0] for p in outlines[0])
        t2_min_x = min(p[0] for p in outlines[1])
        self.assertLessEqual(t1_max_x, t2_min_x + 1e-6)

    def test_service_zone_waiter_signal_long_dwell_lock_and_two_diners(self) -> None:
        self.logic.save_zones_to_disk(
            [
                *ZONES_FIXTURE,
                {
                    "id": "BAR1",
                    "name": "Bar Counter",
                    "kind": "service",
                    "capacity": 2,
                    "points": [[0.02, 0.6], [0.2, 0.6], [0.2, 0.9], [0.02, 0.9]],
                },
            ]
        )
        # Dining tables count remains 3 (BAR1 excluded from dining tables list)
        state = self.logic.get_state(now_ts=1.0)
        self.assertEqual(len(state["tables"]), 3)

        # Two diners sit at T1 (one centered at 200,200, second on chair edge at 305,200)
        diner_a = make_person(21, 200.0, 200.0)
        diner_b = make_person(22, 305.0, 200.0, box_size=60.0)
        self.logic.update([diner_a, diner_b], 1000, 1000, now_ts=10.0)
        state = self.logic.update([diner_a, diner_b], 1000, 1000, now_ts=26.0)
        self.assertEqual(state["tables"][0]["occupant_count"], 2)
        # Diner A sat >= 15s -> customer_locked=True, so walking past T2 & T3 won't promote to waiter
        self.assertTrue(self.logic.tracks[21].customer_locked)
        self.logic.update([make_person(21, 500.0, 200.0)], 1000, 1000, now_ts=29.0)
        self.logic.update([make_person(21, 500.0, 200.0)], 1000, 1000, now_ts=31.0)
        self.logic.update([make_person(21, 800.0, 200.0)], 1000, 1000, now_ts=32.0)
        self.logic.update([make_person(21, 800.0, 200.0)], 1000, 1000, now_ts=34.0)
        self.assertFalse(self.logic.tracks[21].is_waiter)

        # Waiter visits BAR1 (1.6s) then T2 (1.6s) -> promoted to waiter immediately!
        w_bar = make_person(30, 100.0, 750.0)
        w_t2 = make_person(30, 500.0, 200.0)
        self.logic.update([w_bar], 1000, 1000, now_ts=40.0)
        self.logic.update([w_bar], 1000, 1000, now_ts=41.7)
        self.logic.update([w_t2], 1000, 1000, now_ts=42.0)
        self.logic.update([w_t2], 1000, 1000, now_ts=43.7)
        self.assertTrue(self.logic.tracks[30].is_waiter)

        # Manual override flips track 30 back to customer
        self.logic.set_track_role("cam1", 30, "customer", now_ts=44.0)
        self.assertFalse(self.logic.tracks[30].is_waiter)

    def test_observing_role_persists_until_customer_or_waiter_criteria(self) -> None:
        # Walking / waiting track must remain "observing" well past 2 seconds (e.g., 10s)
        walker = make_person(77, 10.0, 10.0)
        self.logic.update([walker], 1000, 1000, now_ts=0.0)
        state = self.logic.update([walker], 1000, 1000, now_ts=10.0)
        self.assertEqual(state["active_customers"], 0)
        self.assertEqual(state["active_waiters"], 0)
        self.assertEqual(state["active_tracks"][0]["role"], "observing")
        snap = self.logic.get_render_snapshot(now_ts=10.0)
        self.assertEqual(snap["tracks"][0]["state_label"], "OBSERVING")

        # Sitting inside Table 1 for 4.0s (< 5.0s dwell) still stays "observing"
        seated_t1 = make_person(77, 200.0, 200.0)
        self.logic.update([seated_t1], 1000, 1000, now_ts=11.0)
        state = self.logic.update([seated_t1], 1000, 1000, now_ts=15.0)
        self.assertEqual(state["active_tracks"][0]["role"], "observing")

        # At >= 5.0s dwell, transitions to customer (AT_TABLE)
        state = self.logic.update([seated_t1], 1000, 1000, now_ts=16.1)
        self.assertEqual(state["active_tracks"][0]["role"], "customer")
        self.assertEqual(state["active_tracks"][0]["state"], "AT_TABLE")
        self.assertEqual(state["active_customers"], 1)

        # Waiter candidate stays "observing" across T1 & T2, then turns "waiter" on T3
        w_t1 = make_person(88, 200.0, 200.0)
        w_t2 = make_person(88, 500.0, 200.0)
        w_t3 = make_person(88, 800.0, 200.0)
        self.logic.update([w_t1], 1000, 1000, now_ts=20.0)
        state = self.logic.update([w_t1], 1000, 1000, now_ts=22.0)
        w_track = [t for t in state["active_tracks"] if t["track_id"] == 88][0]
        self.assertEqual(w_track["role"], "observing")
        self.logic.update([w_t2], 1000, 1000, now_ts=23.0)
        self.logic.update([w_t2], 1000, 1000, now_ts=24.6)
        self.logic.update([w_t3], 1000, 1000, now_ts=25.0)
        state = self.logic.update([w_t3], 1000, 1000, now_ts=26.6)
        w_track = [t for t in state["active_tracks"] if t["track_id"] == 88][0]
        self.assertEqual(w_track["role"], "waiter")

    def test_pipeline_daemon_thread_and_clean_stop(self) -> None:
        pipeline = VideoPipeline(
            detector=DummyDetector(),  # type: ignore[arg-type]
            tracker=PersonTracker(),
            logic=self.logic,
        )
        dummy_video = Path(self.tmp_dir.name) / "sample.mp4"
        dummy_video.write_bytes(b"mock")
        cap = DummyCapture(total_frames=4)

        with patch.object(pipeline, "_open_capture", return_value=cap):
            res = pipeline.start_source(
                source_type="file",
                source=str(dummy_video),
                loop=False,
            )
            self.assertTrue(res["ok"])
            worker = pipeline._worker_thread
            self.assertIsNotNone(worker)
            assert worker is not None
            self.assertTrue(worker.daemon)

            deadline = time.time() + 3.0
            while worker.is_alive() and time.time() < deadline:
                time.sleep(0.02)

            stop_res = pipeline.stop()
            self.assertEqual(stop_res["status"], "stopped")
            self.assertTrue(cap.released)
            self.assertIsNone(pipeline._worker_thread)

    def test_fastapi_endpoints_with_mocks(self) -> None:
        import app.main as main_mod

        detector = DummyDetector()
        manager = MultiCameraPipelineManager(
            detector=detector,  # type: ignore[arg-type]
            logic=self.logic,
        )
        main_mod.container.shutdown_event.clear()
        main_mod.container.db = self.db
        main_mod.container.detector = detector  # type: ignore[assignment]
        main_mod.container.logic = self.logic
        main_mod.container.manager = manager

        try:
            health = main_mod.get_health()
            self.assertEqual(health.status, "ok")
            self.assertEqual(health.zones_count, 3)
            self.assertEqual(health.cameras_count, 2)

            cams = main_mod.list_cameras()
            self.assertEqual(len(cams["cameras"]), 2)

            zones_res = main_mod.update_zones(
                ZonesPayload(camera_id="cam1", zones=ZONES_FIXTURE)  # type: ignore[arg-type]
            )
            self.assertEqual(len(zones_res.zones), 3)

            floor_cfg = main_mod.get_floor_config()
            self.assertEqual(len(floor_cfg.master_tables), 3)
            updated_floor = main_mod.update_floor_config(
                FloorConfigPayload(**floor_cfg.model_dump())
            )
            self.assertEqual(len(updated_floor.perspectives), 2)

            state = main_mod.get_state()
            self.assertEqual(len(state.tables), 3)
            self.assertEqual(len(state.cameras), 2)

            snap = main_mod.get_snapshot(camera_id="cam1")
            self.assertEqual(snap.media_type, "image/jpeg")
            self.assertGreater(len(snap.body), 0)

            pts_res = main_mod.get_detected_people_points(camera_id="cam1")
            self.assertEqual(pts_res["points"], [[0.2, 0.2]])

            self.logic.update([make_person(44, 200.0, 200.0)], 1000, 1000, now_ts=50.0)
            role_res = main_mod.override_track_role(
                TrackRoleRequest(camera_id="cam1", track_id=44, role="waiter")
            )
            self.assertEqual(role_res["role"], "waiter")

            clean_res = main_mod.confirm_table_cleaned("T1")
            self.assertEqual(clean_res.new_status, "AVAILABLE")

            ctrl_res = main_mod.control_stream_source(
                StreamSourceRequest(camera_id="cam1", action="stop")
            )
            self.assertEqual(ctrl_res.status, "stopped")

            csv_res = main_mod.export_analytics(format="csv")
            self.assertIn("record_type,id,table_id", csv_res.body.decode("utf-8"))

            json_res = main_mod.export_analytics(format="json")
            parsed = json.loads(json_res.body.decode("utf-8"))
            self.assertIn("occupancy_sessions", parsed)
        finally:
            main_mod.container.shutdown_event.set()
            manager.stop_all()


if __name__ == "__main__":
    unittest.main()
