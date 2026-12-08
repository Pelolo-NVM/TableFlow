import { Map } from "lucide-react";
import { formatDuration, type TableState } from "../api/client";

interface FloorMap2DProps {
  tables: TableState[];
}

const STATUS_STYLE = {
  AVAILABLE: { fill: "rgba(16, 185, 129, 0.22)", stroke: "#10b981" },
  OCCUPIED: { fill: "rgba(244, 63, 94, 0.28)", stroke: "#f43f5e" },
  NEEDS_CLEANING: { fill: "rgba(245, 158, 11, 0.28)", stroke: "#f59e0b" },
} as const;

export function FloorMap2D({ tables }: FloorMap2DProps) {
  const validTables = tables.filter(
    (t) => t.floor_points && t.floor_points.length >= 3
  );

  return (
    <section
      aria-labelledby="floor-map-heading"
      className="rounded-2xl border border-slate-800 bg-slate-900/70 p-4"
    >
      <div className="mb-3 flex flex-wrap items-center justify-between gap-2">
        <div className="flex items-center gap-2">
          <Map className="h-4 w-4 text-sky-400" aria-hidden="true" />
          <h2 id="floor-map-heading" className="text-sm font-semibold text-slate-100">
            Unified 2D Floor Map (Canonical Global Table Index)
          </h2>
        </div>
        <span className="text-[11px] text-slate-400">
          Multi-perspective fused positions
        </span>
      </div>

      {validTables.length === 0 ? (
        <div className="flex h-44 items-center justify-center rounded-xl border border-dashed border-slate-800 bg-slate-950/70 text-xs text-slate-400">
          No canonical floor zones configured yet.
        </div>
      ) : (
        <div className="overflow-hidden rounded-xl border border-slate-800 bg-slate-950">
          <svg
            viewBox="0 0 1000 560"
            role="img"
            aria-label="Unified 2D restaurant floor map showing canonical global table statuses"
            className="block h-auto w-full"
          >
            {/* Subtle blueprint grid */}
            {Array.from({ length: 10 }, (_, idx) => (
              <line
                key={`vx-${idx}`}
                x1={(idx + 1) * 100}
                y1={0}
                x2={(idx + 1) * 100}
                y2={560}
                stroke="#1e293b"
                strokeWidth="1"
              />
            ))}
            {Array.from({ length: 5 }, (_, idx) => (
              <line
                key={`hy-${idx}`}
                x1={0}
                y1={(idx + 1) * 100}
                x2={1000}
                y2={(idx + 1) * 100}
                stroke="#1e293b"
                strokeWidth="1"
              />
            ))}

            {validTables.map((t) => {
              const pts = t.floor_points
                .map(([nx, ny]) => `${(nx * 1000).toFixed(1)},${(ny * 560).toFixed(1)}`)
                .join(" ");
              const cx =
                (t.floor_points.reduce((acc, p) => acc + p[0], 0) /
                  t.floor_points.length) *
                1000;
              const cy =
                (t.floor_points.reduce((acc, p) => acc + p[1], 0) /
                  t.floor_points.length) *
                560;
              const style = STATUS_STYLE[t.status];

              return (
                <g key={t.table_id}>
                  <polygon
                    points={pts}
                    fill={style.fill}
                    stroke={style.stroke}
                    strokeWidth="2.5"
                  />
                  <text
                    x={cx}
                    y={cy - 8}
                    textAnchor="middle"
                    fill="#f8fafc"
                    fontSize="16"
                    fontWeight="700"
                    fontFamily="monospace"
                  >
                    {t.table_id} ({t.occupant_count})
                  </text>
                  <text
                    x={cx}
                    y={cy + 12}
                    textAnchor="middle"
                    fill="#cbd5e1"
                    fontSize="12"
                    fontFamily="monospace"
                  >
                    {formatDuration(t.live_occupied_seconds)}
                  </text>
                  {t.observed_by_cameras.length > 0 && (
                    <text
                      x={cx}
                      y={cy + 28}
                      textAnchor="middle"
                      fill="#7dd3fc"
                      fontSize="11"
                      fontFamily="monospace"
                    >
                      [{t.observed_by_cameras.join("+")}]
                    </text>
                  )}
                </g>
              );
            })}
          </svg>
        </div>
      )}
    </section>
  );
}
