"""YOLO person detector (FP16 CUDA) and overlap-free table zone suggestion."""

from __future__ import annotations

import math
import threading
from typing import Any

import numpy as np
import supervision as sv

from .config import (
    CHAIR_CLASS_ID,
    DEFAULT_MODEL_NAME,
    DETECTION_CONFIDENCE,
    DETECTION_IMGSZ_CPU,
    DETECTION_IMGSZ_GPU,
    DETECTION_IOU,
    DEVICE_PREFERENCE,
    PERSON_CLASS_ID,
    TABLE_CLASS_ID,
    resolve_device,
)
from .geometry import suggest_table_outlines
from ultralytics import YOLO


def _box_iou(
    a: tuple[float, float, float, float],
    b: tuple[float, float, float, float],
) -> float:
    ix1 = max(a[0], b[0])
    iy1 = max(a[1], b[1])
    ix2 = min(a[2], b[2])
    iy2 = min(a[3], b[3])
    iw = max(0.0, ix2 - ix1)
    ih = max(0.0, iy2 - iy1)
    inter = iw * ih
    if inter <= 0.0:
        return 0.0
    area_a = max(1e-9, (a[2] - a[0]) * (a[3] - a[1]))
    area_b = max(1e-9, (b[2] - b[0]) * (b[3] - b[1]))
    return inter / (area_a + area_b - inter)


