"""FastAPI entry point, multi-perspective REST API, and MJPEG streams."""

from __future__ import annotations

import asyncio
import csv
import io
import json
import threading
import time
from contextlib import asynccontextmanager
from pathlib import Path
from typing import AsyncGenerator, Literal

from fastapi import FastAPI, File, HTTPException, Query, Request, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import Response, StreamingResponse

from .config import API_HOST, API_PORT, CORS_ORIGINS, DEFAULT_MODEL_NAME, VIDEOS_DIR
from .db import DatabaseManager
from .detector import PersonDetector
from .logic import RestaurantLogic
from .pipeline import MultiCameraPipelineManager
from .schemas import (
    CleanTableResponse,
    FloorConfigPayload,
    HealthResponse,
    MatchZoneRequest,
    StreamControlResponse,
    StreamSourceRequest,
    SystemStateResponse,
    TrackRoleRequest,
    ZonesPayload,
)


class AppContainer:
    """Holds singleton instances initialized during FastAPI lifespan."""

    db: DatabaseManager
    detector: PersonDetector
    logic: RestaurantLogic
    manager: MultiCameraPipelineManager
    shutdown_event: threading.Event = threading.Event()


container = AppContainer()


@asynccontextmanager
async def lifespan(_app: FastAPI) -> AsyncGenerator[None, None]:
    container.shutdown_event.clear()
    container.db = DatabaseManager()
    container.detector = PersonDetector(model_name=DEFAULT_MODEL_NAME)
    container.logic = RestaurantLogic(db=container.db)
    container.manager = MultiCameraPipelineManager(
        detector=container.detector,
        logic=container.logic,
    )
    try:
        yield
    finally:
        container.shutdown_event.set()
        container.manager.stop_all()
        container.db.close()


