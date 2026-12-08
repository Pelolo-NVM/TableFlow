"""OpenCV frame annotator for table polygons, service zones, tracks, and HUD."""

from __future__ import annotations

from typing import Any
import cv2
import numpy as np


STATUS_COLORS_BGR: dict[str, tuple[int, int, int]] = {
    "AVAILABLE": (94, 197, 34),       # Emerald green
    "OCCUPIED": (68, 68, 239),        # Rose / red
    "NEEDS_CLEANING": (11, 158, 245), # Amber / yellow-orange
    "SERVICE": (212, 182, 6),         # Cyan-teal for bar/service zone
}

ROLE_COLORS_BGR: dict[str, tuple[int, int, int]] = {
    "customer": (246, 130, 59),   # Blue
    "waiter": (247, 85, 168),     # Violet-magenta
    "observing": (148, 163, 184), # Neutral slate
}


def format_duration(seconds: float) -> str:
    """Format seconds as MmSSs (e.g., 1m05s) for HUD labels."""
    total = max(0, int(seconds))
    mins, secs = divmod(total, 60)
    hours, mins = divmod(mins, 60)
    if hours > 0:
        return f"{hours}h{mins:02d}m"
    return f"{mins}m{secs:02d}s"


class FrameAnnotator:
    """Draws normalized table zones, service zones, tracked persons, and a live HUD."""

    @staticmethod
    def annotate(
        frame: np.ndarray,
        render_data: dict[str, Any],
        fps: float = 0.0,
        device: str = "cpu",
        source_label: str = "",
    ) -> np.ndarray:
        """Return an annotated BGR frame."""
        canvas = frame.copy()
        h, w = canvas.shape[:2]

        tables = render_data.get("tables", [])
        tracks = render_data.get("tracks", [])

        if tables:
            poly_items: list[tuple[np.ndarray, tuple[int, int, int]]] = []
            for tbl in tables:
                norm_pts = tbl.get("norm_points", [])
                if len(norm_pts) < 3:
                    continue
                pts = np.array(
                    [[int(pt[0] * w), int(pt[1] * h)] for pt in norm_pts],
                    dtype=np.int32,
                )
                kind = tbl.get("kind", "table")
                color = (
                    STATUS_COLORS_BGR["SERVICE"]
                    if kind == "service"
                    else STATUS_COLORS_BGR.get(tbl["status"], (180, 180, 180))
                )
                poly_items.append((pts, color))

            if poly_items:
                all_pts = np.vstack([p for p, _ in poly_items])
                rx1 = max(0, int(np.min(all_pts[:, 0])))
                ry1 = max(0, int(np.min(all_pts[:, 1])))
                rx2 = min(w, int(np.max(all_pts[:, 0])) + 1)
                ry2 = min(h, int(np.max(all_pts[:, 1])) + 1)
                if rx2 > rx1 and ry2 > ry1:
                    roi = canvas[ry1:ry2, rx1:rx2]
                    overlay_roi = roi.copy()
                    offset = np.array([rx1, ry1], dtype=np.int32)
                    for pts, color in poly_items:
                        cv2.fillPoly(overlay_roi, [pts - offset], color)
                    cv2.addWeighted(overlay_roi, 0.20, roi, 0.80, 0.0, dst=roi)

            for tbl in tables:
                norm_pts = tbl.get("norm_points", [])
                if len(norm_pts) < 3:
                    continue
                pts = np.array(
                    [[int(pt[0] * w), int(pt[1] * h)] for pt in norm_pts],
                    dtype=np.int32,
                )
                kind = tbl.get("kind", "table")
                color = (
                    STATUS_COLORS_BGR["SERVICE"]
                    if kind == "service"
                    else STATUS_COLORS_BGR.get(tbl["status"], (180, 180, 180))
                )
                cv2.polylines(
                    canvas, [pts], isClosed=True, color=color, thickness=2, lineType=cv2.LINE_AA
                )

                cx = int(np.mean(pts[:, 0]))
                cy = int(np.min(pts[:, 1]))
                if kind == "service":
                    label = f"{tbl['table_name']} | SERVICE AREA"
                else:
                    label = (
                        f"{tbl['table_name']} | {tbl['status']} | "
                        f"{format_duration(tbl['live_occupied_seconds'])} | "
                        f"W:{tbl['waiter_visits']}"
                    )
                (tw, th), _ = cv2.getTextSize(label, cv2.FONT_HERSHEY_SIMPLEX, 0.46, 1)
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
                    0.46,
                    (245, 247, 250),
                    1,
                    cv2.LINE_AA,
                )

        for trk in tracks:
            x1, y1, x2, y2 = [int(v) for v in trk["xyxy"]]
            cx, cy = [int(v) for v in trk["centroid_px"]]
            role = trk.get("role") or ("waiter" if trk.get("is_waiter") else "customer")
            color = ROLE_COLORS_BGR.get(role, ROLE_COLORS_BGR["customer"])

            cv2.rectangle(canvas, (x1, y1), (x2, y2), color, 2, cv2.LINE_AA)
            cv2.circle(canvas, (cx, cy), 4, (255, 255, 255), -1, cv2.LINE_AA)
            cv2.circle(canvas, (cx, cy), 3, color, -1, cv2.LINE_AA)

            tag = f"#{trk['track_id']} {trk['state_label']}"
            (tw, th), _ = cv2.getTextSize(tag, cv2.FONT_HERSHEY_SIMPLEX, 0.44, 1)
            ty = max(th + 6, y1 - 4)
            cv2.rectangle(canvas, (x1, ty - th - 4), (x1 + tw + 8, ty + 3), color, -1)
            cv2.putText(
                canvas,
                tag,
                (x1 + 4, ty - 1),
                cv2.FONT_HERSHEY_SIMPLEX,
                0.44,
                (255, 255, 255),
                1,
                cv2.LINE_AA,
            )

        dining_tables = [t for t in tables if t.get("kind", "table") == "table"]
        occ = sum(1 for t in dining_tables if t["status"] == "OCCUPIED")
        dirty = sum(1 for t in dining_tables if t["status"] == "NEEDS_CLEANING")
        avail = sum(1 for t in dining_tables if t["status"] == "AVAILABLE")
        hud_text = (
            f"FPS: {fps:4.1f} | {device.upper()} | "
            f"Avail:{avail} Occ:{occ} Dirty:{dirty}"
        )
        if source_label:
            hud_text += f" | {source_label}"
        (hw, hh), _ = cv2.getTextSize(hud_text, cv2.FONT_HERSHEY_SIMPLEX, 0.50, 1)
        cv2.rectangle(canvas, (10, 10), (22 + hw, 24 + hh), (15, 19, 28), -1)
        cv2.putText(
            canvas,
            hud_text,
            (16, 18 + hh),
            cv2.FONT_HERSHEY_SIMPLEX,
            0.50,
            (235, 240, 248),
            1,
            cv2.LINE_AA,
        )

        return canvas
