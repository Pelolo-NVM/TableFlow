"""YOLO person detector and automatic restaurant table zone detector."""

from __future__ import annotations

import math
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
from ultralytics import YOLO


def _box_iou(a: tuple[float, float, float, float], b: tuple[float, float, float, float]) -> float:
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
    """Wrapper around Ultralytics YOLO for person detection and table zone discovery."""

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
        self.imgsz = DETECTION_IMGSZ_GPU if self.device == "cuda" else DETECTION_IMGSZ_CPU
        self.model = YOLO(self.model_name)

    def detect(self, frame: np.ndarray) -> sv.Detections:
        """Run person-only detection on a BGR frame and return sv.Detections."""
        if frame is None or frame.size == 0:
            return sv.Detections.empty()

        results = self.model.predict(
            source=frame,
            conf=self.confidence,
            iou=self.iou,
            imgsz=self.imgsz,
            classes=[PERSON_CLASS_ID],
            device=self.device,
            verbose=False,
        )
        if not results:
            return sv.Detections.empty()

        detections = sv.Detections.from_ultralytics(results[0])
        if len(detections) == 0:
            return sv.Detections.empty()

        if detections.class_id is not None:
            person_mask = detections.class_id == PERSON_CLASS_ID
            detections = detections[person_mask]

        if len(detections) == 0:
            return sv.Detections.empty()

        return detections

    def detect_table_zones(self, frames: list[np.ndarray]) -> list[dict[str, Any]]:
        """Automatically infer normalized table polygons using dining tables & chair clusters."""
        valid_frames = [f for f in frames if f is not None and f.size > 0]
        if not valid_frames:
            return []

        raw_tables: list[tuple[float, float, float, float, float]] = []
        raw_chairs: list[tuple[float, float, float, float]] = []

        for frame in valid_frames:
            h, w = frame.shape[:2]
            if w <= 0 or h <= 0:
                continue

            res_t = self.model.predict(
                source=frame,
                conf=0.10,
                iou=0.45,
                imgsz=max(self.imgsz, 960),
                classes=[TABLE_CLASS_ID],
                device=self.device,
                verbose=False,
            )
            if res_t and res_t[0].boxes is not None:
                for box in res_t[0].boxes:
                    x1, y1, x2, y2 = [float(v) for v in box.xyxy[0].tolist()]
                    conf = float(box.conf[0])
                    nx1, ny1, nx2, ny2 = x1 / w, y1 / h, x2 / w, y2 / h
                    area = (nx2 - nx1) * (ny2 - ny1)
                    if 0.002 <= area <= 0.14:
                        raw_tables.append((nx1, ny1, nx2, ny2, conf))

            res_c = self.model.predict(
                source=frame,
                conf=0.16,
                iou=0.45,
                imgsz=max(self.imgsz, 960),
                classes=[CHAIR_CLASS_ID],
                device=self.device,
                verbose=False,
            )
            if res_c and res_c[0].boxes is not None:
                for box in res_c[0].boxes:
                    x1, y1, x2, y2 = [float(v) for v in box.xyxy[0].tolist()]
                    nx1, ny1, nx2, ny2 = x1 / w, y1 / h, x2 / w, y2 / h
                    area = (nx2 - nx1) * (ny2 - ny1)
                    if 0.0008 <= area <= 0.12:
                        raw_chairs.append((nx1, ny1, nx2, ny2))

        # 1. Deduplicate direct dining-table boxes (sorted by confidence desc)
        raw_tables.sort(key=lambda item: item[4], reverse=True)
        merged_boxes: list[tuple[float, float, float, float]] = []
        for x1, y1, x2, y2, _conf in raw_tables:
            # Expand tabletop box outward to include surrounding seating chairs
            bw = x2 - x1
            bh = y2 - y1
            padded = (
                max(0.01, x1 - 0.24 * bw),
                max(0.01, y1 - 0.20 * bh),
                min(0.99, x2 + 0.24 * bw),
                min(0.99, y2 + 0.20 * bh),
            )
            if all(_box_iou(padded, existing) < 0.25 for existing in merged_boxes):
                merged_boxes.append(padded)

        # 2. Cluster uncovered chairs into additional table zones
        uncovered_chairs: list[tuple[float, float, float, float]] = []
        for cbox in raw_chairs:
            ccx = (cbox[0] + cbox[2]) / 2.0
            ccy = (cbox[1] + cbox[3]) / 2.0
            inside_existing = any(
                ex[0] <= ccx <= ex[2] and ex[1] <= ccy <= ex[3]
                for ex in merged_boxes
            )
            if not inside_existing:
                uncovered_chairs.append(cbox)

        # Connected-components clustering on uncovered chairs within normalized radius
        visited = [False] * len(uncovered_chairs)
        for i in range(len(uncovered_chairs)):
            if visited[i]:
                continue
            queue = [i]
            visited[i] = True
            cluster_indices = [i]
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
                        cluster_indices.append(j)

            # A cluster of >= 2 chairs indicates a table seating group
            if len(cluster_indices) >= 2:
                xs1 = [uncovered_chairs[k][0] for k in cluster_indices]
                ys1 = [uncovered_chairs[k][1] for k in cluster_indices]
                xs2 = [uncovered_chairs[k][2] for k in cluster_indices]
                ys2 = [uncovered_chairs[k][3] for k in cluster_indices]
                bx1 = max(0.01, min(xs1) - 0.025)
                by1 = max(0.01, min(ys1) - 0.025)
                bx2 = min(0.99, max(xs2) + 0.025)
                by2 = min(0.99, max(ys2) + 0.025)
                candidate = (bx1, by1, bx2, by2)
                area = (bx2 - bx1) * (by2 - by1)
                if area <= 0.25 and all(
                    _box_iou(candidate, existing) < 0.35 for existing in merged_boxes
                ):
                    merged_boxes.append(candidate)

        # Sort detected tables cleanly: top-to-bottom bands, then left-to-right
        merged_boxes.sort(key=lambda b: (round(((b[1] + b[3]) / 2.0) * 4) / 4.0, (b[0] + b[2]) / 2.0))

        zones: list[dict[str, Any]] = []
        for idx, (x1, y1, x2, y2) in enumerate(merged_boxes, start=1):
            zones.append(
                {
                    "id": f"T{idx}",
                    "name": f"Table {idx}",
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
