import { Camera, CheckCircle2, Clock, Sparkles, UserCheck, Users } from "lucide-react";
import { formatDuration, type TableState } from "../api/client";

interface TableCardProps {
  table: TableState;
  onConfirmCleaned: (tableId: string) => Promise<void>;
  cleaningBusy: boolean;
}

const STATUS_META = {
  AVAILABLE: {
    label: "AVAILABLE",
    badge: "bg-emerald-500/15 text-emerald-300 ring-emerald-500/40",
    cardBorder: "border-emerald-500/25",
    accentBar: "bg-emerald-500",
  },
  OCCUPIED: {
    label: "OCCUPIED",
    badge: "bg-rose-500/15 text-rose-300 ring-rose-500/40",
    cardBorder: "border-rose-500/40",
    accentBar: "bg-rose-500",
  },
  NEEDS_CLEANING: {
    label: "NEEDS CLEANING",
    badge: "bg-amber-500/20 text-amber-300 ring-amber-400/50",
    cardBorder: "border-amber-500/50",
    accentBar: "bg-amber-400",
  },
} as const;

export function TableCard({
  table,
  onConfirmCleaned,
  cleaningBusy,
}: TableCardProps) {
  const meta = STATUS_META[table.status];

  return (
    <article
      className={`relative flex flex-col justify-between overflow-hidden rounded-xl border bg-slate-900/80 p-4 shadow transition ${meta.cardBorder}`}
    >
      <div className={`absolute inset-x-0 top-0 h-1 ${meta.accentBar}`} />

      <div>
        <div className="flex items-start justify-between gap-2">
          <div>
            <h3 className="text-base font-semibold text-slate-100">
              {table.table_name}
            </h3>
            <p className="font-mono text-xs text-slate-400">
              Global ID: {table.table_id} · Cap {table.capacity}
            </p>
          </div>
          <span
            className={`inline-flex items-center rounded-full px-2.5 py-0.5 text-[11px] font-bold tracking-wide ring-1 ${meta.badge}`}
          >
            {meta.label}
          </span>
        </div>

        {table.observed_by_cameras && table.observed_by_cameras.length > 0 && (
          <div className="mt-2 flex flex-wrap items-center gap-1.5">
            <Camera className="h-3 w-3 text-slate-400" aria-hidden="true" />
            {table.observed_by_cameras.map((cam) => (
              <span
                key={cam}
                className="rounded bg-slate-800 px-1.5 py-0.5 font-mono text-[10px] uppercase text-sky-300 ring-1 ring-slate-700"
              >
                {cam}
              </span>
            ))}
          </div>
        )}

        <dl className="mt-3 grid grid-cols-2 gap-2.5 text-xs">
          <div className="rounded-lg bg-slate-950/80 p-2.5 ring-1 ring-slate-800">
            <dt className="flex items-center gap-1 text-slate-400">
              <Clock className="h-3.5 w-3.5 text-sky-400" aria-hidden="true" />
              Live Occupied
            </dt>
            <dd className="mt-1 font-mono text-sm font-semibold text-slate-100">
              {formatDuration(table.live_occupied_seconds)}
            </dd>
            {table.status === "OCCUPIED" && (
              <dd className="mt-0.5 font-mono text-[11px] text-rose-300">
                Session: {formatDuration(table.current_session_seconds)}
              </dd>
            )}
          </div>

          <div className="rounded-lg bg-slate-950/80 p-2.5 ring-1 ring-slate-800">
            <dt className="flex items-center gap-1 text-slate-400">
              <Users className="h-3.5 w-3.5 text-emerald-400" aria-hidden="true" />
              Seated Guests
            </dt>
            <dd className="mt-1 font-mono text-sm font-semibold text-slate-100">
              {table.occupant_count} / {table.capacity}
            </dd>
            {table.occupant_track_ids.length > 0 && (
              <dd className="mt-0.5 truncate font-mono text-[11px] text-slate-400">
                Tracks: {table.occupant_track_ids.map((id) => `#${id}`).join(", ")}
              </dd>
            )}
          </div>
        </dl>
      </div>

      <div className="mt-3 flex items-center justify-between gap-2 border-t border-slate-800/80 pt-3">
        <div className="inline-flex items-center gap-1.5 text-xs text-slate-300">
          <UserCheck className="h-4 w-4 text-violet-400" aria-hidden="true" />
          <span>
            Waiter Visits:{" "}
            <strong className="font-mono text-slate-100">{table.waiter_visits}</strong>
          </span>
        </div>

        {table.status === "NEEDS_CLEANING" ? (
          <button
            type="button"
            disabled={cleaningBusy}
            onClick={() => onConfirmCleaned(table.table_id)}
            className="inline-flex min-h-9 items-center gap-1.5 rounded-lg bg-amber-500 px-3 py-1.5 text-xs font-semibold text-slate-950 shadow-sm transition hover:bg-amber-400 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-amber-300 disabled:opacity-50"
          >
            <Sparkles className="h-3.5 w-3.5" aria-hidden="true" />
            Confirm Cleaned
          </button>
        ) : (
          <span className="inline-flex items-center gap-1 text-xs text-slate-500">
            <CheckCircle2 className="h-3.5 w-3.5" aria-hidden="true" />
            {table.status === "AVAILABLE" ? "Ready" : "In Use"}
          </span>
        )}
      </div>
    </article>
  );
}
