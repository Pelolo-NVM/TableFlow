import { useEffect, useState } from "react";
import { apiClient, type HealthInfo } from "./api/client";
import { Navbar, type AppPage } from "./components/Navbar";
import { AnalyticsPage } from "./pages/AnalyticsPage";
import { LiveMonitorPage } from "./pages/LiveMonitorPage";
import { TableSetupPage } from "./pages/TableSetupPage";

const PAGE_TITLES: Record<AppPage, string> = {
  monitor: "Live Monitor | TableFlow PKM",
  setup: "Table Setup | TableFlow PKM",
  analytics: "Analytics & Export | TableFlow PKM",
};

export function App() {
  const [page, setPage] = useState<AppPage>("monitor");
  const [health, setHealth] = useState<HealthInfo | null>(null);
  const [online, setOnline] = useState<boolean>(false);

  useEffect(() => {
    document.title = PAGE_TITLES[page];
  }, [page]);

  useEffect(() => {
    let active = true;
    async function pollHealth() {
      try {
        const res = await apiClient.getHealth();
        if (active) {
          setHealth(res);
          setOnline(true);
        }
      } catch {
        if (active) setOnline(false);
      }
    }
    pollHealth();
    const id = window.setInterval(pollHealth, 5000);
    return () => {
      active = false;
      window.clearInterval(id);
    };
  }, []);

  return (
    <div className="min-h-screen bg-slate-950 text-slate-100">
      <Navbar
        activePage={page}
        onNavigate={setPage}
        health={health}
        backendOnline={online}
      />
      <main className="mx-auto max-w-7xl px-4 py-6 sm:px-6">
        {page === "monitor" && (
          <LiveMonitorPage onGoToSetup={() => setPage("setup")} />
        )}
        {page === "setup" && <TableSetupPage />}
        {page === "analytics" && <AnalyticsPage />}
      </main>
    </div>
  );
}

export default App;