app = FastAPI(
    title="TableFlow PKM — Multi-Perspective AI Restaurant CCTV Monitor",
    version="2.0.0",
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=CORS_ORIGINS,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


def _get_pipe(camera_id: str):
    try:
        return container.manager.get_pipeline(camera_id)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@app.get("/api/health", response_model=HealthResponse)
def get_health() -> HealthResponse:
    state = container.manager.get_full_state()
    return HealthResponse(
        status="ok",
        model=container.detector.model_name,
        device=container.detector.device,
        stream_status=state["stream_status"],
        zones_count=len(container.logic.tables),
        cameras_count=len(container.manager.pipelines),
    )


@app.get("/api/cameras")
def list_cameras() -> dict[str, object]:
    """List all configured camera perspectives and their live status."""
    return {
        "cameras": [
            p.get_camera_runtime() for p in container.manager.pipelines.values()
        ]
    }


@app.get("/api/stream/video")
async def stream_video(
    request: Request,
    camera_id: str = Query(default="cam1"),
) -> StreamingResponse:
    """Live annotated MJPEG stream sending frames only when new JPEG seq arrives."""
    pipe = _get_pipe(camera_id)

    async def frame_generator() -> AsyncGenerator[bytes, None]:
        last_seq = -1
        while not container.shutdown_event.is_set():
            if await request.is_disconnected():
                break
            seq = pipe.jpeg_seq
            if seq != last_seq:
                last_seq = seq
                frame_bytes = pipe.get_annotated_jpeg()
                if frame_bytes:
                    yield (
                        b"--frame\r\n"
                        b"Content-Type: image/jpeg\r\n\r\n"
                        + frame_bytes
                        + b"\r\n"
                    )
                await asyncio.sleep(0)
            else:
                await asyncio.sleep(0.005)

    return StreamingResponse(
        frame_generator(),
        media_type="multipart/x-mixed-replace; boundary=frame",
    )


@app.get("/api/stream/snapshot")
def get_snapshot(camera_id: str = Query(default="cam1")) -> Response:
    """Return latest unannotated raw JPEG frame for a camera perspective."""
    pipe = _get_pipe(camera_id)
    raw_bytes = pipe.get_raw_jpeg()
    if not raw_bytes:
        raise HTTPException(status_code=503, detail="No frame available yet.")
    return Response(
        content=raw_bytes,
        media_type="image/jpeg",
        headers={"Cache-Control": "no-store"},
    )


@app.post("/api/stream/source", response_model=StreamControlResponse)
def control_stream_source(payload: StreamSourceRequest) -> StreamControlResponse:
    """Start, pause, resume, or stop a local video file or RTSP stream for a camera."""
    pipe = _get_pipe(payload.camera_id)
    try:
        if payload.action == "start":
            res = pipe.start_source(
                source_type=payload.source_type,
                source=payload.source,
                loop=payload.loop,
            )
            return StreamControlResponse(**res)
        if payload.action == "pause":
            return StreamControlResponse(**pipe.pause())
        if payload.action == "resume":
            return StreamControlResponse(**pipe.resume())
        if payload.action == "stop":
            return StreamControlResponse(**pipe.stop())
        raise HTTPException(status_code=400, detail=f"Unknown action: {payload.action}")
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.get("/api/videos")
def list_local_videos() -> dict[str, list[dict[str, object]]]:
    """List supported local video files placed in backend/videos/."""
    exts = {".mp4", ".avi", ".mov", ".mkv", ".webm"}
    files = []
    for p in sorted(VIDEOS_DIR.iterdir()):
        if p.is_file() and p.suffix.lower() in exts:
            files.append(
                {
                    "name": p.name,
                    "size_mb": round(p.stat().st_size / (1024 * 1024), 2),
                }
            )
    return {"videos": files}


@app.post("/api/videos/upload")
async def upload_local_video(file: UploadFile = File(...)) -> dict[str, object]:
    """Upload a local video file (.mp4/.avi/.mov/.mkv) into backend/videos/."""
    if not file.filename:
        raise HTTPException(status_code=400, detail="Missing filename.")
    safe_name = Path(file.filename).name
    if Path(safe_name).suffix.lower() not in {".mp4", ".avi", ".mov", ".mkv", ".webm"}:
        raise HTTPException(status_code=400, detail="Unsupported video extension.")
    dest = VIDEOS_DIR / safe_name
    content = await file.read()
    dest.write_bytes(content)
    return {
        "ok": True,
        "name": safe_name,
        "size_mb": round(len(content) / (1024 * 1024), 2),
    }


@app.get("/api/state", response_model=SystemStateResponse)
def get_state() -> SystemStateResponse:
    """Return fused multi-perspective real-time state across all tables and cameras."""
    return SystemStateResponse(**container.manager.get_full_state())


@app.get("/api/zones", response_model=ZonesPayload)
def get_zones(camera_id: str = Query(default="cam1")) -> ZonesPayload:
    """Return normalized [0.0, 1.0] table polygon zones for a camera perspective."""
    _get_pipe(camera_id)
    return ZonesPayload(
        camera_id=camera_id,
        zones=container.logic.get_zones(camera_id=camera_id),
    )


@app.put("/api/zones", response_model=ZonesPayload)
def update_zones(payload: ZonesPayload) -> ZonesPayload:
    """Save normalized table zones for a camera perspective and hot-reload logic."""
    _get_pipe(payload.camera_id)
    saved = container.logic.save_zones_to_disk(
        [z.model_dump() for z in payload.zones],
        camera_id=payload.camera_id,
    )
    container.manager.refresh_all_annotations()
    return ZonesPayload(camera_id=payload.camera_id, zones=saved)


@app.get("/api/floor", response_model=FloorConfigPayload)
def get_floor_config() -> FloorConfigPayload:
    """Return canonical master tables, camera bindings, and 2D homography calibrations."""
    return FloorConfigPayload(**container.logic.get_floor_config())


@app.put("/api/floor", response_model=FloorConfigPayload)
def update_floor_config(payload: FloorConfigPayload) -> FloorConfigPayload:
    """Persist full multi-perspective floor configuration and reload all cameras."""
    saved = container.logic.save_floor_config_to_disk(payload.model_dump())
    container.manager.refresh_all_annotations()
    return FloorConfigPayload(**saved)


@app.post("/api/floor/match-zone")
def match_zone_via_homography(payload: MatchZoneRequest) -> dict[str, object]:
    """Match a camera polygon to an existing canonical global table via 2D homography."""
    _get_pipe(payload.camera_id)
    return container.logic.match_zone_to_master_table(
        camera_id=payload.camera_id,
        camera_points=payload.points,
    )


@app.post("/api/zones/auto-detect")
def auto_detect_zones(camera_id: str = Query(default="cam1")) -> dict[str, object]:
    """Auto-detect tables on one or all perspectives with conflict-free global IDs."""
    if camera_id != "all":
        _get_pipe(camera_id)
    return container.manager.auto_detect_tables(camera_id=camera_id)


@app.get("/api/zones/people-points")
def get_detected_people_points(
    camera_id: str = Query(default="cam1"),
) -> dict[str, object]:
    """Return normalized person centroids on the snapshot frame for Table Setup."""
    pipe = _get_pipe(camera_id)
    return {
        "camera_id": camera_id,
        "points": pipe.get_detected_people_points(),
    }


@app.post("/api/tracks/role")
def override_track_role(payload: TrackRoleRequest) -> dict[str, object]:
    """Manually override an active track's role between customer and waiter."""
    _get_pipe(payload.camera_id)
    try:
        res = container.logic.set_track_role(
            camera_id=payload.camera_id,
            track_id=payload.track_id,
            role=payload.role,
        )
        container.manager.refresh_all_annotations()
        return res
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@app.post("/api/tables/{table_id}/clean", response_model=CleanTableResponse)
def confirm_table_cleaned(table_id: str) -> CleanTableResponse:
    """Confirm a table has been cleaned (NEEDS_CLEANING -> AVAILABLE)."""
    try:
        result = container.logic.confirm_cleaned(table_id)
        container.manager.refresh_all_annotations()
        return CleanTableResponse(**result)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


@app.get("/api/analytics")
def get_analytics() -> dict[str, object]:
    """Return summary and per-table analytics for charts and history tables."""
    table_names = container.logic.get_table_names_map()
    return container.db.get_analytics(table_names=table_names)


@app.get("/api/analytics/export")
def export_analytics(
    format: Literal["csv", "json"] = Query(default="csv"),
) -> Response:
    """Download occupancy sessions, waiter visits, and cleaning logs as CSV or JSON."""
    table_names = container.logic.get_table_names_map()
    analytics = container.db.get_analytics(table_names=table_names)
    records = container.db.get_export_records()

    if format == "json":
        payload = {
            "exported_at": time.time(),
            "summary": analytics["summary"],
            "per_table": analytics["per_table"],
            **records,
        }
        return Response(
            content=json.dumps(payload, indent=2),
            media_type="application/json",
            headers={
                "Content-Disposition": 'attachment; filename="restaurant_analytics.json"'
            },
        )

    output = io.StringIO()
    writer = csv.writer(output)
    writer.writerow(
        [
            "record_type",
            "id",
            "table_id",
            "table_name",
            "track_id",
            "start_or_visit_or_dirty_ts",
            "end_or_cleaned_ts",
            "duration_seconds",
            "created_at",
        ]
    )
    for row in records["occupancy_sessions"]:
        writer.writerow(
            [
                "occupancy_session",
                row["id"],
                row["table_id"],
                table_names.get(row["table_id"], row["table_id"]),
                row["track_id"],
                row["start_time"],
                row["end_time"],
                row["duration_seconds"],
                row["created_at"],
            ]
        )
    for row in records["waiter_visits"]:
        writer.writerow(
            [
                "waiter_visit",
                row["id"],
                row["table_id"],
                table_names.get(row["table_id"], row["table_id"]),
                row["track_id"],
                row["visit_time"],
                "",
                row["duration_seconds"],
                "",
            ]
        )
    for row in records["cleaning_logs"]:
        writer.writerow(
            [
                "cleaning_log",
                row["id"],
                row["table_id"],
                table_names.get(row["table_id"], row["table_id"]),
                "",
                row["marked_dirty_at"],
                row["cleaned_at"],
                row["cleaning_duration_seconds"],
                "",
            ]
        )

    return Response(
        content=output.getvalue(),
        media_type="text/csv; charset=utf-8",
        headers={
            "Content-Disposition": 'attachment; filename="restaurant_analytics.csv"'
        },
    )


if __name__ == "__main__":
    import uvicorn

    uvicorn.run("app.main:app", host=API_HOST, port=API_PORT, reload=False)
