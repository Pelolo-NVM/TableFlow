import { useCallback, useEffect, useState } from "react";
import { AlertTriangle, CheckCircle2, Sparkles, UserCheck, Users } from "lucide-react";
import { apiClient, type SystemState, type VideoFileInfo } from "../api/client";
import { LiveVideoFeed } from "../components/LiveVideoFeed";
import { TableCard } from "../components/TableCard";

interface LiveMonitorPageProps {
  onGoToSetup: () => void;
}

export function LiveMonitorPage({ onGoToSetup }: LiveMonitorPageProps) {
  const [state, setState] = useState<SystemState | null>(null);
  const [videos, setVideos] = useState<VideoFileInfo[]>([]);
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

  const tables = state?.tables ?? [];
  const availableCount = tables.filter((t) => t.status === "AVAILABLE").length;
  const occupiedCount = tables.filter((t) => t.status === "OCCUPIED").length;
  const dirtyCount = tables.filter((t) => t.status === "NEEDS_CLEANING").length;

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-end justify-between gap-4">
        <div>
          <h1 className="text-2xl font-bold tracking-tight text-slate-100">
            Live Floor Monitor
          </h1>
          <p className="mt-1 text-sm text-slate-400">
            Real-time occupancy tracking, active dwell timers, waiter visits, and table turnover status.
          </p>
        </div>

        <div aria-live="polite" className="text-xs font-medium text-emerald-300">
          {statusNotice}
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
      <section aria-label="Live Floor Summary" className="grid grid-cols-2 gap-3 sm:grid-cols-3 lg:grid-cols-5">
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
      </section>

      {/* Main Split: Video Stream + Table Cards */}
      <div className="grid grid-cols-1 gap-6 xl:grid-cols-12">
        <div className="xl:col-span-7">
          <LiveVideoFeed
            streamStatus={state?.stream_status ?? "stopped"}
            fps={state?.fps ?? 0}
            activeSource={state?.source ?? null}
            activeSourceType={state?.source_type ?? null}
            videos={videos}
            onRefreshVideos={fetchVideos}
            onStreamAction={handleStreamAction}
          />
        </div>

        <section aria-labelledby="table-cards-heading" className="xl:col-span-5">
          <div className="mb-3 flex items-center justify-between">
            <h2 id="table-cards-heading" className="text-base font-semibold text-slate-100">
              Table Status ({tables.length})
            </h2>
            <button
              type="button"
              onClick={onGoToSetup}
              className="text-xs font-medium text-emerald-400 hover:text-emerald-300 hover:underline"
            >
              Edit Table Zones &rarr;
            </button>
          </div>

          {tables.length === 0 ? (
            <div className="flex flex-col items-center justify-center rounded-2xl border border-dashed border-slate-700 bg-slate-900/40 p-8 text-center">
              <p className="text-sm font-medium text-slate-200">
                No table zones configured yet.
              </p>
              <p className="mt-1 text-xs text-slate-400">
                Open Table Setup to draw polygon zones directly on the camera frame.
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
            <div className="grid grid-cols-1 gap-3 sm:grid-cols-2 xl:grid-cols-1 2xl:grid-cols-2">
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
    </div>
  );
}
