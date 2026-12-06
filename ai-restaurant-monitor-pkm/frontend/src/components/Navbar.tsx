import { Activity, BarChart3, Camera, Cpu, LayoutGrid, PenTool } from "lucide-react";
import type { HealthInfo } from "../api/client";

export type AppPage = "monitor" | "setup" | "analytics";

interface NavbarProps {
  activePage: AppPage;
  onNavigate: (page: AppPage) => void;
  health: HealthInfo | null;
  backendOnline: boolean;
}

const NAV_ITEMS: { id: AppPage; label: string; icon: typeof LayoutGrid }[] = [
  { id: "monitor", label: "Live Monitor", icon: LayoutGrid },
  { id: "setup", label: "Table Setup", icon: PenTool },
  { id: "analytics", label: "Analytics & Export", icon: BarChart3 },
];

export function Navbar({ activePage, onNavigate, health, backendOnline }: NavbarProps) {
  return (
    <header className="sticky top-0 z-30 border-b border-slate-800/90 bg-slate-950/90 backdrop-blur-md">
      <div className="mx-auto flex max-w-7xl flex-wrap items-center justify-between gap-4 px-4 py-3 sm:px-6">
        <div className="flex items-center gap-3">
          <div className="flex h-10 w-10 items-center justify-center rounded-xl bg-emerald-500/15 text-emerald-400 ring-1 ring-emerald-500/30">
            <Camera className="h-5 w-5" aria-hidden="true" />
          </div>
          <div>
            <div className="text-base font-semibold tracking-tight text-slate-100">
              TableFlow PKM
            </div>
            <p className="text-xs text-slate-400">
              AI Restaurant CCTV Monitoring &amp; Floor Analytics
            </p>
          </div>
        </div>

        <nav aria-label="Primary" className="flex flex-wrap items-center gap-1.5">
          {NAV_ITEMS.map((item) => {
            const Icon = item.icon;
            const isActive = activePage === item.id;
            return (
              <button
                key={item.id}
                type="button"
                aria-current={isActive ? "page" : undefined}
                onClick={() => onNavigate(item.id)}
                className={`inline-flex min-h-10 items-center gap-2 rounded-lg px-3.5 py-2 text-sm font-medium transition focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-emerald-400 ${
                  isActive
                    ? "bg-emerald-500/15 text-emerald-300 ring-1 ring-emerald-400/50 shadow-sm"
                    : "text-slate-300 hover:bg-slate-800/80 hover:text-white"
                }`}
              >
                <Icon className="h-4 w-4" aria-hidden="true" />
                <span>{item.label}</span>
              </button>
            );
          })}
        </nav>

        <div className="flex items-center gap-2 text-xs">
          <span
            className={`inline-flex items-center gap-1.5 rounded-full px-2.5 py-1 font-medium ring-1 ${
              backendOnline
                ? "bg-emerald-500/10 text-emerald-300 ring-emerald-500/30"
                : "bg-rose-500/10 text-rose-300 ring-rose-500/30"
            }`}
          >
            <Activity className="h-3.5 w-3.5" aria-hidden="true" />
            {backendOnline ? "API Online" : "API Offline"}
          </span>
          {health && (
            <span className="inline-flex items-center gap-1.5 rounded-full bg-slate-900 px-2.5 py-1 font-mono text-slate-300 ring-1 ring-slate-700">
              <Cpu className="h-3.5 w-3.5 text-sky-400" aria-hidden="true" />
              {health.device.toUpperCase()} · {health.model}
            </span>
          )}
        </div>
      </div>
    </header>
  );
}
