"""2D planar homography utilities for multi-perspective CCTV to floor-plan projection."""

from __future__ import annotations

from typing import Iterable
import cv2
import numpy as np


def compute_homography(
    camera_points: list[list[float]],
    floor_points: list[list[float]],
) -> np.ndarray | None:
    """Compute a 3x3 homography matrix mapping normalized camera [0,1] -> floor [0,1]."""
    if len(camera_points) < 4 or len(floor_points) < 4:
        return None
    if len(camera_points) != len(floor_points):
        return None

    src = np.array(camera_points, dtype=np.float32)
    dst = np.array(floor_points, dtype=np.float32)

    H, _mask = cv2.findHomography(src, dst, method=cv2.RANSAC, ransacReprojThreshold=0.03)
    if H is None:
        H, _ = cv2.findHomography(src, dst, method=0)
    if H is None or not np.all(np.isfinite(H)):
        return None
    return H


def project_point(H: np.ndarray, pt: tuple[float, float] | list[float]) -> tuple[float, float]:
    """Project a single normalized (x, y) point using homography matrix H."""
    arr = np.array([[[float(pt[0]), float(pt[1])]]], dtype=np.float32)
    out = cv2.perspectiveTransform(arr, H)
    px, py = float(out[0, 0, 0]), float(out[0, 0, 1])
    return (
        round(min(max(px, -0.5), 1.5), 6),
        round(min(max(py, -0.5), 1.5), 6),
    )


def project_polygon(
    H: np.ndarray,
    points: Iterable[Iterable[float]],
) -> list[list[float]]:
    """Project a normalized polygon into unified 2D floor coordinates [0.0, 1.0]."""
    pts_list = [[float(p[0]), float(p[1])] for p in points]
    if len(pts_list) < 3:
        return pts_list
    arr = np.array([pts_list], dtype=np.float32)
    out = cv2.perspectiveTransform(arr, H)[0]
    projected: list[list[float]] = []
    for x, y in out:
        projected.append(
            [
                round(min(max(float(x), 0.0), 1.0), 6),
                round(min(max(float(y), 0.0), 1.0), 6),
            ]
        )
    return projected


def polygon_iou(pts_a: list[list[float]], pts_b: list[list[float]]) -> float:
    """Compute IoU between two normalized polygons using Shapely."""
    from shapely.geometry import Polygon

    if len(pts_a) < 3 or len(pts_b) < 3:
        return 0.0
    pa = Polygon(pts_a)
    pb = Polygon(pts_b)
    if not pa.is_valid:
        pa = pa.buffer(0)
    if not pb.is_valid:
        pb = pb.buffer(0)
    if pa.is_empty or pb.is_empty:
        return 0.0
    inter = pa.intersection(pb).area
    if inter <= 0.0:
        return 0.0
    union = pa.union(pb).area
    return float(inter / max(1e-9, union))


def polygon_center(pts: list[list[float]]) -> tuple[float, float]:
    """Compute mean (x, y) center of polygon vertices."""
    if not pts:
        return (0.5, 0.5)
    xs = [p[0] for p in pts]
    ys = [p[1] for p in pts]
    return (sum(xs) / len(xs), sum(ys) / len(ys))
