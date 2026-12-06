"""Verification tests for Backend CV Core, Pipeline Thread Safety, DB, and FastAPI."""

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
from app.logic import RestaurantLogic
from app.pipeline import VideoPipeline
from app.schemas import StreamSourceRequest, ZonesPayload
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

        # Empty frame update must not crash
        empty_tracked = tracker.update(sv.Detections.empty())
        self.assertEqual(
            len(PersonTracker.extract_tracked_persons(empty_tracked, 1000, 1000)), 0
        )

    def test_customer_dwell_empty_frame_grace_and_cleaning_lifecycle(self) -> None:
        p1 = make_person(1, 200.0, 200.0)
        state = self.logic.update([p1], 1000, 1000, now_ts=100.0)
        self.assertEqual(state["tables"][0]["status"], "AVAILABLE")

        # After 5.0s continuous dwell -> AT_TABLE & OCCUPIED, live timer immediately > 0
        state = self.logic.update([p1], 1000, 1000, now_ts=105.0)
        t1 = state["tables"][0]
        self.assertEqual(t1["status"], "OCCUPIED")
        self.assertEqual(t1["occupant_count"], 1)
        self.assertGreaterEqual(t1["live_occupied_seconds"], 5.0)

        # At 110.0s, timer ticks live to 10.0s
        state = self.logic.update([p1], 1000, 1000, now_ts=110.0)
        self.assertAlmostEqual(
            state["tables"][0]["live_occupied_seconds"], 10.0, places=1
        )

        # Empty frame (0 detections) at 111.0s -> still within 2.0s grace period
        state = self.logic.update([], 1000, 1000, now_ts=111.0)
        self.assertEqual(state["tables"][0]["status"], "OCCUPIED")

        # Empty frame at 113.0s -> exceeds 2.0s grace period -> NEEDS_CLEANING
        state = self.logic.update([], 1000, 1000, now_ts=113.0)
        self.assertEqual(state["tables"][0]["status"], "NEEDS_CLEANING")
        self.assertEqual(state["tables"][0]["occupant_count"], 0)

        # Remains NEEDS_CLEANING on subsequent empty frames
        state = self.logic.update([], 1000, 1000, now_ts=130.0)
        self.assertEqual(state["tables"][0]["status"], "NEEDS_CLEANING")

        # Confirm cleaned -> AVAILABLE & logged in DB
        clean_res = self.logic.confirm_cleaned("T1", now_ts=135.0)
        self.assertEqual(clean_res["previous_status"], "NEEDS_CLEANING")
        self.assertEqual(clean_res["new_status"], "AVAILABLE")

        analytics = self.db.get_analytics(self.logic.get_table_names_map())
        self.assertEqual(analytics["summary"]["total_sessions"], 1)
        self.assertEqual(analytics["summary"]["total_cleanings"], 1)

    def test_customer_dwell_survives_short_detection_flicker(self) -> None:
        p2 = make_person(2, 500.0, 200.0)
        self.logic.update([p2], 1000, 1000, now_ts=200.0)
        self.logic.update([p2], 1000, 1000, now_ts=203.0)
        # Brief 0.5s detection dropout at t=203.5s should NOT reset candidate_enter_time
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

        # Waiter stays in T1 >= 3.0s -> APPROACHING -> SERVING -> waiter_visits += 1
        state = self.logic.update([p9_t1], 1000, 1000, now_ts=33.7)
        self.assertEqual(self.logic.tracks[9].waiter_state, "SERVING")
        self.assertGreaterEqual(state["tables"][0]["waiter_visits"], 1)

        # Explicitly verify promotion while AT_TABLE cancels active occupancy immediately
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

        # Within 2.0s grace period of leaving T1, enters T3 and dwells 1.6s -> promotes!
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

            # Wait briefly for finite 4-frame mock video to finish
            deadline = time.time() + 3.0
            while worker.is_alive() and time.time() < deadline:
                time.sleep(0.02)

            stop_res = pipeline.stop()
            self.assertEqual(stop_res["status"], "stopped")
            self.assertTrue(cap.released)
            self.assertIsNone(pipeline._worker_thread)

    def test_fastapi_endpoints_with_mocks(self) -> None:
        import app.main as main_mod

        pipeline = VideoPipeline(
            detector=DummyDetector(),  # type: ignore[arg-type]
            tracker=PersonTracker(),
            logic=self.logic,
        )
        main_mod.container.shutdown_event.clear()
        main_mod.container.db = self.db
        main_mod.container.detector = DummyDetector()  # type: ignore[assignment]
        main_mod.container.tracker = PersonTracker()
        main_mod.container.logic = self.logic
        main_mod.container.pipeline = pipeline

        try:
            health = main_mod.get_health()
            self.assertEqual(health.status, "ok")
            self.assertEqual(health.zones_count, 3)

            zones_res = main_mod.update_zones(
                ZonesPayload(zones=ZONES_FIXTURE)  # type: ignore[arg-type]
            )
            self.assertEqual(len(zones_res.zones), 3)

            state = main_mod.get_state()
            self.assertEqual(len(state.tables), 3)

            snap = main_mod.get_snapshot()
            self.assertEqual(snap.media_type, "image/jpeg")
            self.assertGreater(len(snap.body), 0)

            clean_res = main_mod.confirm_table_cleaned("T1")
            self.assertEqual(clean_res.new_status, "AVAILABLE")

            ctrl_res = main_mod.control_stream_source(
                StreamSourceRequest(action="stop")
            )
            self.assertEqual(ctrl_res.status, "stopped")

            csv_res = main_mod.export_analytics(format="csv")
            self.assertIn("record_type,id,table_id", csv_res.body.decode("utf-8"))

            json_res = main_mod.export_analytics(format="json")
            parsed = json.loads(json_res.body.decode("utf-8"))
            self.assertIn("occupancy_sessions", parsed)
        finally:
            main_mod.container.shutdown_event.set()
            pipeline.stop()


if __name__ == "__main__":
    unittest.main()
