"""Polygon geometry checks, bow-tie repair, and overlap-free table outline suggestion."""

from __future__ import annotations

import math

import cv2
import numpy as np

Point = tuple[float, float]

MIN_COMPACTNESS = 0.20
MIN_AREA_FRACTION = 0.003


def polygon_area(points: list[Point]) -> float:
    """Area enclosed by the polygon using the shoelace formula."""
    if len(points) < 3:
        return 0.0
    xs = np.array([p[0] for p in points], dtype=float)
    ys = np.array([p[1] for p in points], dtype=float)
    return float(abs(np.dot(xs, np.roll(ys, -1)) - np.dot(ys, np.roll(xs, -1))) / 2.0)


def compactness(points: list[Point]) -> float:
    """How compact/non-sliver the polygon is (1.0 circle, 0.0 line)."""
    if len(points) < 3:
        return 0.0
    perimeter = sum(
        math.dist(points[i], points[(i + 1) % len(points)])
        for i in range(len(points))
    )
    if perimeter <= 0.0:
        return 0.0
    return 4.0 * math.pi * polygon_area(points) / (perimeter**2)


def _orientation(a: Point, b: Point, c: Point) -> float:
    return (b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0])


def _segments_cross(p1: Point, p2: Point, q1: Point, q2: Point) -> bool:
    d1, d2 = _orientation(q1, q2, p1), _orientation(q1, q2, p2)
    d3, d4 = _orientation(p1, p2, q1), _orientation(p1, p2, q2)
    return d1 * d2 < 0 and d3 * d4 < 0


def self_intersects(points: list[Point]) -> bool:
    """True if two non-adjacent edges cross (bow-tie polygon)."""
    n = len(points)
    if n < 4:
        return False
    edges = [(points[i], points[(i + 1) % n]) for i in range(n)]
    for i in range(n):
        for j in range(i + 2, n):
            if i == 0 and j == n - 1:
                continue
            if _segments_cross(*edges[i], *edges[j]):
                return True
    return False


def convex_hull(points: list[Point]) -> list[Point]:
    """Smallest convex polygon around the points, in perimeter order."""
    hull = cv2.convexHull(np.array(points, dtype=np.float32)).reshape(-1, 2)
    return [(float(x), float(y)) for x, y in hull]


def tidy_polygon(points: list[Point]) -> list[Point]:
    """Repair criss-crossed vertices using their convex hull."""
    if len(points) >= 4 and self_intersects(points):
        return convex_hull(points)
    return list(points)


def outline_problem(
    points: list[Point],
    frame_size: tuple[int, int] = (1, 1),
) -> str | None:
    """Return a human-readable problem if invalid, or None if usable."""
    if len(points) < 3:
        return "needs at least 3 corners"
    if self_intersects(points):
        return "its edges cross each other"
    frame_area = max(1e-9, float(frame_size[0] * frame_size[1]))
    if polygon_area(points) < MIN_AREA_FRACTION * frame_area:
        return "it is too small"
    if compactness(points) < MIN_COMPACTNESS:
        return "it is too thin"
    return None


def _overlap_of_smaller(a: np.ndarray, b: np.ndarray) -> float:
    inter = max(0.0, min(a[2], b[2]) - max(a[0], b[0])) * max(
        0.0, min(a[3], b[3]) - max(a[1], b[1])
    )
    smaller = min((a[2] - a[0]) * (a[3] - a[1]), (b[2] - b[0]) * (b[3] - b[1]))
    return float(inter / smaller) if smaller > 0 else 0.0


def _separate(
    a: np.ndarray,
    b: np.ndarray,
    core_a: np.ndarray,
    core_b: np.ndarray,
) -> None:
    """Shrink two overlapping grown table regions in-place so they only touch."""
    overlap_x = min(a[2], b[2]) - max(a[0], b[0])
    overlap_y = min(a[3], b[3]) - max(a[1], b[1])
    if overlap_x <= 0 or overlap_y <= 0:
        return
    low, high = (0, 2) if overlap_x <= overlap_y else (1, 3)
    if core_a[low] + core_a[high] <= core_b[low] + core_b[high]:
        first, second, core_first, core_second = a, b, core_a, core_b
    else:
        first, second, core_first, core_second = b, a, core_b, core_a
    cut = (max(first[low], second[low]) + min(first[high], second[high])) / 2.0
    if core_first[high] <= core_second[low]:
        cut = min(max(cut, core_first[high]), core_second[low])
    first[high] = min(first[high], cut)
    second[low] = max(second[low], cut)


def suggest_table_outlines(
    table_boxes: np.ndarray,
    table_scores: np.ndarray,
    chair_boxes: np.ndarray,
    people_points: np.ndarray,
    frame_size: tuple[int, int],
    reach: float = 0.55,
    duplicate_overlap: float = 0.55,
) -> list[list[Point]]:
    """Grow detected dining-table cores to include adjacent chairs & people without overlapping."""
    boxes = np.asarray(table_boxes, dtype=float).reshape(-1, 4)
    if len(boxes) == 0:
        return []

    kept: list[int] = []
    for index in np.argsort(-np.asarray(table_scores, dtype=float)):
        if all(
            _overlap_of_smaller(boxes[index], boxes[other]) < duplicate_overlap
            for other in kept
        ):
            kept.append(int(index))
    if not kept:
        return []

    tables = boxes[kept]
    regions = tables.copy()
    centers = (tables[:, :2] + tables[:, 2:]) / 2.0
    sizes = tables[:, 2:] - tables[:, :2]
    limits = np.hstack([tables[:, :2] - sizes * reach, tables[:, 2:] + sizes * reach])

    def owner(point: np.ndarray) -> int | None:
        near = np.all(np.abs(point - centers) <= sizes * (0.5 + reach), axis=1)
        if not near.any():
            return None
        distances = np.linalg.norm(centers - point, axis=1)
        distances[~near] = np.inf
        return int(np.argmin(distances))

    def grow(table_idx: int, low: np.ndarray, high: np.ndarray) -> None:
        regions[table_idx, :2] = np.maximum(
            np.minimum(regions[table_idx, :2], low), limits[table_idx, :2]
        )
        regions[table_idx, 2:] = np.minimum(
            np.maximum(regions[table_idx, 2:], high), limits[table_idx, 2:]
        )

    for box in np.asarray(chair_boxes, dtype=float).reshape(-1, 4):
        tbl_idx = owner((box[:2] + box[2:]) / 2.0)
        if tbl_idx is not None:
            grow(tbl_idx, box[:2], box[2:])

    margin = 0.01 * min(frame_size[0], frame_size[1])
    for point in np.asarray(people_points, dtype=float).reshape(-1, 2):
        tbl_idx = owner(point)
        if tbl_idx is not None:
            grow(tbl_idx, point - margin, point + margin)

    for i in range(len(regions)):
        for j in range(i + 1, len(regions)):
            _separate(regions[i], regions[j], tables[i], tables[j])

    width, height = frame_size
    regions[:, [0, 2]] = regions[:, [0, 2]].clip(0, max(1, width - 1))
    regions[:, [1, 3]] = regions[:, [1, 3]].clip(0, max(1, height - 1))

    outlines = [
        [
            (float(x1), float(y1)),
            (float(x2), float(y1)),
            (float(x2), float(y2)),
            (float(x1), float(y2)),
        ]
        for x1, y1, x2, y2 in regions
    ]
    return [
        outline
        for outline in outlines
        if outline_problem(outline, frame_size) is None
    ]