class PersonDetector:
    """Wrapper around Ultralytics YOLO with GPU FP16 acceleration and table discovery."""

    def __init__(
        self,
        model_name: str | None = None,
        device_preference: str = DEVICE_PREFERENCE,
        confidence: float = DETECTION_CONFIDENCE,
        iou: float = DETECTION_IOU,
    ) -> None:
        self.device = resolve_device(device_preference)
        self.model_name = model_name or DEFAULT_MODEL_NAME
        self.confidence = confidence
        self.iou = iou
        self._precision: dict[str, Any] = {"quantize": 16} if self.device == "cuda" else {}
        self.imgsz = DETECTION_IMGSZ_GPU if self.device == "cuda" else DETECTION_IMGSZ_CPU
        self._infer_lock = threading.Lock()
        self.model = YOLO(self.model_name)

        # Warm up model once on init at real 16:9 HD shape so first live frame doesn't stall
        dummy = np.zeros((720, 1280, 3), dtype=np.uint8)
        self.detect(dummy)

    def detect(self, frame: np.ndarray) -> sv.Detections:
        """Run person-only detection on a BGR frame and return sv.Detections."""
        if frame is None or frame.size == 0:
            return sv.Detections.empty()

        with self._infer_lock:
            results = self.model.predict(
                source=frame,
                conf=self.confidence,
                iou=self.iou,
                imgsz=self.imgsz,
                classes=[PERSON_CLASS_ID],
                device=self.device,
                verbose=False,
                **self._precision,
            )
        if not results:
            return sv.Detections.empty()

        detections = sv.Detections.from_ultralytics(results[0])
        if len(detections) == 0:
            return sv.Detections.empty()

        if detections.class_id is not None:
            detections = detections[detections.class_id == PERSON_CLASS_ID]

        if len(detections) == 0:
            return sv.Detections.empty()

        return detections

    def detect_people_points(self, frame: np.ndarray) -> list[list[float]]:
        """Return normalized [[x, y], ...] geometric centroids of detected people in a frame."""
        dets = self.detect(frame)
        if len(dets) == 0:
            return []
        h, w = frame.shape[:2]
        if w <= 0 or h <= 0:
            return []
        points: list[list[float]] = []
        for box in dets.xyxy:
            cx = ((float(box[0]) + float(box[2])) / 2.0) / w
            cy = ((float(box[1]) + float(box[3])) / 2.0) / h
            points.append(
                [
                    round(min(max(cx, 0.0), 1.0), 6),
                    round(min(max(cy, 0.0), 1.0), 6),
                ]
            )
        return points

    def detect_table_zones(self, frames: list[np.ndarray]) -> list[dict[str, Any]]:
        """Infer non-overlapping normalized table polygons using tables, chairs, and people."""
        valid_frames = [f for f in frames if f is not None and f.size > 0]
        if not valid_frames:
            return []

        ref_h, ref_w = valid_frames[0].shape[:2]
        if ref_w <= 0 or ref_h <= 0:
            return []

        table_boxes_px: list[list[float]] = []
        table_scores: list[float] = []
        chair_boxes_px: list[list[float]] = []
        people_points_px: list[list[float]] = []

        for frame in valid_frames:
            h, w = frame.shape[:2]
            if w <= 0 or h <= 0:
                continue
            sx, sy = ref_w / w, ref_h / h

            with self._infer_lock:
                res = self.model.predict(
                    source=frame,
                    conf=0.10,
                    iou=0.50,
                    imgsz=max(self.imgsz, 960),
                    classes=[PERSON_CLASS_ID, CHAIR_CLASS_ID, TABLE_CLASS_ID],
                    device=self.device,
                    verbose=False,
                    **self._precision,
                )
            if not res or res[0].boxes is None:
                continue

            for box in res[0].boxes:
                cls_id = int(box.cls[0])
                conf = float(box.conf[0])
                x1, y1, x2, y2 = [float(v) for v in box.xyxy[0].tolist()]
                nx1, ny1, nx2, ny2 = x1 / w, y1 / h, x2 / w, y2 / h
                area = (nx2 - nx1) * (ny2 - ny1)

                if cls_id == TABLE_CLASS_ID and conf >= 0.10 and 0.002 <= area <= 0.14:
                    table_boxes_px.append([x1 * sx, y1 * sy, x2 * sx, y2 * sy])
                    table_scores.append(conf)
                elif cls_id == CHAIR_CLASS_ID and conf >= 0.18 and 0.0008 <= area <= 0.12:
                    chair_boxes_px.append([x1 * sx, y1 * sy, x2 * sx, y2 * sy])
                elif cls_id == PERSON_CLASS_ID and conf >= self.confidence:
                    people_points_px.append(
                        [((x1 + x2) / 2.0) * sx, ((y1 + y2) / 2.0) * sy]
                    )

        # 1. Grow detected tables to cover nearby chairs & seated people, and separate overlaps
        outlines_px = suggest_table_outlines(
            table_boxes=np.array(table_boxes_px, dtype=float)
            if table_boxes_px
            else np.empty((0, 4)),
            table_scores=np.array(table_scores, dtype=float)
            if table_scores
            else np.empty((0,)),
            chair_boxes=np.array(chair_boxes_px, dtype=float)
            if chair_boxes_px
            else np.empty((0, 4)),
            people_points=np.array(people_points_px, dtype=float)
            if people_points_px
            else np.empty((0, 2)),
            frame_size=(ref_w, ref_h),
        )

        merged_norm: list[tuple[float, float, float, float]] = []
        for poly in outlines_px:
            xs = [pt[0] / ref_w for pt in poly]
            ys = [pt[1] / ref_h for pt in poly]
            merged_norm.append(
                (
                    max(0.01, min(xs)),
                    max(0.01, min(ys)),
                    min(0.99, max(xs)),
                    min(0.99, max(ys)),
                )
            )

        # 2. Cluster uncovered chairs into additional table zones if dining_table was missed
        uncovered_chairs: list[tuple[float, float, float, float]] = []
        for cx1, cy1, cx2, cy2 in chair_boxes_px:
            nx1, ny1, nx2, ny2 = cx1 / ref_w, cy1 / ref_h, cx2 / ref_w, cy2 / ref_h
            ccx, ccy = (nx1 + nx2) / 2.0, (ny1 + ny2) / 2.0
            if not any(
                ex[0] <= ccx <= ex[2] and ex[1] <= ccy <= ex[3]
                for ex in merged_norm
            ):
                uncovered_chairs.append((nx1, ny1, nx2, ny2))

        visited = [False] * len(uncovered_chairs)
        for i in range(len(uncovered_chairs)):
            if visited[i]:
                continue
            queue = [i]
            visited[i] = True
            cluster = [i]
            while queue:
                curr = queue.pop()
                cx1 = (uncovered_chairs[curr][0] + uncovered_chairs[curr][2]) / 2.0
                cy1 = (uncovered_chairs[curr][1] + uncovered_chairs[curr][3]) / 2.0
                for j in range(len(uncovered_chairs)):
                    if visited[j]:
                        continue
                    cx2 = (uncovered_chairs[j][0] + uncovered_chairs[j][2]) / 2.0
                    cy2 = (uncovered_chairs[j][1] + uncovered_chairs[j][3]) / 2.0
                    if math.hypot(cx1 - cx2, cy1 - cy2) <= 0.13:
                        visited[j] = True
                        queue.append(j)
                        cluster.append(j)

            if len(cluster) >= 2:
                xs1 = [uncovered_chairs[k][0] for k in cluster]
                ys1 = [uncovered_chairs[k][1] for k in cluster]
                xs2 = [uncovered_chairs[k][2] for k in cluster]
                ys2 = [uncovered_chairs[k][3] for k in cluster]
                candidate = (
                    max(0.01, min(xs1) - 0.02),
                    max(0.01, min(ys1) - 0.02),
                    min(0.99, max(xs2) + 0.02),
                    min(0.99, max(ys2) + 0.02),
                )
                area = (candidate[2] - candidate[0]) * (candidate[3] - candidate[1])
                if area <= 0.20 and all(
                    _box_iou(candidate, ex) < 0.25 for ex in merged_norm
                ):
                    merged_norm.append(candidate)

        merged_norm.sort(
            key=lambda b: (round(((b[1] + b[3]) / 2.0) * 4) / 4.0, (b[0] + b[2]) / 2.0)
        )

        zones: list[dict[str, Any]] = []
        for idx, (x1, y1, x2, y2) in enumerate(merged_norm, start=1):
            zones.append(
                {
                    "id": f"T{idx}",
                    "name": f"Table {idx}",
                    "kind": "table",
                    "capacity": 4,
                    "points": [
                        [round(x1, 6), round(y1, 6)],
                        [round(x2, 6), round(y1, 6)],
                        [round(x2, 6), round(y2, 6)],
                        [round(x1, 6), round(y2, 6)],
                    ],
                }
            )
        return zones
