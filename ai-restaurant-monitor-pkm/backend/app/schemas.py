"""Pydantic request and response schemas for the REST API."""

from __future__ import annotations

from typing import Literal
from pydantic import BaseModel, Field, field_validator


TableStatus = Literal["AVAILABLE", "OCCUPIED", "NEEDS_CLEANING"]


class TableZoneSchema(BaseModel):
    """Normalized polygon zone definition for a restaurant table."""

    id: str = Field(..., min_length=1, max_length=64)
    name: str = Field(..., min_length=1, max_length=64)
    points: list[list[float]] = Field(..., min_length=3)
    capacity: int = Field(default=4, ge=1, le=24)

    @field_validator("points")
    @classmethod
    def validate_normalized_points(cls, value: list[list[float]]) -> list[list[float]]:
        if len(value) < 3:
            raise ValueError("A table polygon must have at least 3 vertices.")
        cleaned: list[list[float]] = []
        for pt in value:
            if len(pt) != 2:
                raise ValueError("Each polygon point must be [x, y].")
            x, y = float(pt[0]), float(pt[1])
            if not (0.0 <= x <= 1.0 and 0.0 <= y <= 1.0):
                raise ValueError(
                    f"Polygon coordinates must be normalized in [0.0, 1.0], got ({x}, {y})."
                )
            cleaned.append([round(x, 6), round(y, 6)])
        return cleaned


class ZonesPayload(BaseModel):
    """Payload for GET/PUT /api/zones."""

    zones: list[TableZoneSchema]


class StreamSourceRequest(BaseModel):
    """Request payload for switching or controlling the video stream."""

    source_type: Literal["file", "rtsp"] = "file"
    source: str | None = None
    action: Literal["start", "pause", "resume", "stop"] = "start"
    loop: bool = True


class StreamControlResponse(BaseModel):
    """Response after changing stream source or playback state."""

    ok: bool
    status: Literal["running", "paused", "stopped", "error"]
    source_type: str | None = None
    source: str | None = None
    loop: bool = True
    message: str = ""


class TableStateSchema(BaseModel):
    """Real-time state for a single table."""

    table_id: str
    table_name: str
    capacity: int
    status: TableStatus
    occupant_count: int
    occupant_track_ids: list[int]
    current_session_seconds: float
    total_completed_seconds: float
    live_occupied_seconds: float
    waiter_visits: int
    marked_dirty_at: float | None = None
    last_cleaned_at: float | None = None


class SystemStateResponse(BaseModel):
    """Full live state returned by GET /api/state."""

    timestamp: float
    stream_status: Literal["running", "paused", "stopped", "error"]
    source_type: str | None = None
    source: str | None = None
    loop: bool = True
    fps: float
    frame_width: int
    frame_height: int
    active_customers: int
    active_waiters: int
    total_tracks: int
    tables: list[TableStateSchema]


class CleanTableResponse(BaseModel):
    """Response for POST /api/tables/{table_id}/clean."""

    ok: bool
    table_id: str
    previous_status: TableStatus
    new_status: TableStatus
    cleaning_duration_seconds: float
    cleaned_at: float


class HealthResponse(BaseModel):
    """Response for GET /api/health."""

    status: str
    model: str
    device: str
    stream_status: str
    zones_count: int
