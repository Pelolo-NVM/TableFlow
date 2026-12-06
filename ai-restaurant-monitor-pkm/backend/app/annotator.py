"""OpenCV frame annotator for table polygons, bounding boxes, centroids, and HUD."""

from __future__ import annotations

from typing import Any
import cv2
import numpy as np


# BGR colors matching dashboard semantics
STATUS_COLORS_BGR: dict[str, tuple[int, int, int]] = {
    "AVAILABLE": (94, 197, 34),      # Emerald green
    "OCCUPIED": (68, 68, 239),       # Rose / red
    "NEEDS_CLEANING": (11, 158, 245) # Amber / yellow-orange
}

CUSTOMER_COLOR_BGR = (246, 130, 59)  # Blue/cyan
WAITER_COLOR_BGR = (247, 85, 168)    # Violet/magenta


def format_duration(seconds: float) -> str:
    """Format seconds as MmSSs (e.g., 1m05s) for HUD labels."""
    total = max(0, int(seconds))
    mins, secs = divmod(total, 60)
    hours, mins = divmod(mins, 60)
    if hours > 0:
        return f"{hours}h{mins:02d}m"
    return f"{mins}m{secs:02d}s"


class FrameAnnotator:
    """Draws normalized table zones, tracked persons, centroids, and a live HUD."""

    @staticmethod
    def annotate(
        frame: np.ndarray,
        render_data: dict[str, Any],
        fps: float = 0.0,
        device: str = "cpu",
        source_label: str = "",
    ) -> np.ndarray:
        """Return an annotated copy of the BGR frame."""
        canvas = frame.copy()
        h, w = canvas.shape[:2]
        overlay = canvas.copy()

        tables = render_data.get("tables", [])
        tracks = render_data.get("tracks", [])

        # 1. Semi-transparent polygon fills
        for tbl in tables:
            norm_pts = tbl.get("norm_points", [])
            if len(norm_pts) < 3:
                continue
            pts = np.array(
                [[int(pt[0] * w), int(pt[1] * h)] for pt in norm_pts],
                dtype=np.int32,
            )
            color = STATUS_COLORS_BGR.get(tbl["status"], (180, 180, 180))
            cv2.fillPoly(overlay, [pts], color)

        cv2.addWeighted(overlay, 0.22, canvas, 0.78, 0.0, dst=canvas)

        # 2. Crisp polygon borders and table labels
        for tbl in tables:
            norm_pts = tbl.get("norm_points", [])
            if len(norm_pts) < 3:
                continue
            pts = np.array(
                [[int(pt[0] * w), int(pt[1] * h)] for pt in norm_pts],
                dtype=np.int32,
            )
            color = STATUS_COLORS_BGR.get(tbl["status"], (180, 180, 180))
            cv2.polylines(canvas, [pts], isClosed=True, color=color, thickness=2, lineType=cv2.LINE_AA)

            cx = int(np.mean(pts[:, 0]))
            cy = int(np.min(pts[:, 1]))
            label = (
                f"{tbl['table_name']} | {tbl['status']} | "
                f"{format_duration(tbl['live_occupied_seconds'])} | "
                f"W:{tbl['waiter_visits']}"
            )
            (tw, th), _ = cv2.getTextSize(label, cv2.FONT_HERSHEY_SIMPLEX, 0.48, 1)
            lx = max(6, min(cx - tw // 2, w - tw - 12))
            ly = max(th + 10, cy - 6)
            cv2.rectangle(
                canvas,
                (lx - 4, ly - th - 6),
                (lx + tw + 6, ly + 4),
                (18, 22, 31),
                thickness=-1,
            )
            cv2.rectangle(
                canvas,
                (lx - 4, ly - th - 6),
                (lx + tw + 6, ly + 4),
                color,
                thickness=1,
            )
            cv2.putText(
                canvas,
                label,
                (lx, ly - 1),
                cv2.FONT_HERSHEY_SIMPLEX,
                0.48,
                (245, 247, 250),
                1,
                cv2.LINE_AA,
            )

        # 3. Tracked person bounding boxes & geometric centroids
        for trk in tracks:
            x1, y1, x2, y2 = [int(v) for v in trk["xyxy"]]
            cx, cy = [int(v) for v in trk["centroid_px"]]
            color = WAITER_COLOR_BGR if trk["is_waiter"] else CUSTOMER_COLOR_BGR

            cv2.rectangle(canvas, (x1, y1), (x2, y2), color, 2, cv2.LINE_AA)
            cv2.circle(canvas, (cx, cy), 4, (255, 255, 255), -1, cv2.LINE_AA)
            cv2.circle(canvas, (cx, cy), 3, color, -1, cv2.LINE_AA)

            tag = f"#{trk['track_id']} {trk['state_label']}"
            (tw, th), _ = cv2.getTextSize(tag, cv2.FONT_HERSHEY_SIMPLEX, 0.45, 1)
            ty = max(th + 6, y1 - 4)
            cv2.rectangle(canvas, (x1, ty - th - 4), (x1 + tw + 8, ty + 3), color, -1)
            cv2.putText(
                canvas,
                tag,
                (x1 + 4, ty - 1),
                cv2.FONT_HERSHEY_SIMPLEX,
                0.45,
                (255, 255, 255),
                1,
                cv2.LINE_AA,
            )

        # 4. Top-left minimal HUD bar
        occ = sum(1 for t in tables if t["status"] == "OCCUPIED")
        dirty = sum(1 for t in tables if t["status"] == "NEEDS_CLEANING")
        avail = sum(1 for t in tables if t["status"] == "AVAILABLE")
        hud_text = (
            f"FPS: {fps:4.1f} | {device.upper()} | "
            f"Avail:{avail} Occ:{occ} Dirty:{dirty}"
        )
        if source_label:
            hud_text += f" | {source_label}"
        (hw, hh), _ = cv2.getTextSize(hud_text, cv2.FONT_HERSHEY_SIMPLEX, 0.52, 1)
        cv2.rectangle(canvas, (10, 10), (22 + hw, 24 + hh), (15, 19, 28), -1)
        cv2.putText(
            canvas,
            hud_text,
            (16, 18 + hh),
            cv2.FONT_HERSHEY_SIMPLEX,
            0.52,
            (235, 240, 248),
            1,
            cv2.LINE_AA,
        )

        return canvas
