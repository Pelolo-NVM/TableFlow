"""Decoupled multi-camera frame streaming & YOLO detection worker pipelines."""

from __future__ import annotations

import threading
import time
from pathlib import Path
from typing import Any

import cv2
import numpy as np
import supervision as sv

from .annotator import FrameAnnotator
from .config import (
    DEFAULT_CAMERAS,
    PROCESS_EVERY_N_FRAMES,
    STREAM_JPEG_QUALITY,
    VIDEOS_DIR,
)
from .detector import PersonDetector
from .logic import RestaurantLogic
from .tracker import PersonTracker, TrackedPerson


def _build_placeholder_frame(message: str, subtext: str = "") -> np.ndarray:
    """Create a clean dark 1280x720 placeholder frame when idle or connecting."""
    frame = np.zeros((720, 1280, 3), dtype=np.uint8)
    frame[:] = (22, 26, 36)

    for x in range(0, 1280, 80):
        cv2.line(frame, (x, 0), (x, 720), (31, 36, 48), 1)
    for y in range(0, 720, 80):
        cv2.line(frame, (0, y), (1280, y), (31, 36, 48), 1)

    (mw, _), _ = cv2.getTextSize(message, cv2.FONT_HERSHEY_SIMPLEX, 0.9, 2)
    cv2.putText(
        frame,
        message,
        ((1280 - mw) // 2, 340),
        cv2.FONT_HERSHEY_SIMPLEX,
        0.9,
        (228, 234, 245),
        2,
        cv2.LINE_AA,
    )
    if subtext:
        (sw, _), _ = cv2.getTextSize(subtext, cv2.FONT_HERSHEY_SIMPLEX, 0.58, 1)
        cv2.putText(
            frame,
            subtext,
            ((1280 - sw) // 2, 390),
            cv2.FONT_HERSHEY_SIMPLEX,
            0.58,
            (148, 163, 184),
            1,
            cv2.LINE_AA,
        )
    return frame


def _encode_jpeg(frame: np.ndarray, quality: int = STREAM_JPEG_QUALITY) -> bytes:
    ok, buf = cv2.imencode(".jpg", frame, [cv2.IMWRITE_JPEG_QUALITY, quality])
    if not ok:
        return b""
    return buf.tobytes()


class VideoPipeline:
    """Decoupled frame reader/encoder thread and async YOLO+ByteTrack detection thread."""

    def __init__(
        self,
        detector: PersonDetector,
        tracker: PersonTracker,
        logic: RestaurantLogic,
        camera_id: str = "cam1",
        label: str = "Perspective 1 (Main)",
    ) -> None:
        self.detector = detector
        self.tracker = tracker
        self.logic = logic
        self.camera_id = camera_id
        self.label = label

        self._lock = threading.RLock()
        self._frame_ready = threading.Condition(self._lock)
        self._stop_event = threading.Event()
        self._frame_thread: threading.Thread | None = None
        self._detection_thread: threading.Thread | None = None
        # Backward-compat alias checked by unit tests
        self._worker_thread: threading.Thread | None = None

        self.status: str = "stopped"  # running | paused | stopped | error
        self.source_type: str | None = None
        self.source: str | None = None
        self._resolved_source: str | None = None
        self.loop: bool = True
        self.error_message: str = ""

        self.fps: float = 0.0
        self.detection_fps: float = 0.0
        self.frame_width: int = 1280
        self.frame_height: int = 720

        placeholder = _build_placeholder_frame(
            f"{self.label}: Idle",
            "Select a sample .mp4 or enter an RTSP URL to start this perspective.",
        )
        self._has_real_frame: bool = False
        self._latest_raw_frame: np.ndarray = placeholder.copy()
        self._frame_seq: int = 0
        self._frame_ts: float = time.time()
        self._jpeg_seq: int = 0
        self._latest_annotated_jpeg: bytes = _encode_jpeg(placeholder)

    def _resolve_video_path(self, source: str) -> Path:
        candidate = Path(source)
        if candidate.is_absolute() and candidate.exists():
            return candidate
        in_videos = (VIDEOS_DIR / source).resolve()
        if not str(in_videos).startswith(str(VIDEOS_DIR.resolve())):
            raise ValueError("Invalid video filename path.")
        if not in_videos.exists():
            raise FileNotFoundError(f"Video file not found: {source}")
        return in_videos

    def _find_first_local_video(self) -> Path | None:
        exts = {".mp4", ".avi", ".mov", ".mkv", ".webm"}
        if not VIDEOS_DIR.exists():
            return None
        for p in sorted(VIDEOS_DIR.iterdir()):
            if p.is_file() and p.suffix.lower() in exts:
                return p
        return None

    def sample_frames(self, count: int = 3) -> list[np.ndarray]:
        """Sample frames from active stream or local video for table discovery/snapshot."""
        with self._lock:
            if self._has_real_frame and self._latest_raw_frame is not None:
                return [self._latest_raw_frame.copy()]

            target_video: Path | None = None
            if self.source_type == "file" and self._resolved_source:
                p = Path(self._resolved_source)
                if p.exists():
                    target_video = p
            if target_video is None:
                target_video = self._find_first_local_video()

        if target_video is None:
            return []

        cap = cv2.VideoCapture(str(target_video))
        if not cap.isOpened():
            return []
        frames: list[np.ndarray] = []
        try:
            total = int(cap.get(cv2.CAP_PROP_FRAME_COUNT)) or 1
            step = max(1, min(25, total // max(1, count)))
            for i in range(count):
                idx = min(i * step, max(0, total - 1))
                cap.set(cv2.CAP_PROP_POS_FRAMES, idx)
                ok, frame = cap.read()
                if ok and frame is not None:
                    frames.append(frame)
        finally:
            cap.release()

        if frames:
            with self._lock:
                if not self._has_real_frame:
                    first = frames[0]
                    self._latest_raw_frame = first.copy()
                    self._has_real_frame = True
                    self.frame_height, self.frame_width = first.shape[:2]
        return frames

    def get_detected_people_points(self) -> list[list[float]]:
        """Detect normalized person centroids on the current camera frame for Table Setup."""
        frames = self.sample_frames(count=1)
        if not frames:
            return []
        return self.detector.detect_people_points(frames[0])

    def auto_detect_tables(self) -> dict[str, Any]:
        frames = self.sample_frames(count=3)
        if not frames:
            return {
                "zones": self.logic.get_zones(camera_id=self.camera_id),
                "detected_count": 0,
                "message": "No active frame or video found in backend/videos/ for auto-detection.",
            }

        detected = self.detector.detect_table_zones(frames)
        if not detected:
            return {
                "zones": self.logic.get_zones(camera_id=self.camera_id),
                "detected_count": 0,
                "message": "No dining tables or chair groups detected automatically. Please draw table zones manually.",
            }

        persp = self.logic.perspectives.get(self.camera_id)
        if persp is not None and persp.homography is not None and len(self.logic.tables) > 0:
            aligned_zones: list[dict[str, Any]] = []
            used_ids: set[str] = set()
            next_num = len(self.logic.tables) + 1
            for z in detected:
                match = self.logic.match_zone_to_master_table(self.camera_id, z["points"])
                if match["matched"] and match["table_id"] not in used_ids:
                    tid = match["table_id"]
                    tname = match["table_name"]
                else:
                    tid = f"T{next_num}"
                    while tid in self.logic.tables or tid in used_ids:
                        next_num += 1
                        tid = f"T{next_num}"
                    tname = f"Table {next_num}"
                used_ids.add(tid)
                aligned_zones.append(
                    {
                        "id": tid,
                        "name": tname,
                        "kind": z.get("kind", "table"),
                        "capacity": z.get("capacity", 4),
                        "points": z["points"],
                    }
                )
            saved = self.logic.save_zones_to_disk(aligned_zones, camera_id=self.camera_id)
        else:
            saved = self.logic.save_zones_to_disk(detected, camera_id=self.camera_id)

        self.refresh_paused_annotation()
        return {
            "zones": saved,
            "detected_count": len(saved),
            "message": f"[{self.camera_id}] Automatically detected {len(saved)} table zone(s).",
        }

    def start_source(
        self,
        source_type: str,
        source: str | None,
        loop: bool = True,
    ) -> dict[str, Any]:
        if not source or not source.strip():
            raise ValueError("Video source cannot be empty.")

        clean_source = source.strip()
        if source_type == "file":
            resolved = str(self._resolve_video_path(clean_source))
            display_name = Path(resolved).name
        elif source_type == "rtsp":
            if not clean_source.lower().startswith(("rtsp://", "rtsps://", "http://", "https://")):
                raise ValueError("RTSP source must start with rtsp:// (or http://).")
            resolved = clean_source
            display_name = clean_source
        else:
            raise ValueError(f"Unsupported source_type: {source_type}")

        self.stop()

        with self._lock:
            self.source_type = source_type
            self.source = display_name
            self._resolved_source = resolved
            self.loop = bool(loop)
            self.status = "running"
            self.error_message = ""
            self.fps = 0.0
            self.detection_fps = 0.0
            self._frame_seq = 0
            self.tracker.reset()
            self._stop_event.clear()

            persp = self.logic.perspectives.get(self.camera_id)
            has_cam_zones = bool(persp and persp.zone_bindings)
            if not has_cam_zones and len(self.logic.tables) == 0 and source_type == "file":
                sampled = self.sample_frames(count=3)
                if sampled:
                    detected = self.detector.detect_table_zones(sampled)
                    if detected:
                        self.logic.save_zones_to_disk(detected, camera_id=self.camera_id)

            self._frame_thread = threading.Thread(
                target=self._frame_loop,
                args=(resolved, source_type, display_name),
                name=f"VideoFrameLoop-{self.camera_id}",
                daemon=True,
            )
            self._detection_thread = threading.Thread(
                target=self._detection_loop,
                name=f"VideoDetectionLoop-{self.camera_id}",
                daemon=True,
            )
            self._worker_thread = self._frame_thread
            self._frame_thread.start()
            self._detection_thread.start()

        return {
            "ok": True,
            "camera_id": self.camera_id,
            "status": "running",
            "source_type": source_type,
            "source": display_name,
            "loop": self.loop,
            "message": f"[{self.camera_id}] Started {source_type} stream: {display_name}",
        }

    def pause(self) -> dict[str, Any]:
        with self._lock:
            if self.status == "running":
                self.status = "paused"
                msg = f"[{self.camera_id}] Pipeline paused."
            else:
                msg = f"[{self.camera_id}] Pipeline is {self.status}."
            return {
                "ok": True,
                "camera_id": self.camera_id,
                "status": self.status,
                "source_type": self.source_type,
                "source": self.source,
                "loop": self.loop,
                "message": msg,
            }

    def resume(self) -> dict[str, Any]:
        with self._lock:
            if self.status == "paused":
                self.status = "running"
                msg = f"[{self.camera_id}] Pipeline resumed."
            else:
                msg = f"[{self.camera_id}] Pipeline is {self.status}."
            return {
                "ok": True,
                "camera_id": self.camera_id,
                "status": self.status,
                "source_type": self.source_type,
                "source": self.source,
                "loop": self.loop,
                "message": msg,
            }

    def stop(self) -> dict[str, Any]:
        """Stop both frame & detection daemon threads and finalize open sessions."""
        self._stop_event.set()
        with self._lock:
            self._frame_ready.notify_all()
            f_thread = self._frame_thread
            d_thread = self._detection_thread

        for t in (f_thread, d_thread):
            if t is not None and t.is_alive():
                t.join(timeout=4.0)

        self.logic.finalize(camera_id=self.camera_id)
        self.tracker.reset()

        with self._lock:
            self._frame_thread = None
            self._detection_thread = None
            self._worker_thread = None
            self.status = "stopped"
            self.fps = 0.0
            self.detection_fps = 0.0
            self._has_real_frame = False
            placeholder = _build_placeholder_frame(
                f"{self.label}: Stopped",
                "Press Start in Live Monitor to begin monitoring.",
            )
            self._latest_raw_frame = placeholder.copy()
            self._latest_annotated_jpeg = _encode_jpeg(placeholder)
            self._jpeg_seq += 1

        return {
            "ok": True,
            "camera_id": self.camera_id,
            "status": "stopped",
            "source_type": self.source_type,
            "source": self.source,
            "loop": self.loop,
            "message": f"[{self.camera_id}] Pipeline stopped.",
        }

    def refresh_paused_annotation(self) -> None:
        with self._lock:
            if not self._has_real_frame:
                return
            frame = self._latest_raw_frame.copy()
            render_data = self.logic.get_render_snapshot(camera_id=self.camera_id)
            annotated = FrameAnnotator.annotate(
                frame=frame,
                render_data=render_data,
                fps=self.fps,
                device=self.detector.device,
                source_label=f"{self.camera_id.upper()} | {self.source or ''}",
            )
            encoded = _encode_jpeg(annotated)
            if encoded:
                self._latest_annotated_jpeg = encoded
                self._jpeg_seq += 1

    def _open_capture(self, resolved_source: str, source_type: str) -> cv2.VideoCapture:
        cap = cv2.VideoCapture(resolved_source)
        if source_type == "rtsp":
            cap.set(cv2.CAP_PROP_BUFFERSIZE, 1)
        return cap

    def _frame_loop(
        self,
        resolved_source: str,
        source_type: str,
        display_name: str,
    ) -> None:
        """Read video frames at native FPS, render latest annotations, and notify detector."""
        cap = self._open_capture(resolved_source, source_type)
        if not cap.isOpened():
            with self._lock:
                self.status = "error"
                self.error_message = f"Failed to open video source: {display_name}"
                err_frame = _build_placeholder_frame(
                    f"{self.label}: Source Error",
                    display_name,
                )
                self._latest_raw_frame = err_frame.copy()
                self._latest_annotated_jpeg = _encode_jpeg(err_frame)
                self._jpeg_seq += 1
                self._frame_ready.notify_all()
            return

        source_fps = cap.get(cv2.CAP_PROP_FPS)
        eff_fps = source_fps if source_fps and 1.0 <= source_fps <= 120.0 else 25.0
        target_frame_interval = 1.0 / eff_fps

        session_epoch = time.time()
        video_elapsed = 0.0
        ema_fps = 0.0
        last_tick: float | None = None
        next_deadline: float | None = None

        try:
            while not self._stop_event.is_set():
                with self._lock:
                    paused = self.status == "paused"

                if paused:
                    time.sleep(0.05)
                    last_tick = None
                    next_deadline = None
                    continue

                ok, frame = cap.read()

                if not ok or frame is None:
                    if source_type == "file" and self.loop:
                        cap.set(cv2.CAP_PROP_POS_FRAMES, 0)
                        self.tracker.reset()
                        time.sleep(0.02)
                        continue
                    elif source_type == "rtsp":
                        cap.release()
                        time.sleep(1.5)
                        if self._stop_event.is_set():
                            break
                        cap = self._open_capture(resolved_source, source_type)
                        continue
                    else:
                        self._stop_event.set()
                        with self._lock:
                            self._frame_ready.notify_all()
                            self.status = "stopped"
                        self.logic.finalize(
                            now_ts=session_epoch + video_elapsed,
                            camera_id=self.camera_id,
                        )
                        break

                h, w = frame.shape[:2]
                current_ts = (
                    (session_epoch + video_elapsed)
                    if source_type == "file"
                    else time.time()
                )
                video_elapsed += target_frame_interval

                with self._lock:
                    self.frame_width = w
                    self.frame_height = h
                    self._has_real_frame = True
                    self._latest_raw_frame = frame
                    self._frame_ts = current_ts
                    self._frame_seq += 1
                    self._frame_ready.notify_all()

                now_perf = time.perf_counter()
                if last_tick is not None:
                    dt = max(1e-4, now_perf - last_tick)
                    inst_fps = 1.0 / dt
                    ema_fps = (
                        inst_fps
                        if ema_fps == 0.0
                        else (0.70 * ema_fps + 0.30 * inst_fps)
                    )
                last_tick = now_perf

                render_data = self.logic.get_render_snapshot(
                    now_ts=current_ts, camera_id=self.camera_id
                )
                annotated = FrameAnnotator.annotate(
                    frame=frame,
                    render_data=render_data,
                    fps=ema_fps,
                    device=self.detector.device,
                    source_label=f"{self.camera_id.upper()} | {display_name}",
                )
                ann_jpeg = _encode_jpeg(annotated, quality=STREAM_JPEG_QUALITY)

                with self._lock:
                    self.fps = round(ema_fps, 1)
                    if ann_jpeg:
                        self._latest_annotated_jpeg = ann_jpeg
                        self._jpeg_seq += 1

                if source_type == "file":
                    now_done = time.perf_counter()
                    if next_deadline is None or (now_done - next_deadline) > 0.25:
                        next_deadline = now_done + target_frame_interval
                    else:
                        next_deadline += target_frame_interval
                    sleep_for = next_deadline - now_done
                    if sleep_for > 0.002:
                        time.sleep(sleep_for)
        finally:
            cap.release()

    def _detection_loop(self) -> None:
        """Consume newest frames asynchronously for YOLO + ByteTrack + DFSM logic."""
        seen_seq = 0
        frames_waiting = 0
        ema_det_fps = 0.0
        last_det_tick = time.perf_counter()

        while not self._stop_event.is_set():
            with self._frame_ready:
                self._frame_ready.wait_for(
                    lambda: self._frame_seq != seen_seq or self._stop_event.is_set(),
                    timeout=0.5,
                )
                if self._stop_event.is_set() or self._frame_seq == seen_seq:
                    continue
                frames_waiting += self._frame_seq - seen_seq
                seen_seq = self._frame_seq
                if frames_waiting < PROCESS_EVERY_N_FRAMES:
                    continue
                frames_waiting = 0
                frame = self._latest_raw_frame
                frame_ts = self._frame_ts
                w = self.frame_width
                h = self.frame_height

            if len(self.logic.tables) == 0:
                detected = self.detector.detect_table_zones([frame])
                if detected:
                    self.logic.save_zones_to_disk(detected, camera_id=self.camera_id)

            detections = self.detector.detect(frame)
            tracked = self.tracker.update(detections)
            tracked_persons: list[TrackedPerson] = PersonTracker.extract_tracked_persons(
                tracked=tracked,
                frame_width=w,
                frame_height=h,
            )

            self.logic.update(
                tracked_persons,
                frame_width=w,
                frame_height=h,
                now_ts=frame_ts,
                camera_id=self.camera_id,
            )

            now_perf = time.perf_counter()
            dt = max(1e-4, now_perf - last_det_tick)
            last_det_tick = now_perf
            inst_det = 1.0 / dt
            ema_det_fps = (
                inst_det if ema_det_fps == 0.0 else (0.85 * ema_det_fps + 0.15 * inst_det)
            )
            with self._lock:
                self.detection_fps = round(ema_det_fps, 1)

    @property
    def jpeg_seq(self) -> int:
        with self._lock:
            return self._jpeg_seq

    def get_annotated_jpeg(self) -> bytes:
        with self._lock:
            return self._latest_annotated_jpeg

    def get_raw_jpeg(self) -> bytes:
        with self._lock:
            if not self._has_real_frame and self.camera_id == "cam1":
                self.sample_frames(count=1)
            frame = self._latest_raw_frame.copy()
        return _encode_jpeg(frame, quality=88)

    def get_camera_runtime(self) -> dict[str, Any]:
        persp = self.logic.perspectives.get(self.camera_id)
        with self._lock:
            return {
                "camera_id": self.camera_id,
                "label": self.label,
                "stream_status": self.status,
                "source_type": self.source_type,
                "source": self.source,
                "loop": self.loop,
                "fps": self.fps,
                "frame_width": self.frame_width,
                "frame_height": self.frame_height,
                "calibrated": bool(persp and persp.homography is not None),
                "zone_count": len(persp.zone_bindings) if persp else 0,
            }

    def get_full_state(self) -> dict[str, Any]:
        logic_state = self.logic.get_state()
        cam_runtime = self.get_camera_runtime()
        return {
            **logic_state,
            "stream_status": cam_runtime["stream_status"],
            "source_type": cam_runtime["source_type"],
            "source": cam_runtime["source"],
            "loop": cam_runtime["loop"],
            "fps": cam_runtime["fps"],
            "frame_width": cam_runtime["frame_width"],
            "frame_height": cam_runtime["frame_height"],
            "cameras": [cam_runtime],
        }


class MultiCameraPipelineManager:
    """Manages multiple VideoPipeline perspectives sharing one detector and fused logic."""

    def __init__(
        self,
        detector: PersonDetector,
        logic: RestaurantLogic,
    ) -> None:
        self.detector = detector
        self.logic = logic
        self.pipelines: dict[str, VideoPipeline] = {}

        for cam in DEFAULT_CAMERAS:
            cid = cam["camera_id"]
            self.pipelines[cid] = VideoPipeline(
                detector=self.detector,
                tracker=PersonTracker(),
                logic=self.logic,
                camera_id=cid,
                label=cam["label"],
            )

    def get_pipeline(self, camera_id: str = "cam1") -> VideoPipeline:
        if camera_id not in self.pipelines:
            raise KeyError(f"Unknown camera_id: {camera_id}")
        return self.pipelines[camera_id]

    def stop_all(self) -> None:
        for pipe in self.pipelines.values():
            pipe.stop()

    def refresh_all_annotations(self) -> None:
        for pipe in self.pipelines.values():
            pipe.refresh_paused_annotation()

    def auto_detect_tables(self, camera_id: str = "all") -> dict[str, Any]:
        if camera_id != "all":
            return self.get_pipeline(camera_id).auto_detect_tables()

        detections_by_cam: dict[str, list[dict[str, Any]]] = {}
        for cid, pipe in self.pipelines.items():
            with pipe._lock:
                has_active_source = pipe._has_real_frame or pipe.source is not None
            if not has_active_source and cid != "cam1":
                continue
            frames = pipe.sample_frames(count=3)
            if not frames:
                continue
            det_zones = self.detector.detect_table_zones(frames)
            if det_zones:
                detections_by_cam[cid] = det_zones

        if not detections_by_cam:
            return {
                "zones": self.logic.get_zones("cam1"),
                "detected_count": 0,
                "message": "No dining tables detected automatically across perspectives.",
            }

        floor_cfg = self.logic.merge_multi_camera_detections(detections_by_cam)
        self.refresh_all_annotations()
        total = len(floor_cfg["master_tables"])
        return {
            "zones": self.logic.get_zones("cam1"),
            "floor_config": floor_cfg,
            "detected_count": total,
            "message": f"Detected {total} canonical table(s) across {len(detections_by_cam)} perspective(s) with conflict-free global IDs.",
        }

    def get_full_state(self) -> dict[str, Any]:
        logic_state = self.logic.get_state()
        cam_runtimes = [pipe.get_camera_runtime() for pipe in self.pipelines.values()]
        primary = next(
            (c for c in cam_runtimes if c["stream_status"] == "running"),
            cam_runtimes[0],
        )
        total_fps = round(
            sum(c["fps"] for c in cam_runtimes if c["stream_status"] == "running"), 1
        )
        return {
            **logic_state,
            "stream_status": primary["stream_status"],
            "source_type": primary["source_type"],
            "source": primary["source"],
            "loop": primary["loop"],
            "fps": total_fps or primary["fps"],
            "frame_width": primary["frame_width"],
            "frame_height": primary["frame_height"],
            "cameras": cam_runtimes,
        }
