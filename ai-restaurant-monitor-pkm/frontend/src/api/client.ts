export const API_BASE_URL =
  import.meta.env.VITE_API_BASE_URL || "http://127.0.0.1:8001";

export type TableStatus = "AVAILABLE" | "OCCUPIED" | "NEEDS_CLEANING";

export interface TableZone {
  id: string;
  name: string;
  capacity: number;
  points: [number, number][];
}

export interface TableState {
  table_id: string;
  table_name: string;
  capacity: number;
  status: TableStatus;
  occupant_count: number;
  occupant_track_ids: number[];
  current_session_seconds: number;
  total_completed_seconds: number;
  live_occupied_seconds: number;
  waiter_visits: number;
  marked_dirty_at: number | null;
  last_cleaned_at: number | null;
}

export interface SystemState {
  timestamp: number;
  stream_status: "running" | "paused" | "stopped" | "error";
  source_type: string | null;
  source: string | null;
  loop: boolean;
  fps: number;
  frame_width: number;
  frame_height: number;
  active_customers: number;
  active_waiters: number;
  total_tracks: number;
  tables: TableState[];
}

export interface HealthInfo {
  status: string;
  model: string;
  device: string;
  stream_status: string;
  zones_count: number;
}

export interface VideoFileInfo {
  name: string;
  size_mb: number;
}

export interface AnalyticsSummary {
  total_sessions: number;
  total_occupancy_seconds: number;
  avg_dwell_seconds: number;
  total_waiter_visits: number;
  total_cleanings: number;
  avg_cleaning_seconds: number;
}

export interface TableAnalyticsRow {
  table_id: string;
  table_name: string;
  session_count: number;
  total_occupancy_seconds: number;
  avg_dwell_seconds: number;
  waiter_visits: number;
  cleanings_count: number;
  avg_cleaning_seconds: number;
}

export interface OccupancySessionRecord {
  id: number;
  table_id: string;
  table_name: string;
  track_id: number;
  start_time: number;
  end_time: number;
  duration_seconds: number;
  start_iso: string;
  end_iso: string;
}

export interface WaiterVisitRecord {
  id: number;
  table_id: string;
  table_name: string;
  track_id: number;
  visit_time: number;
  duration_seconds: number;
  visit_iso: string;
}

export interface CleaningLogRecord {
  id: number;
  table_id: string;
  table_name: string;
  marked_dirty_at: number;
  cleaned_at: number;
  cleaning_duration_seconds: number;
  cleaned_iso: string;
}

export interface AnalyticsResponse {
  generated_at: number;
  summary: AnalyticsSummary;
  per_table: TableAnalyticsRow[];
  recent_sessions: OccupancySessionRecord[];
  recent_waiter_visits: WaiterVisitRecord[];
  recent_cleanings: CleaningLogRecord[];
}

async function requestJson<T>(path: string, init?: RequestInit): Promise<T> {
  const res = await fetch(`${API_BASE_URL}${path}`, {
    ...init,
    headers: {
      "Content-Type": "application/json",
      ...(init?.headers || {}),
    },
  });
  if (!res.ok) {
    const body = await res.text();
    let detail = body;
    try {
      const parsed = JSON.parse(body);
      detail = parsed.detail || body;
    } catch {
      // keep raw text
    }
    throw new Error(detail || `HTTP ${res.status}`);
  }
  return res.json() as Promise<T>;
}

export const apiClient = {
  getHealth: () => requestJson<HealthInfo>("/api/health"),
  getState: () => requestJson<SystemState>("/api/state"),
  getZones: () => requestJson<{ zones: TableZone[] }>("/api/zones"),
  saveZones: (zones: TableZone[]) =>
    requestJson<{ zones: TableZone[] }>("/api/zones", {
      method: "PUT",
      body: JSON.stringify({ zones }),
    }),
  autoDetectZones: () =>
    requestJson<{ zones: TableZone[]; detected_count: number; message: string }>(
      "/api/zones/auto-detect",
      { method: "POST" }
    ),
  getVideos: () => requestJson<{ videos: VideoFileInfo[] }>("/api/videos"),
  uploadVideo: async (file: File): Promise<{ ok: boolean; name: string; size_mb: number }> => {
    const formData = new FormData();
    formData.append("file", file);
    const res = await fetch(`${API_BASE_URL}/api/videos/upload`, {
      method: "POST",
      body: formData,
    });
    if (!res.ok) {
      throw new Error(await res.text());
    }
    return res.json();
  },
  controlStream: (payload: {
    source_type?: "file" | "rtsp";
    source?: string | null;
    action: "start" | "pause" | "resume" | "stop";
    loop?: boolean;
  }) =>
    requestJson<{
      ok: boolean;
      status: string;
      source_type: string | null;
      source: string | null;
      loop: boolean;
      message: string;
    }>("/api/stream/source", {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  confirmTableCleaned: (tableId: string) =>
    requestJson<{
      ok: boolean;
      table_id: string;
      previous_status: TableStatus;
      new_status: TableStatus;
      cleaning_duration_seconds: number;
      cleaned_at: number;
    }>(`/api/tables/${encodeURIComponent(tableId)}/clean`, {
      method: "POST",
    }),
  getAnalytics: () => requestJson<AnalyticsResponse>("/api/analytics"),
  getVideoStreamUrl: () => `${API_BASE_URL}/api/stream/video`,
  getSnapshotUrl: () => `${API_BASE_URL}/api/stream/snapshot?t=${Date.now()}`,
  getExportUrl: (format: "csv" | "json") =>
    `${API_BASE_URL}/api/analytics/export?format=${format}`,
};

export function formatDuration(seconds: number): string {
  const total = Math.max(0, Math.floor(seconds));
  const hours = Math.floor(total / 3600);
  const mins = Math.floor((total % 3600) / 60);
  const secs = total % 60;
  if (hours > 0) {
    return `${hours}h ${String(mins).padStart(2, "0")}m ${String(secs).padStart(2, "0")}s`;
  }
  return `${mins}m ${String(secs).padStart(2, "0")}s`;
}
