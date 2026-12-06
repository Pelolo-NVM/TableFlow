"""ByteTrack wrapper and geometric centroid utilities."""

from __future__ import annotations

from dataclasses import dataclass
import numpy as np
import supervision as sv

from .config import (
    MINIMUM_MATCHING_THRESHOLD,
    TRACK_ACTIVATION_THRESH,
    TRACK_BUFFER,
    TRACK_FRAME_RATE,
)


@dataclass(slots=True)
class TrackedPerson:
    """Normalized representation of a tracked person for downstream logic and HUD."""

    track_id: int
    xyxy: tuple[float, float, float, float]
    confidence: float
    centroid_px: tuple[float, float]
    centroid_norm: tuple[float, float]


def compute_centroid(xyxy: np.ndarray | tuple[float, float, float, float]) -> tuple[float, float]:
    """Compute geometric center ((x1+x2)/2, (y1+y2)/2) of a bounding box."""
    x1, y1, x2, y2 = float(xyxy[0]), float(xyxy[1]), float(xyxy[2]), float(xyxy[3])
    return ((x1 + x2) / 2.0, (y1 + y2) / 2.0)


class PersonTracker:
    """Wrapper around supervision==0.25.1 sv.ByteTrack with occlusion-tuned defaults."""

    def __init__(
        self,
        track_activation_threshold: float = TRACK_ACTIVATION_THRESH,
        lost_track_buffer: int = TRACK_BUFFER,
        minimum_matching_threshold: float = MINIMUM_MATCHING_THRESHOLD,
        frame_rate: int = TRACK_FRAME_RATE,
    ) -> None:
        self._track_activation_threshold = track_activation_threshold
        self._lost_track_buffer = lost_track_buffer
        self._minimum_matching_threshold = minimum_matching_threshold
        self._frame_rate = frame_rate
        self.tracker = self._create_tracker()

    def _create_tracker(self) -> sv.ByteTrack:
        return sv.ByteTrack(
            track_activation_threshold=self._track_activation_threshold,
            lost_track_buffer=self._lost_track_buffer,
            minimum_matching_threshold=self._minimum_matching_threshold,
            frame_rate=self._frame_rate,
        )

    def reset(self) -> None:
        """Reset ByteTrack internal state when switching video sources."""
        if hasattr(self.tracker, "reset"):
            self.tracker.reset()
        else:
            self.tracker = self._create_tracker()

    def update(self, detections: sv.Detections) -> sv.Detections:
        """Update tracker with current frame detections (including empty detections)."""
        return self.tracker.update_with_detections(detections)

    @staticmethod
    def extract_tracked_persons(
        tracked: sv.Detections,
        frame_width: int,
        frame_height: int,
    ) -> list[TrackedPerson]:
        """Convert sv.Detections into TrackedPerson instances with geometric centroids."""
        if tracked is None or len(tracked) == 0 or tracked.tracker_id is None:
            return []

        w = max(1, int(frame_width))
        h = max(1, int(frame_height))
        persons: list[TrackedPerson] = []

        for idx in range(len(tracked)):
            tid = tracked.tracker_id[idx]
            if tid is None:
                continue
            box = tracked.xyxy[idx]
            cx, cy = compute_centroid(box)
            conf = (
                float(tracked.confidence[idx])
                if tracked.confidence is not None
                else 0.0
            )
            persons.append(
                TrackedPerson(
                    track_id=int(tid),
                    xyxy=(float(box[0]), float(box[1]), float(box[2]), float(box[3])),
                    confidence=conf,
                    centroid_px=(cx, cy),
                    centroid_norm=(
                        min(max(cx / w, 0.0), 1.0),
                        min(max(cy / h, 0.0), 1.0),
                    ),
                )
            )
        return persons
