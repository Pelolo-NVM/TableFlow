import { useCallback, useEffect, useState } from "react";
import {
  AlertTriangle,
  Camera,
  CheckCircle2,
  Columns2,
  Sparkles,
  Square,
  UserCheck,
  Users,
} from "lucide-react";
import { apiClient, type SystemState, type VideoFileInfo } from "../api/client";
import { FloorMap2D } from "../components/FloorMap2D";
import { LiveVideoFeed } from "../components/LiveVideoFeed";
import { TableCard } from "../components/TableCard";

interface LiveMonitorPageProps {
  onGoToSetup: () => void;
}

export function LiveMonitorPage({ onGoToSetup }: LiveMonitorPageProps) {
  const [state, setState] = useState<SystemState | null>(null);
  const [videos, setVideos] = useState<VideoFileInfo[]>([]);
  const [viewMode, setViewMode] = useState<"single" | "multi">("multi");
  const [cleaningId, setCleaningId] = useState<string | null>(null);
  const [statusNotice, setStatusNotice] = useState<string>("");
  const [errorMsg, setErrorMsg] = useState<string | null>(null);

  const fetchVideos = useCallback(async () => {
    try {
      const res = await apiClient.getVideos();
      setVideos(res.videos);
    } catch {
      // handled by main state polling
    }
  }, []);

  const fetchState = useCallback(async () => {
    try {
      const data = await apiClient.getState();
      setState(data);
      setErrorMsg(null);
    } catch (err) {
      setErrorMsg(
        err instanceof Error ? err.message : "Failed to connect to backend API."
      );
    }
  }, []);

  useEffect(() => {
    fetchVideos();
    fetchState();
    const timer = window.setInterval(fetchState, 1000);
    return () => window.clearInterval(timer);
  }, [fetchState, fetchVideos]);

  async function handleStreamAction(payload: {
    camera_id: string;
    source_type?: "file" | "rtsp";
    source?: string | null;
    action: "start" | "pause" | "resume" | "stop";
    loop?: boolean;
  }) {
    const res = await apiClient.controlStream(payload);
    setStatusNotice(res.message);
    await fetchState();
  }

  async function handleConfirmCleaned(tableId: string) {
    setCleaningId(tableId);
    try {
      const res = await apiClient.confirmTableCleaned(tableId);
      setStatusNotice(
        `Table ${res.table_id} confirmed cleaned (${res.cleaning_duration_seconds}s).`
      );
      await fetchState();
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : String(err));
    } finally {
      setCleaningId(null);
    }
  }

  async function handleToggleTrackRole(
    cameraId: string,
    trackId: number,
    currentRole: string
  ) {
    const nextRole = currentRole === "waiter" ? "customer" : "waiter";
    try {
      await apiClient.setTrackRole(cameraId, trackId, nextRole);
      setStatusNotice(
        `Track #${trackId} (${cameraId}) set to ${nextRole.toUpperCase()}.`
      );
      await fetchState();
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : String(err));
    }
  }

  const tables = state?.tables ?? [];
  const cameras = state?.cameras ?? [
    {
      camera_id: "cam1",
      label: "Perspective 1 (Main)",
      stream_status: state?.stream_status ?? "stopped",
      source_type: state?.source_type ?? null,
      source: state?.source ?? null,
      loop: state?.loop ?? true,
      fps: state?.fps ?? 0,
      frame_width: 1280,
      frame_height: 720,
      calibrated: false,
      zone_count: 0,
    },
  ];
  const visibleCameras = viewMode === "single" ? cameras.slice(0, 1) : cameras;

  const availableCount = tables.filter((t) => t.status === "AVAILABLE").length;
  const occupiedCount = tables.filter((t) => t.status === "OCCUPIED").length;
  const dirtyCount = tables.filter((t) => t.status === "NEEDS_CLEANING").length;

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-end justify-between gap-4">
        <div>
          <h1 className="text-2xl font-bold tracking-tight text-slate-100">
            Live Multi-Perspective Floor Monitor
          </h1>
          <p className="mt-1 text-sm text-slate-400">
            Fused real-time table occupancy, active dwell timers, waiter visits, and multi-camera CCTV feeds.
          </p>
        </div>

        <div className="flex flex-wrap items-center gap-3">
          <div aria-live="polite" className="text-xs font-medium text-emerald-300">
            {statusNotice}
          </div>
          <div className="inline-flex rounded-lg bg-slate-900 p-1 ring-1 ring-slate-800">
            <button
              type="button"
              onClick={() => setViewMode("single")}
              className={`inline-flex items-center gap-1.5 rounded-md px-3 py-1.5 text-xs font-medium transition ${
                viewMode === "single"
                  ? "bg-emerald-600 text-white"
                  : "text-slate-400 hover:text-slate-200"
              }`}
            >
              <Square className="h-3.5 w-3.5" aria-hidden="true" />
              Single Cam
            </button>
            <button
              type="button"
              onClick={() => setViewMode("multi")}
              className={`inline-flex items-center gap-1.5 rounded-md px-3 py-1.5 text-xs font-medium transition ${
                viewMode === "multi"
                  ? "bg-emerald-600 text-white"
                  : "text-slate-400 hover:text-slate-200"
              }`}
            >
              <Columns2 className="h-3.5 w-3.5" aria-hidden="true" />
              Multi-Perspective ({cameras.length})
            </button>
          </div>
        </div>
      </div>

      {errorMsg && (
        <div
          role="alert"
          className="flex items-center gap-2 rounded-xl border border-rose-500/40 bg-rose-500/10 px-4 py-3 text-sm text-rose-200"
        >
          <AlertTriangle className="h-4 w-4 shrink-0 text-rose-400" aria-hidden="true" />
          <span>Backend unreachable ({errorMsg}). Ensure FastAPI is running on port 8001.</span>
        </div>
      )}

      {/* KPI Strip */}
      <section aria-label="Live Floor Summary" className="grid grid-cols-2 gap-3 sm:grid-cols-3 lg:grid-cols-6">
        <div className="rounded-xl border border-slate-800 bg-slate-900/70 p-3.5">
          <div className="flex items-center gap-2 text-xs text-slate-400">
            <CheckCircle2 className="h-4 w-4 text-emerald-400" aria-hidden="true" />
            Available
          </div>
          <div className="mt-1.5 font-mono text-2xl font-bold text-emerald-300">
            {availableCount}
          </div>
        </div>

        <div className="rounded-xl border border-slate-800 bg-slate-900/70 p-3.5">
          <div className="flex items-center gap-2 text-xs text-slate-400">
            <Users className="h-4 w-4 text-rose-400" aria-hidden="true" />
            Occupied
          </div>
          <div className="mt-1.5 font-mono text-2xl font-bold text-rose-300">
            {occupiedCount}
          </div>
        </div>

        <div className="rounded-xl border border-slate-800 bg-slate-900/70 p-3.5">
          <div className="flex items-center gap-2 text-xs text-slate-400">
            <Sparkles className="h-4 w-4 text-amber-400" aria-hidden="true" />
            Needs Cleaning
          </div>
          <div className="mt-1.5 font-mono text-2xl font-bold text-amber-300">
            {dirtyCount}
          </div>
        </div>

        <div className="rounded-xl border border-slate-800 bg-slate-900/70 p-3.5">
          <div className="flex items-center gap-2 text-xs text-slate-400">
            <Users className="h-4 w-4 text-sky-400" aria-hidden="true" />
            Tracked Customers
          </div>
          <div className="mt-1.5 font-mono text-2xl font-bold text-sky-300">
            {state?.active_customers ?? 0}
          </div>
        </div>

        <div className="rounded-xl border border-slate-800 bg-slate-900/70 p-3.5">
          <div className="flex items-center gap-2 text-xs text-slate-400">
            <UserCheck className="h-4 w-4 text-violet-400" aria-hidden="true" />
            Tracked Waiters
          </div>
          <div className="mt-1.5 font-mono text-2xl font-bold text-violet-300">
            {state?.active_waiters ?? 0}
          </div>
        </div>

        <div className="rounded-xl border border-slate-800 bg-slate-900/70 p-3.5">
          <div className="flex items-center gap-2 text-xs text-slate-400">
            <Camera className="h-4 w-4 text-teal-400" aria-hidden="true" />
            Active Cameras
          </div>
          <div className="mt-1.5 font-mono text-2xl font-bold text-teal-300">
            {cameras.filter((c) => c.stream_status === "running").length} / {cameras.length}
          </div>
        </div>
      </section>

      {/* Camera Feeds Grid */}
      <div
        className={`grid grid-cols-1 gap-4 ${
          viewMode === "multi" && visibleCameras.length > 1
            ? "lg:grid-cols-2"
            : ""
        }`}
      >
        {visibleCameras.map((cam) => (
          <LiveVideoFeed
            key={cam.camera_id}
            cameraId={cam.camera_id}
            cameraLabel={cam.label}
            calibrated={cam.calibrated}
            zoneCount={cam.zone_count}
            streamStatus={cam.stream_status}
            fps={cam.fps}
            activeSource={cam.source}
            activeSourceType={cam.source_type}
            videos={videos}
            onRefreshVideos={fetchVideos}
            onStreamAction={handleStreamAction}
          />
        ))}
      </div>

      {/* Unified 2D Floor Map + Canonical Table Cards */}
      <div className="grid grid-cols-1 gap-6 xl:grid-cols-12">
        <div className="xl:col-span-5">
          <FloorMap2D tables={tables} />
        </div>

        <section aria-labelledby="table-cards-heading" className="xl:col-span-7">
          <div className="mb-3 flex items-center justify-between">
            <h2 id="table-cards-heading" className="text-base font-semibold text-slate-100">
              Canonical Table Status ({tables.length})
            </h2>
            <button
              type="button"
              onClick={onGoToSetup}
              className="text-xs font-medium text-emerald-400 hover:text-emerald-300 hover:underline"
            >
              Configure Perspectives &amp; Zones &rarr;
            </button>
          </div>

          {tables.length === 0 ? (
            <div className="flex flex-col items-center justify-center rounded-2xl border border-dashed border-slate-700 bg-slate-900/40 p-8 text-center">
              <p className="text-sm font-medium text-slate-200">
                No canonical table zones configured yet.
              </p>
              <p className="mt-1 text-xs text-slate-400">
                Open Table Setup to auto-detect tables or bind zones across perspectives.
              </p>
              <button
                type="button"
                onClick={onGoToSetup}
                className="mt-4 rounded-lg bg-emerald-600 px-4 py-2 text-xs font-semibold text-white hover:bg-emerald-500"
              >
                Go to Table Setup
              </button>
            </div>
          ) : (
            <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
              {tables.map((tbl) => (
                <TableCard
                  key={tbl.table_id}
                  table={tbl}
                  cleaningBusy={cleaningId === tbl.table_id}
                  onConfirmCleaned={handleConfirmCleaned}
                />
              ))}
            </div>
          )}
        </section>
      </div>

      {/* Live Track Role Inspection & Quick Waiter Override */}
      {state?.active_tracks && state.active_tracks.length > 0 && (
        <section
          aria-labelledby="active-tracks-heading"
          className="rounded-2xl border border-slate-800 bg-slate-900/70 p-4"
        >
          <div className="mb-3 flex flex-wrap items-center justify-between gap-2">
            <h2 id="active-tracks-heading" className="text-sm font-semibold text-slate-100">
              Active Track Roles ({state.active_tracks.length})
            </h2>
            <span className="text-xs text-slate-400">
              Click a track pill to manually toggle between Customer and Waiter
            </span>
          </div>
          <div className="flex flex-wrap gap-2">
            {state.active_tracks.map((trk) => {
              const roleStyle =
                trk.role === "waiter"
                  ? "border-violet-500/40 bg-violet-500/15 text-violet-200 hover:bg-violet-500/25"
                  : trk.role === "observing"
                    ? "border-slate-700 bg-slate-800/80 text-slate-300 hover:bg-slate-700"
                    : "border-sky-500/40 bg-sky-500/15 text-sky-200 hover:bg-sky-500/25";
              return (
                <button
                  key={`${trk.camera_id}-${trk.track_id}`}
                  type="button"
                  onClick={() =>
                    void handleToggleTrackRole(trk.camera_id, trk.track_id, trk.role)
                  }
                  className={`inline-flex items-center gap-1.5 rounded-lg border px-2.5 py-1.5 font-mono text-xs transition ${roleStyle}`}
                >
                  <span className="text-[10px] uppercase opacity-75">
                    {trk.camera_id}
                  </span>
                  <strong>#{trk.track_id}</strong>
                  <span>{trk.role.toUpperCase()}</span>
                  <span className="text-[10px] opacity-80">[{trk.state}]</span>
                  {trk.table_id && (
                    <span className="rounded bg-black/30 px-1 text-[10px]">
                      {trk.table_id}
                    </span>
                  )}
                </button>
              );
            })}
          </div>
        </section>
      )}
    </div>
  );
}
