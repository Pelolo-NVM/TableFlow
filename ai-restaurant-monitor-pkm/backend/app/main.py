"""FastAPI entry point, REST API endpoints, and MJPEG video stream."""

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
from .pipeline import VideoPipeline
from .schemas import (
    CleanTableResponse,
    HealthResponse,
    StreamControlResponse,
    StreamSourceRequest,
    SystemStateResponse,
    ZonesPayload,
)
from .tracker import PersonTracker


class AppContainer:
    """Holds singleton instances initialized during FastAPI lifespan."""

    db: DatabaseManager
    detector: PersonDetector
    tracker: PersonTracker
    logic: RestaurantLogic
    pipeline: VideoPipeline
    shutdown_event: threading.Event = threading.Event()


container = AppContainer()


@asynccontextmanager
async def lifespan(_app: FastAPI) -> AsyncGenerator[None, None]:
    container.shutdown_event.clear()
    container.db = DatabaseManager()
    container.detector = PersonDetector(model_name=DEFAULT_MODEL_NAME)
    container.tracker = PersonTracker()
    container.logic = RestaurantLogic(db=container.db)
    container.pipeline = VideoPipeline(
        detector=container.detector,
        tracker=container.tracker,
        logic=container.logic,
    )
    try:
        yield
    finally:
        container.shutdown_event.set()
        container.pipeline.stop()
        container.db.close()


app = FastAPI(
    title="AI Restaurant CCTV Monitoring & Floor Analytics",
    version="1.0.0",
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=CORS_ORIGINS,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.get("/api/health", response_model=HealthResponse)
def get_health() -> HealthResponse:
    return HealthResponse(
        status="ok",
        model=container.detector.model_name,
        device=container.detector.device,
        stream_status=container.pipeline.status,
        zones_count=len(container.logic.tables),
    )


@app.get("/api/stream/video")
async def stream_video(request: Request) -> StreamingResponse:
    """Live annotated MJPEG stream."""

    async def frame_generator() -> AsyncGenerator[bytes, None]:
        while not container.shutdown_event.is_set():
            if await request.is_disconnected():
                break
            frame_bytes = container.pipeline.get_annotated_jpeg()
            if frame_bytes:
                yield (
                    b"--frame\r\n"
                    b"Content-Type: image/jpeg\r\n\r\n"
                    + frame_bytes
                    + b"\r\n"
                )
            await asyncio.sleep(0.033)

    return StreamingResponse(
        frame_generator(),
        media_type="multipart/x-mixed-replace; boundary=frame",
    )


@app.get("/api/stream/snapshot")
def get_snapshot() -> Response:
    """Return latest unannotated raw JPEG frame for the Table Setup Editor."""
    raw_bytes = container.pipeline.get_raw_jpeg()
    if not raw_bytes:
        raise HTTPException(status_code=503, detail="No frame available yet.")
    return Response(
        content=raw_bytes,
        media_type="image/jpeg",
        headers={"Cache-Control": "no-store"},
    )


@app.post("/api/stream/source", response_model=StreamControlResponse)
def control_stream_source(payload: StreamSourceRequest) -> StreamControlResponse:
    """Start, pause, resume, or stop a local video file or RTSP stream."""
    try:
        if payload.action == "start":
            res = container.pipeline.start_source(
                source_type=payload.source_type,
                source=payload.source,
                loop=payload.loop,
            )
            return StreamControlResponse(**res)
        if payload.action == "pause":
            return StreamControlResponse(**container.pipeline.pause())
        if payload.action == "resume":
            return StreamControlResponse(**container.pipeline.resume())
        if payload.action == "stop":
            return StreamControlResponse(**container.pipeline.stop())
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
    """Return real-time status, live timers, waiter visits, and FPS."""
    return SystemStateResponse(**container.pipeline.get_full_state())


@app.get("/api/zones", response_model=ZonesPayload)
def get_zones() -> ZonesPayload:
    """Return normalized [0.0, 1.0] table polygon zones."""
    return ZonesPayload(zones=container.logic.get_zones())


@app.put("/api/zones", response_model=ZonesPayload)
def update_zones(payload: ZonesPayload) -> ZonesPayload:
    """Save normalized table zones to zones.json and hot-reload logic.py."""
    saved = container.logic.save_zones_to_disk(
        [z.model_dump() for z in payload.zones]
    )
    container.pipeline.refresh_paused_annotation()
    return ZonesPayload(zones=saved)


@app.post("/api/zones/auto-detect")
def auto_detect_zones() -> dict[str, object]:
    """Automatically detect dining table zones from the active frame or first local video."""
    return container.pipeline.auto_detect_tables()


@app.post("/api/tables/{table_id}/clean", response_model=CleanTableResponse)
def confirm_table_cleaned(table_id: str) -> CleanTableResponse:
    """Confirm a table has been cleaned (NEEDS_CLEANING -> AVAILABLE)."""
    try:
        result = container.logic.confirm_cleaned(table_id)
        container.pipeline.refresh_paused_annotation()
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
