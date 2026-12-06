"""Thread-safe background video/RTSP worker pipeline."""

from __future__ import annotations

import threading
import time
from pathlib import Path
from typing import Any

import cv2
import numpy as np
import supervision as sv

from .annotator import FrameAnnotator
from .config import PROCESS_EVERY_N_FRAMES, VIDEOS_DIR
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


def _encode_jpeg(frame: np.ndarray, quality: int = 82) -> bytes:
    ok, buf = cv2.imencode(".jpg", frame, [cv2.IMWRITE_JPEG_QUALITY, quality])
    if not ok:
        return b""
    return buf.tobytes()


class VideoPipeline:
    """Background worker managing OpenCV capture, YOLO+ByteTrack, logic, and MJPEG frames."""

    def __init__(
        self,
        detector: PersonDetector,
        tracker: PersonTracker,
        logic: RestaurantLogic,
    ) -> None:
        self.detector = detector
        self.tracker = tracker
        self.logic = logic

        self._lock = threading.RLock()
        self._stop_event = threading.Event()
        self._worker_thread: threading.Thread | None = None

        self.status: str = "stopped"  # running | paused | stopped | error
        self.source_type: str | None = None
        self.source: str | None = None
        self._resolved_source: str | None = None
        self.loop: bool = True
        self.error_message: str = ""

        self.fps: float = 0.0
        self.frame_width: int = 1280
        self.frame_height: int = 720

        placeholder = _build_placeholder_frame(
            "No Video Source Active",
            "Select a sample .mp4 from backend/videos/ or enter an RTSP URL in the dashboard.",
        )
        self._has_real_frame: bool = False
        self._latest_raw_frame: np.ndarray = placeholder.copy()
        self._latest_raw_jpeg: bytes = _encode_jpeg(placeholder)
        self._latest_annotated_jpeg: bytes = self._latest_raw_jpeg
        self._last_tracked: sv.Detections = sv.Detections.empty()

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

    def _sample_frames_from_video(self, video_path: Path, count: int = 3) -> list[np.ndarray]:
        cap = cv2.VideoCapture(str(video_path))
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
        return frames

    def auto_detect_tables(self) -> dict[str, Any]:
        """Run automatic table detection on active frame or first local video."""
        with self._lock:
            frames: list[np.ndarray] = []
            if self._has_real_frame and self._latest_raw_frame is not None:
                frames.append(self._latest_raw_frame.copy())

            target_video: Path | None = None
            if self.source_type == "file" and self._resolved_source:
                p = Path(self._resolved_source)
                if p.exists():
                    target_video = p
            if target_video is None:
                target_video = self._find_first_local_video()

            if target_video is not None:
                sampled = self._sample_frames_from_video(target_video, count=3)
                if sampled:
                    if not self._has_real_frame:
                        first = sampled[0]
                        self._latest_raw_frame = first.copy()
                        self._latest_raw_jpeg = _encode_jpeg(first, quality=85)
                        self._has_real_frame = True
                        self.frame_height, self.frame_width = first.shape[:2]
                    frames.extend(sampled)

        if not frames:
            return {
                "zones": self.logic.get_zones(),
                "detected_count": 0,
                "message": "No active frame or video found in backend/videos/ for auto-detection.",
            }

        detected = self.detector.detect_table_zones(frames)
        if not detected:
            return {
                "zones": self.logic.get_zones(),
                "detected_count": 0,
                "message": "No dining tables or chair groups detected automatically. Please draw table zones manually.",
            }

        saved = self.logic.save_zones_to_disk(detected)
        self.refresh_paused_annotation()
        return {
            "zones": saved,
            "detected_count": len(saved),
            "message": f"Automatically detected {len(saved)} table zone(s) and applied to CV logic.",
        }

    def start_source(
        self,
        source_type: str,
        source: str | None,
        loop: bool = True,
    ) -> dict[str, Any]:
        """Stop any existing worker and start processing a new file or RTSP source."""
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
            self._last_tracked = sv.Detections.empty()
            self.tracker.reset()
            self._stop_event.clear()

            # Auto-detect tables on first start if zones.json is empty
            if len(self.logic.tables) == 0 and source_type == "file":
                sampled = self._sample_frames_from_video(Path(resolved), count=3)
                if sampled:
                    detected = self.detector.detect_table_zones(sampled)
                    if detected:
                        self.logic.save_zones_to_disk(detected)

            self._worker_thread = threading.Thread(
                target=self._run_loop,
                args=(resolved, source_type, display_name),
                name="VideoPipelineWorker",
                daemon=True,
            )
            self._worker_thread.start()

        return {
            "ok": True,
            "status": "running",
            "source_type": source_type,
            "source": display_name,
            "loop": self.loop,
            "message": f"Started {source_type} stream: {display_name}",
        }

    def pause(self) -> dict[str, Any]:
        with self._lock:
            if self.status == "running":
                self.status = "paused"
                msg = "Pipeline paused."
            else:
                msg = f"Pipeline is {self.status}."
            return {
                "ok": True,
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
                msg = "Pipeline resumed."
            else:
                msg = f"Pipeline is {self.status}."
            return {
                "ok": True,
                "status": self.status,
                "source_type": self.source_type,
                "source": self.source,
                "loop": self.loop,
                "message": msg,
            }

    def stop(self) -> dict[str, Any]:
        """Stop the active worker thread and finalize all open occupancy sessions."""
        self._stop_event.set()
        thread = self._worker_thread
        if thread is not None and thread.is_alive():
            thread.join(timeout=4.0)

        self.logic.finalize()
        self.tracker.reset()

        with self._lock:
            self._worker_thread = None
            self.status = "stopped"
            self.fps = 0.0
            self._last_tracked = sv.Detections.empty()
            self._has_real_frame = False
            placeholder = _build_placeholder_frame(
                "Stream Stopped",
                "Press Start in Live Monitor to begin monitoring.",
            )
            self._latest_raw_frame = placeholder.copy()
            self._latest_raw_jpeg = _encode_jpeg(placeholder)
            self._latest_annotated_jpeg = self._latest_raw_jpeg

        return {
            "ok": True,
            "status": "stopped",
            "source_type": self.source_type,
            "source": self.source,
            "loop": self.loop,
            "message": "Pipeline stopped and active sessions finalized.",
        }

    def refresh_paused_annotation(self) -> None:
        """Re-render latest frame with updated zones if pipeline is paused/stopped."""
        with self._lock:
            if not self._has_real_frame:
                return
            frame = self._latest_raw_frame.copy()
            render_data = self.logic.get_render_snapshot()
            annotated = FrameAnnotator.annotate(
                frame=frame,
                render_data=render_data,
                fps=self.fps,
                device=self.detector.device,
                source_label=self.source or "",
            )
            self._latest_annotated_jpeg = _encode_jpeg(annotated)

    def _open_capture(self, resolved_source: str, source_type: str) -> cv2.VideoCapture:
        cap = cv2.VideoCapture(resolved_source)
        if source_type == "rtsp":
            cap.set(cv2.CAP_PROP_BUFFERSIZE, 1)
        return cap

    def _run_loop(self, resolved_source: str, source_type: str, display_name: str) -> None:
        cap = self._open_capture(resolved_source, source_type)
        if not cap.isOpened():
            with self._lock:
                self.status = "error"
                self.error_message = f"Failed to open video source: {display_name}"
                err_frame = _build_placeholder_frame(
                    "Unable to Open Video Source",
                    display_name,
                )
                self._latest_raw_frame = err_frame.copy()
                self._latest_raw_jpeg = _encode_jpeg(err_frame)
                self._latest_annotated_jpeg = self._latest_raw_jpeg
            return

        source_fps = cap.get(cv2.CAP_PROP_FPS)
        eff_fps = source_fps if source_fps and 1.0 <= source_fps <= 120.0 else 25.0
        target_frame_interval = 1.0 / eff_fps

        # Anchor monotonic video clock to epoch time so file playback timing matches real video seconds
        session_epoch = time.time()
        video_elapsed = 0.0
        frame_index = 0
        ema_fps = 0.0
        last_tick = time.perf_counter()

        try:
            while not self._stop_event.is_set():
                with self._lock:
                    paused = self.status == "paused"

                if paused:
                    time.sleep(0.05)
                    last_tick = time.perf_counter()
                    continue

                loop_start = time.perf_counter()
                ok, frame = cap.read()

                if not ok or frame is None:
                    if source_type == "file" and self.loop:
                        cap.set(cv2.CAP_PROP_POS_FRAMES, 0)
                        self.tracker.reset()
                        self._last_tracked = sv.Detections.empty()
                        frame_index = 0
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
                        self.logic.finalize(now_ts=session_epoch + video_elapsed)
                        with self._lock:
                            self.status = "stopped"
                        break

                h, w = frame.shape[:2]

                # Auto-detect tables on first RTSP frame if zones are still empty
                if frame_index == 0 and len(self.logic.tables) == 0:
                    detected = self.detector.detect_table_zones([frame])
                    if detected:
                        self.logic.save_zones_to_disk(detected)

                if frame_index % PROCESS_EVERY_N_FRAMES == 0:
                    detections = self.detector.detect(frame)
                    tracked = self.tracker.update(detections)
                    self._last_tracked = tracked
                else:
                    tracked = self._last_tracked

                tracked_persons: list[TrackedPerson] = PersonTracker.extract_tracked_persons(
                    tracked=tracked,
                    frame_width=w,
                    frame_height=h,
                )

                current_ts = (
                    (session_epoch + video_elapsed)
                    if source_type == "file"
                    else time.time()
                )
                video_elapsed += target_frame_interval

                # ALWAYS call logic.update() even when tracked_persons is empty (Section 5C)
                self.logic.update(
                    tracked_persons,
                    frame_width=w,
                    frame_height=h,
                    now_ts=current_ts,
                )

                now_perf = time.perf_counter()
                dt = max(1e-4, now_perf - last_tick)
                last_tick = now_perf
                inst_fps = 1.0 / dt
                ema_fps = inst_fps if ema_fps == 0.0 else (0.85 * ema_fps + 0.15 * inst_fps)

                render_data = self.logic.get_render_snapshot(now_ts=current_ts)
                annotated = FrameAnnotator.annotate(
                    frame=frame,
                    render_data=render_data,
                    fps=ema_fps,
                    device=self.detector.device,
                    source_label=display_name,
                )

                raw_jpeg = _encode_jpeg(frame, quality=85)
                ann_jpeg = _encode_jpeg(annotated, quality=80)

                with self._lock:
                    self.frame_width = w
                    self.frame_height = h
                    self.fps = round(ema_fps, 1)
                    self._has_real_frame = True
                    self._latest_raw_frame = frame
                    if raw_jpeg:
                        self._latest_raw_jpeg = raw_jpeg
                    if ann_jpeg:
                        self._latest_annotated_jpeg = ann_jpeg

                frame_index += 1

                if source_type == "file":
                    elapsed = time.perf_counter() - loop_start
                    sleep_for = target_frame_interval - elapsed
                    if sleep_for > 0.001:
                        time.sleep(sleep_for)
        finally:
            cap.release()

    def get_annotated_jpeg(self) -> bytes:
        with self._lock:
            return self._latest_annotated_jpeg

    def get_raw_jpeg(self) -> bytes:
        with self._lock:
            if not self._has_real_frame:
                first_video = self._find_first_local_video()
                if first_video is not None:
                    sampled = self._sample_frames_from_video(first_video, count=1)
                    if sampled:
                        frame = sampled[0]
                        self._latest_raw_frame = frame.copy()
                        self._latest_raw_jpeg = _encode_jpeg(frame, quality=85)
                        self._has_real_frame = True
                        self.frame_height, self.frame_width = frame.shape[:2]
            return self._latest_raw_jpeg

    def get_full_state(self) -> dict[str, Any]:
        logic_state = self.logic.get_state()
        with self._lock:
            return {
                **logic_state,
                "stream_status": self.status,
                "source_type": self.source_type,
                "source": self.source,
                "loop": self.loop,
                "fps": self.fps,
                "frame_width": self.frame_width,
                "frame_height": self.frame_height,
            }
