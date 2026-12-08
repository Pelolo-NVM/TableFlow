"""Pydantic request and response schemas for the REST API."""

from __future__ import annotations

from typing import Literal
from pydantic import BaseModel, Field, field_validator


TableStatus = Literal["AVAILABLE", "OCCUPIED", "NEEDS_CLEANING"]
ZoneKind = Literal["table", "service"]


def _validate_norm_pts(value: list[list[float]], min_pts: int = 3) -> list[list[float]]:
    if len(value) < min_pts:
        raise ValueError(f"At least {min_pts} points are required.")
    cleaned: list[list[float]] = []
    for pt in value:
        if len(pt) != 2:
            raise ValueError("Each point must be [x, y].")
        x, y = float(pt[0]), float(pt[1])
        if not (0.0 <= x <= 1.0 and 0.0 <= y <= 1.0):
            raise ValueError(
                f"Coordinates must be normalized in [0.0, 1.0], got ({x}, {y})."
            )
        cleaned.append([round(x, 6), round(y, 6)])
    return cleaned


class TableZoneSchema(BaseModel):
    """Normalized polygon zone definition for a restaurant table or service area."""

    id: str = Field(..., min_length=1, max_length=64)
    name: str = Field(..., min_length=1, max_length=64)
    kind: ZoneKind = "table"
    points: list[list[float]] = Field(..., min_length=3)
    capacity: int = Field(default=4, ge=1, le=24)

    @field_validator("points")
    @classmethod
    def validate_normalized_points(cls, value: list[list[float]]) -> list[list[float]]:
        return _validate_norm_pts(value, min_pts=3)


class ZonesPayload(BaseModel):
    """Payload for GET/PUT /api/zones."""

    zones: list[TableZoneSchema]
    camera_id: str = "cam1"


class MasterTableSchema(BaseModel):
    """Canonical Global Table or Service Zone entry shared across perspectives."""

    id: str = Field(..., min_length=1, max_length=64)
    name: str = Field(..., min_length=1, max_length=64)
    kind: ZoneKind = "table"
    capacity: int = Field(default=4, ge=1, le=24)
    floor_points: list[list[float]] = Field(default_factory=list)

    @field_validator("floor_points")
    @classmethod
    def validate_floor_points(cls, value: list[list[float]]) -> list[list[float]]:
        if not value:
            return []
        return _validate_norm_pts(value, min_pts=3)


class PerspectiveZoneBindingSchema(BaseModel):
    """Links a camera-local polygon to a canonical Global Table ID."""

    table_id: str = Field(..., min_length=1, max_length=64)
    points: list[list[float]] = Field(..., min_length=3)

    @field_validator("points")
    @classmethod
    def validate_points(cls, value: list[list[float]]) -> list[list[float]]:
        return _validate_norm_pts(value, min_pts=3)


class CameraCalibrationSchema(BaseModel):
    """4-point correspondence between a camera view and the unified 2D floor plan."""

    camera_points: list[list[float]] = Field(default_factory=list)
    floor_points: list[list[float]] = Field(default_factory=list)


class PerspectiveConfigSchema(BaseModel):
    """Configuration for a single camera perspective."""

    camera_id: str = Field(..., min_length=1, max_length=32)
    label: str = Field(..., min_length=1, max_length=64)
    calibration: CameraCalibrationSchema = Field(default_factory=CameraCalibrationSchema)
    zones: list[PerspectiveZoneBindingSchema] = Field(default_factory=list)


class FloorConfigPayload(BaseModel):
    """Full multi-perspective floor configuration (GET/PUT /api/floor)."""

    master_tables: list[MasterTableSchema]
    perspectives: list[PerspectiveConfigSchema]


class MatchZoneRequest(BaseModel):
    """Request to match a drawn camera polygon to a canonical table via homography."""

    camera_id: str = "cam1"
    points: list[list[float]] = Field(..., min_length=3)

    @field_validator("points")
    @classmethod
    def validate_points(cls, value: list[list[float]]) -> list[list[float]]:
        return _validate_norm_pts(value, min_pts=3)


class TrackRoleRequest(BaseModel):
    """Manual override for a track's role (customer vs waiter)."""

    camera_id: str = "cam1"
    track_id: int
    role: Literal["customer", "waiter"]


class StreamSourceRequest(BaseModel):
    """Request payload for switching or controlling a camera's video stream."""

    camera_id: str = "cam1"
    source_type: Literal["file", "rtsp"] = "file"
    source: str | None = None
    action: Literal["start", "pause", "resume", "stop"] = "start"
    loop: bool = True


class StreamControlResponse(BaseModel):
    """Response after changing stream source or playback state."""

    ok: bool
    camera_id: str = "cam1"
    status: Literal["running", "paused", "stopped", "error"]
    source_type: str | None = None
    source: str | None = None
    loop: bool = True
    message: str = ""


class CameraRuntimeSchema(BaseModel):
    """Runtime status for a single camera perspective."""

    camera_id: str
    label: str
    stream_status: Literal["running", "paused", "stopped", "error"]
    source_type: str | None = None
    source: str | None = None
    loop: bool = True
    fps: float = 0.0
    frame_width: int = 1280
    frame_height: int = 720
    calibrated: bool = False
    zone_count: int = 0


class TrackSummarySchema(BaseModel):
    """Compact live track info for operator inspection & role override."""

    camera_id: str
    track_id: int
    role: Literal["observing", "customer", "waiter"]
    state: str
    table_id: str | None = None
    manual_override: bool = False


class TableStateSchema(BaseModel):
    """Real-time fused state for a single canonical global dining table."""

    table_id: str
    table_name: str
    capacity: int
    status: TableStatus
    occupant_count: int
    occupant_track_ids: list[int]
    observed_by_cameras: list[str] = Field(default_factory=list)
    floor_points: list[list[float]] = Field(default_factory=list)
    current_session_seconds: float
    total_completed_seconds: float
    live_occupied_seconds: float
    waiter_visits: int
    marked_dirty_at: float | None = None
    last_cleaned_at: float | None = None


class SystemStateResponse(BaseModel):
    """Full live multi-perspective state returned by GET /api/state."""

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
    cameras: list[CameraRuntimeSchema] = Field(default_factory=list)
    active_tracks: list[TrackSummarySchema] = Field(default_factory=list)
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
    cameras_count: int = 2
