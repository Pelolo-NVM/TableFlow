"""Central configuration for thresholds, model, hardware device, and paths."""

from __future__ import annotations

import os
from pathlib import Path

BASE_DIR: Path = Path(__file__).resolve().parent.parent
DATA_DIR: Path = BASE_DIR / "data"
VIDEOS_DIR: Path = BASE_DIR / "videos"
DB_PATH: Path = DATA_DIR / "restaurant.db"
ZONES_PATH: Path = DATA_DIR / "zones.json"
FLOOR_CONFIG_PATH: Path = DATA_DIR / "floor_config.json"

DEFAULT_CAMERAS: list[dict[str, str]] = [
    {"camera_id": "cam1", "label": "Perspective 1 (Main)"},
    {"camera_id": "cam2", "label": "Perspective 2 (Side)"},
]

DATA_DIR.mkdir(parents=True, exist_ok=True)
VIDEOS_DIR.mkdir(parents=True, exist_ok=True)

# Keep Ultralytics settings inside local backend/data to avoid roaming AppData permission issues
os.environ.setdefault("YOLO_CONFIG_DIR", str(DATA_DIR / "ultralytics"))

# Model & hardware configuration
DEVICE_PREFERENCE: str = os.getenv("YOLO_DEVICE", "auto")

# Detection & tracking thresholds
PERSON_CLASS_ID: int = 0
CHAIR_CLASS_ID: int = 56
TABLE_CLASS_ID: int = 60

DETECTION_CONFIDENCE: float = 0.18
DETECTION_IOU: float = 0.60  # Higher IoU prevents NMS from suppressing adjacent seated diners
DETECTION_IMGSZ_GPU: int = 736
DETECTION_IMGSZ_CPU: int = 640

TRACK_ACTIVATION_THRESH: float = 0.22
TRACK_BUFFER: int = 45
MINIMUM_MATCHING_THRESHOLD: float = 0.85
TRACK_FRAME_RATE: int = 25
PROCESS_EVERY_N_FRAMES: int = 3
STREAM_JPEG_QUALITY: int = 70

# Deterministic State Machine thresholds
CUSTOMER_DWELL_SECONDS: float = 5.0
CANDIDATE_FLICKER_GRACE_SECONDS: float = 1.0
CUSTOMER_LONG_DWELL_LOCK_SECONDS: float = 15.0
LEAVE_GRACE_SECONDS: float = 2.0
OBSERVATION_MIN_AGE_SECONDS: float = 2.0

WAITER_OBSERVATION_WINDOW: float = 120.0
WAITER_MIN_UNIQUE_TABLES: int = 3
WAITER_MIN_ZONE_DWELL_SECONDS: float = 1.5
WAITER_SERVE_SECONDS: float = 3.0
WAITER_VISIT_DEDUP_SECONDS: float = 12.0

# Server & CORS configuration
API_HOST: str = "127.0.0.1"
API_PORT: int = 8001
CORS_ORIGINS: list[str] = [
    "http://localhost:5174",
    "http://127.0.0.1:5174",
    "http://localhost:5173",
    "http://127.0.0.1:5173",
]


def resolve_device(preference: str = DEVICE_PREFERENCE) -> str:
    """Resolve 'auto' device preference to 'cuda' if available, else 'cpu'."""
    pref = (preference or "auto").strip().lower()
    if pref in {"cuda", "cpu"}:
        if pref == "cuda":
            try:
                import torch

                if torch.cuda.is_available():
                    return "cuda"
            except Exception:
                pass
            return "cpu"
        return "cpu"

    try:
        import torch

        if torch.cuda.is_available():
            return "cuda"
    except Exception:
        pass
    return "cpu"


def resolve_default_model() -> str:
    """Pick yolov8s.pt on CUDA for high occlusion accuracy, or yolov8n.pt on CPU."""
    env_model = os.getenv("YOLO_MODEL")
    if env_model:
        return env_model
    return "yolov8s.pt" if resolve_device() == "cuda" else "yolov8n.pt"


DEFAULT_MODEL_NAME: str = resolve_default_model()
