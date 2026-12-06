import { useCallback, useEffect, useState } from "react";
import {
  Bar,
  BarChart,
  CartesianGrid,
  Legend,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from "recharts";
import { Download, RefreshCw } from "lucide-react";
import {
  apiClient,
  formatDuration,
  type AnalyticsResponse,
} from "../api/client";

export function AnalyticsPage() {
  const [data, setData] = useState<AnalyticsResponse | null>(null);
  const [loading, setLoading] = useState<boolean>(true);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);

  const loadAnalytics = useCallback(async () => {
    setLoading(true);
    try {
      const res = await apiClient.getAnalytics();
      setData(res);
      setErrorMsg(null);
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : String(err));
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    loadAnalytics();
  }, [loadAnalytics]);

  const summary = data?.summary;
  const chartRows = (data?.per_table ?? []).map((row) => ({
    name: row.table_name,
    occupancy_minutes: Number((row.total_occupancy_seconds / 60).toFixed(2)),
    avg_dwell_seconds: row.avg_dwell_seconds,
    waiter_visits: row.waiter_visits,
    cleanings: row.cleanings_count,
  }));

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-end justify-between gap-4">
        <div>
          <h1 className="text-2xl font-bold tracking-tight text-slate-100">
            Floor Analytics &amp; PKM Data Export
          </h1>
          <p className="mt-1 text-sm text-slate-400">
            Occupancy duration summary, waiter service visits, cleaning turnaround, and downloadable CSV/JSON reports.
          </p>
        </div>

        <div className="flex flex-wrap items-center gap-2">
          <button
            type="button"
            onClick={loadAnalytics}
            disabled={loading}
            className="inline-flex min-h-10 items-center gap-1.5 rounded-lg border border-slate-700 bg-slate-800 px-3.5 py-2 text-xs font-medium text-slate-200 hover:bg-slate-700 disabled:opacity-50"
          >
            <RefreshCw className={`h-4 w-4 ${loading ? "animate-spin" : ""}`} aria-hidden="true" />
            Refresh
          </button>

          <a
            href={apiClient.getExportUrl("csv")}
            download="restaurant_analytics.csv"
            className="inline-flex min-h-10 items-center gap-1.5 rounded-lg bg-emerald-600 px-3.5 py-2 text-xs font-semibold text-white hover:bg-emerald-500"
          >
            <Download className="h-4 w-4" aria-hidden="true" />
            Export CSV
          </a>

          <a
            href={apiClient.getExportUrl("json")}
            download="restaurant_analytics.json"
            className="inline-flex min-h-10 items-center gap-1.5 rounded-lg bg-sky-600 px-3.5 py-2 text-xs font-semibold text-white hover:bg-sky-500"
          >
            <Download className="h-4 w-4" aria-hidden="true" />
            Export JSON
          </a>
        </div>
      </div>

      {errorMsg && (
        <div
          role="alert"
          className="rounded-xl border border-rose-500/40 bg-rose-500/10 px-4 py-3 text-sm text-rose-200"
        >
          {errorMsg}
        </div>
      )}

      {/* Summary KPIs */}
      <section aria-label="Analytics Summary" className="grid grid-cols-2 gap-3 sm:grid-cols-3 lg:grid-cols-6">
        <div className="rounded-xl border border-slate-800 bg-slate-900/70 p-3.5">
          <div className="text-xs text-slate-400">Total Sessions</div>
          <div className="mt-1 font-mono text-xl font-bold text-slate-100">
            {summary?.total_sessions ?? 0}
          </div>
        </div>
        <div className="rounded-xl border border-slate-800 bg-slate-900/70 p-3.5">
          <div className="text-xs text-slate-400">Total Occupancy</div>
          <div className="mt-1 font-mono text-xl font-bold text-emerald-300">
            {formatDuration(summary?.total_occupancy_seconds ?? 0)}
          </div>
        </div>
        <div className="rounded-xl border border-slate-800 bg-slate-900/70 p-3.5">
          <div className="text-xs text-slate-400">Avg Dwell Time</div>
          <div className="mt-1 font-mono text-xl font-bold text-sky-300">
            {formatDuration(summary?.avg_dwell_seconds ?? 0)}
          </div>
        </div>
        <div className="rounded-xl border border-slate-800 bg-slate-900/70 p-3.5">
          <div className="text-xs text-slate-400">Waiter Visits</div>
          <div className="mt-1 font-mono text-xl font-bold text-violet-300">
            {summary?.total_waiter_visits ?? 0}
          </div>
        </div>
        <div className="rounded-xl border border-slate-800 bg-slate-900/70 p-3.5">
          <div className="text-xs text-slate-400">Cleanings Logged</div>
          <div className="mt-1 font-mono text-xl font-bold text-amber-300">
            {summary?.total_cleanings ?? 0}
          </div>
        </div>
        <div className="rounded-xl border border-slate-800 bg-slate-900/70 p-3.5">
          <div className="text-xs text-slate-400">Avg Cleaning Lag</div>
          <div className="mt-1 font-mono text-xl font-bold text-slate-200">
            {formatDuration(summary?.avg_cleaning_seconds ?? 0)}
          </div>
        </div>
      </section>

      {/* Charts */}
      <div className="grid grid-cols-1 gap-6 lg:grid-cols-2">
        <section
          aria-labelledby="occ-chart-heading"
          className="rounded-2xl border border-slate-800 bg-slate-900/70 p-4"
        >
          <h2 id="occ-chart-heading" className="mb-4 text-sm font-semibold text-slate-100">
            Occupancy Duration per Table (Minutes)
          </h2>
          <div className="h-72 w-full">
            <ResponsiveContainer width="100%" height="100%">
              <BarChart data={chartRows}>
                <CartesianGrid strokeDasharray="3 3" stroke="#1e293b" />
                <XAxis dataKey="name" stroke="#94a3b8" fontSize={12} />
                <YAxis stroke="#94a3b8" fontSize={12} />
                <Tooltip
                  contentStyle={{
                    backgroundColor: "#0f172a",
                    borderColor: "#334155",
                    color: "#f8fafc",
                  }}
                />
                <Legend />
                <Bar
                  dataKey="occupancy_minutes"
                  name="Occupancy (min)"
                  fill="#10b981"
                  radius={[6, 6, 0, 0]}
                />
              </BarChart>
            </ResponsiveContainer>
          </div>
        </section>

        <section
          aria-labelledby="waiter-chart-heading"
          className="rounded-2xl border border-slate-800 bg-slate-900/70 p-4"
        >
          <h2 id="waiter-chart-heading" className="mb-4 text-sm font-semibold text-slate-100">
            Waiter Visits &amp; Cleaning Turnovers per Table
          </h2>
          <div className="h-72 w-full">
            <ResponsiveContainer width="100%" height="100%">
              <BarChart data={chartRows}>
                <CartesianGrid strokeDasharray="3 3" stroke="#1e293b" />
                <XAxis dataKey="name" stroke="#94a3b8" fontSize={12} />
                <YAxis stroke="#94a3b8" fontSize={12} allowDecimals={false} />
                <Tooltip
                  contentStyle={{
                    backgroundColor: "#0f172a",
                    borderColor: "#334155",
                    color: "#f8fafc",
                  }}
                />
                <Legend />
                <Bar
                  dataKey="waiter_visits"
                  name="Waiter Visits"
                  fill="#a855f7"
                  radius={[6, 6, 0, 0]}
                />
                <Bar
                  dataKey="cleanings"
                  name="Cleanings"
                  fill="#f59e0b"
                  radius={[6, 6, 0, 0]}
                />
              </BarChart>
            </ResponsiveContainer>
          </div>
        </section>
      </div>

      {/* Per-table Summary Table */}
      <section className="rounded-2xl border border-slate-800 bg-slate-900/70 p-4">
        <h2 id="per-table-heading" className="mb-3 text-sm font-semibold text-slate-100">
          Per-Table Metrics Breakdown
        </h2>
        <div
          tabIndex={0}
          role="region"
          aria-labelledby="per-table-heading"
          className="max-h-96 overflow-auto rounded-xl border border-slate-800"
        >
          <table className="w-full border-collapse text-left text-xs">
            <caption className="sr-only">Per-table occupancy and waiter metrics</caption>
            <thead className="sticky top-0 z-10 bg-slate-950 text-slate-300">
              <tr>
                <th scope="col" className="border-b border-slate-800 px-4 py-3 font-semibold">
                  Table
                </th>
                <th scope="col" className="border-b border-slate-800 px-4 py-3 font-semibold">
                  Sessions
                </th>
                <th scope="col" className="border-b border-slate-800 px-4 py-3 font-semibold">
                  Total Occupancy
                </th>
                <th scope="col" className="border-b border-slate-800 px-4 py-3 font-semibold">
                  Avg Dwell
                </th>
                <th scope="col" className="border-b border-slate-800 px-4 py-3 font-semibold">
                  Waiter Visits
                </th>
                <th scope="col" className="border-b border-slate-800 px-4 py-3 font-semibold">
                  Cleanings
                </th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-800/80 text-slate-200">
              {(data?.per_table ?? []).length === 0 ? (
                <tr>
                  <td colSpan={6} className="px-4 py-6 text-center text-slate-400">
                    No analytics records yet. Run a video stream with configured table zones.
                  </td>
                </tr>
              ) : (
                data?.per_table.map((row) => (
                  <tr key={row.table_id} className="hover:bg-slate-800/40">
                    <th scope="row" className="px-4 py-2.5 font-medium text-slate-100">
                      {row.table_name} <span className="font-mono text-slate-400">({row.table_id})</span>
                    </th>
                    <td className="px-4 py-2.5 font-mono">{row.session_count}</td>
                    <td className="px-4 py-2.5 font-mono text-emerald-300">
                      {formatDuration(row.total_occupancy_seconds)}
                    </td>
                    <td className="px-4 py-2.5 font-mono">
                      {formatDuration(row.avg_dwell_seconds)}
                    </td>
                    <td className="px-4 py-2.5 font-mono text-violet-300">
                      {row.waiter_visits}
                    </td>
                    <td className="px-4 py-2.5 font-mono text-amber-300">
                      {row.cleanings_count}
                    </td>
                  </tr>
                ))
              )}
            </tbody>
          </table>
        </div>
      </section>

      {/* Recent Occupancy Sessions Table */}
      <section className="rounded-2xl border border-slate-800 bg-slate-900/70 p-4">
        <h2 id="recent-sessions-heading" className="mb-3 text-sm font-semibold text-slate-100">
          Recent Occupancy Sessions
        </h2>
        <div
          tabIndex={0}
          role="region"
          aria-labelledby="recent-sessions-heading"
          className="max-h-80 overflow-auto rounded-xl border border-slate-800"
        >
          <table className="w-full border-collapse text-left text-xs">
            <caption className="sr-only">Recent completed customer occupancy sessions</caption>
            <thead className="sticky top-0 z-10 bg-slate-950 text-slate-300">
              <tr>
                <th scope="col" className="border-b border-slate-800 px-4 py-3 font-semibold">
                  ID
                </th>
                <th scope="col" className="border-b border-slate-800 px-4 py-3 font-semibold">
                  Table
                </th>
                <th scope="col" className="border-b border-slate-800 px-4 py-3 font-semibold">
                  Track ID
                </th>
                <th scope="col" className="border-b border-slate-800 px-4 py-3 font-semibold">
                  Duration
                </th>
                <th scope="col" className="border-b border-slate-800 px-4 py-3 font-semibold">
                  Ended (UTC)
                </th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-800/80 text-slate-200">
              {(data?.recent_sessions ?? []).length === 0 ? (
                <tr>
                  <td colSpan={5} className="px-4 py-6 text-center text-slate-400">
                    No completed occupancy sessions recorded yet.
                  </td>
                </tr>
              ) : (
                data?.recent_sessions.map((s) => (
                  <tr key={s.id} className="hover:bg-slate-800/40">
                    <td className="px-4 py-2.5 font-mono text-slate-400">#{s.id}</td>
                    <th scope="row" className="px-4 py-2.5 font-medium text-slate-100">
                      {s.table_name}
                    </th>
                    <td className="px-4 py-2.5 font-mono text-sky-300">#{s.track_id}</td>
                    <td className="px-4 py-2.5 font-mono text-emerald-300">
                      {formatDuration(s.duration_seconds)}
                    </td>
                    <td className="px-4 py-2.5 font-mono text-slate-400">{s.end_iso}</td>
                  </tr>
                ))
              )}
            </tbody>
          </table>
        </div>
      </section>
    </div>
  );
}
