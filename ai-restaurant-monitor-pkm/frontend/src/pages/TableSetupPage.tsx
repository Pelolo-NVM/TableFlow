import { useCallback, useEffect, useState } from "react";
import {
  Check,
  Plus,
  RefreshCw,
  Save,
  Sparkles,
  Square,
  Trash2,
  Undo2,
  X,
} from "lucide-react";
import { apiClient, type TableZone } from "../api/client";
import { PolygonCanvas, type DrawTool } from "../components/PolygonCanvas";

export function TableSetupPage() {
  const [zones, setZones] = useState<TableZone[]>([]);
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [snapshotUrl, setSnapshotUrl] = useState<string>(() =>
    apiClient.getSnapshotUrl()
  );
  const [isDrawing, setIsDrawing] = useState<boolean>(false);
  const [drawTool, setDrawTool] = useState<DrawTool>("rectangle");
  const [draftPoints, setDraftPoints] = useState<[number, number][]>([]);
  const [saving, setSaving] = useState<boolean>(false);
  const [detecting, setDetecting] = useState<boolean>(false);
  const [dirty, setDirty] = useState<boolean>(false);
  const [notice, setNotice] = useState<string>("");
  const [errorMsg, setErrorMsg] = useState<string | null>(null);

  // Load zones only once on mount (do NOT depend on selectedId, or selection changes wipe drafts!)
  const loadZones = useCallback(async () => {
    try {
      const res = await apiClient.getZones();
      setZones(res.zones);
      setSelectedId((prev) =>
        prev && res.zones.some((z) => z.id === prev)
          ? prev
          : res.zones[0]?.id ?? null
      );
      setDirty(false);
      setErrorMsg(null);
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : String(err));
    }
  }, []);

  useEffect(() => {
    loadZones();
  }, [loadZones]);

  async function persistZones(nextZones: TableZone[], message: string) {
    const ids = nextZones.map((z) => z.id.trim());
    if (ids.some((id) => !id)) {
      setErrorMsg("All table zones must have a non-empty Table ID.");
      return;
    }
    if (new Set(ids).size !== ids.length) {
      setErrorMsg("Table IDs must be unique.");
      return;
    }

    setSaving(true);
    setErrorMsg(null);
    try {
      const cleaned = nextZones.map((z) => ({
        ...z,
        id: z.id.trim(),
        name: z.name.trim() || z.id.trim(),
        capacity: Math.max(1, Number(z.capacity) || 4),
      }));
      const res = await apiClient.saveZones(cleaned);
      setZones(res.zones);
      setDirty(false);
      setNotice(message);
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : String(err));
    } finally {
      setSaving(false);
    }
  }

  function handleStartDrawing(tool: DrawTool) {
    setDrawTool(tool);
    setIsDrawing(true);
    setDraftPoints([]);
    setSelectedId(null);
    setErrorMsg(null);
    setNotice(
      tool === "rectangle"
        ? "Click and drag on the camera frame to draw a table rectangle."
        : "Click corners on the frame (min 3). Right-click to undo; double-click or click first point to finish."
    );
  }

  function handleAddDraftPoint(pt: [number, number]) {
    setDraftPoints((prev) => [...prev, pt]);
  }

  function handleUndoDraftPoint() {
    setDraftPoints((prev) => prev.slice(0, -1));
  }

  function handleFinishDraft(overridePoints?: [number, number][]) {
    const pts = overridePoints ?? draftPoints;
    if (pts.length < 3) {
      setErrorMsg("A table polygon needs at least 3 vertices.");
      return;
    }
    const nextNum = zones.length + 1;
    let idx = nextNum;
    let candidateId = `T${idx}`;
    while (zones.some((z) => z.id === candidateId)) {
      idx += 1;
      candidateId = `T${idx}`;
    }

    const newZone: TableZone = {
      id: candidateId,
      name: `Table ${idx}`,
      capacity: 4,
      points: pts,
    };
    const nextZones = [...zones, newZone];
    setZones(nextZones);
    setSelectedId(newZone.id);
    setIsDrawing(false);
    setDraftPoints([]);
    setErrorMsg(null);
    void persistZones(
      nextZones,
      `Saved ${newZone.name} (${newZone.id}) and reloaded CV zones.`
    );
  }

  function handleCancelDrawing() {
    setIsDrawing(false);
    setDraftPoints([]);
    setNotice("Drawing cancelled.");
  }

  function handleMoveVertex(
    zoneId: string,
    vertexIndex: number,
    pt: [number, number]
  ) {
    setDirty(true);
    setZones((prev) =>
      prev.map((z) => {
        if (z.id !== zoneId) return z;
        const nextPts = [...z.points];
        nextPts[vertexIndex] = pt;
        return { ...z, points: nextPts };
      })
    );
  }

  function handleCommitVertexDrag() {
    void persistZones(zones, "Updated table boundary and reloaded CV logic.");
  }

  function handleUpdateZoneField(
    zoneId: string,
    field: "id" | "name" | "capacity",
    value: string | number
  ) {
    setDirty(true);
    setZones((prev) =>
      prev.map((z) => {
        if (z.id !== zoneId) return z;
        return { ...z, [field]: value };
      })
    );
    if (field === "id" && selectedId === zoneId) {
      setSelectedId(String(value));
    }
  }

  function handleDeleteZone(zoneId: string) {
    const nextZones = zones.filter((z) => z.id !== zoneId);
    setZones(nextZones);
    if (selectedId === zoneId) {
      setSelectedId(nextZones[0]?.id ?? null);
    }
    void persistZones(nextZones, `Deleted zone ${zoneId} and updated CV logic.`);
  }

  async function handleAutoDetect() {
    setDetecting(true);
    setErrorMsg(null);
    try {
      const res = await apiClient.autoDetectZones();
      setZones(res.zones);
      setSelectedId(res.zones[0]?.id ?? null);
      setDirty(false);
      setSnapshotUrl(apiClient.getSnapshotUrl());
      setNotice(res.message);
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : String(err));
    } finally {
      setDetecting(false);
    }
  }

  const selectedZone = zones.find((z) => z.id === selectedId) || null;

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-end justify-between gap-4">
        <div>
          <h1 className="text-2xl font-bold tracking-tight text-slate-100">
            Browser-based Table Setup
          </h1>
          <p className="mt-1 text-sm text-slate-400">
            Auto-detect tables or draw/edit normalized (0.0–1.0) polygon zones over the camera snapshot.
          </p>
        </div>

        <div className="flex flex-wrap items-center gap-2">
          <button
            type="button"
            disabled={detecting}
            onClick={handleAutoDetect}
            className="inline-flex min-h-10 items-center gap-1.5 rounded-lg bg-violet-600 px-3.5 py-2 text-xs font-semibold text-white shadow hover:bg-violet-500 disabled:opacity-50"
          >
            <Sparkles className="h-4 w-4" aria-hidden="true" />
            {detecting ? "Detecting..." : "Auto-Detect Tables"}
          </button>

          <button
            type="button"
            onClick={() => setSnapshotUrl(apiClient.getSnapshotUrl())}
            className="inline-flex min-h-10 items-center gap-1.5 rounded-lg border border-slate-700 bg-slate-800 px-3.5 py-2 text-xs font-medium text-slate-200 hover:bg-slate-700"
          >
            <RefreshCw className="h-4 w-4" aria-hidden="true" />
            Refresh Snapshot
          </button>

          <button
            type="button"
            disabled={saving}
            onClick={() =>
              void persistZones(
                zones,
                `Saved ${zones.length} normalized table zone(s) to zones.json.`
              )
            }
            className="inline-flex min-h-10 items-center gap-1.5 rounded-lg bg-emerald-600 px-4 py-2 text-xs font-semibold text-white shadow hover:bg-emerald-500 disabled:opacity-50"
          >
            <Save className="h-4 w-4" aria-hidden="true" />
            {saving ? "Saving..." : dirty ? "Save Changes*" : "Save Zones"}
          </button>
        </div>
      </div>

      <div aria-live="polite" className="min-h-5 text-xs font-medium text-emerald-300">
        {notice}
      </div>

      {errorMsg && (
        <div
          role="alert"
          className="rounded-xl border border-rose-500/40 bg-rose-500/10 px-4 py-3 text-sm text-rose-200"
        >
          {errorMsg}
        </div>
      )}

      <div className="grid grid-cols-1 gap-6 lg:grid-cols-12">
        <section aria-labelledby="canvas-heading" className="space-y-3 lg:col-span-8">
          <div className="flex flex-wrap items-center justify-between gap-2 rounded-xl border border-slate-800 bg-slate-900/70 px-4 py-2.5">
            <h2 id="canvas-heading" className="text-sm font-semibold text-slate-200">
              Zone Drawing Canvas
            </h2>
            <div className="flex flex-wrap items-center gap-2">
              {!isDrawing ? (
                <>
                  <button
                    type="button"
                    onClick={() => handleStartDrawing("rectangle")}
                    className="inline-flex min-h-9 items-center gap-1.5 rounded-lg bg-sky-600 px-3 py-1.5 text-xs font-semibold text-white hover:bg-sky-500"
                  >
                    <Square className="h-3.5 w-3.5" aria-hidden="true" />
                    Draw Table Box
                  </button>
                  <button
                    type="button"
                    onClick={() => handleStartDrawing("polygon")}
                    className="inline-flex min-h-9 items-center gap-1.5 rounded-lg border border-sky-500/50 bg-sky-500/15 px-3 py-1.5 text-xs font-semibold text-sky-200 hover:bg-sky-500/25"
                  >
                    <Plus className="h-3.5 w-3.5" aria-hidden="true" />
                    Draw Polygon
                  </button>
                </>
              ) : (
                <>
                  {drawTool === "polygon" && (
                    <>
                      <button
                        type="button"
                        disabled={draftPoints.length === 0}
                        onClick={handleUndoDraftPoint}
                        className="inline-flex min-h-9 items-center gap-1 rounded-lg border border-slate-700 bg-slate-800 px-2.5 py-1.5 text-xs text-slate-200 hover:bg-slate-700 disabled:opacity-40"
                      >
                        <Undo2 className="h-3.5 w-3.5" aria-hidden="true" />
                        Undo Point
                      </button>
                      <button
                        type="button"
                        disabled={draftPoints.length < 3}
                        onClick={() => handleFinishDraft()}
                        className="inline-flex min-h-9 items-center gap-1 rounded-lg bg-emerald-600 px-3 py-1.5 text-xs font-semibold text-white hover:bg-emerald-500 disabled:opacity-40"
                      >
                        <Check className="h-3.5 w-3.5" aria-hidden="true" />
                        Finish Polygon ({draftPoints.length} pts)
                      </button>
                    </>
                  )}
                  <button
                    type="button"
                    onClick={handleCancelDrawing}
                    className="inline-flex min-h-9 items-center gap-1 rounded-lg bg-rose-600/80 px-2.5 py-1.5 text-xs font-semibold text-white hover:bg-rose-500"
                  >
                    <X className="h-3.5 w-3.5" aria-hidden="true" />
                    Cancel
                  </button>
                </>
              )}
            </div>
          </div>

          <PolygonCanvas
            snapshotUrl={snapshotUrl}
            zones={zones}
            selectedZoneId={selectedId}
            draftPoints={draftPoints}
            isDrawing={isDrawing}
            drawTool={drawTool}
            onSelectZone={setSelectedId}
            onAddDraftPoint={handleAddDraftPoint}
            onUndoDraftPoint={handleUndoDraftPoint}
            onFinishDraft={handleFinishDraft}
            onMoveVertex={handleMoveVertex}
            onCommitVertexDrag={handleCommitVertexDrag}
          />
          <p className="text-xs text-slate-400">
            Tip: Make sure each table zone covers both the tabletop and surrounding chairs so seated customers&apos; body centroids fall inside the zone.
          </p>
        </section>

        <aside aria-labelledby="zones-list-heading" className="space-y-4 lg:col-span-4">
          <div className="rounded-2xl border border-slate-800 bg-slate-900/70 p-4">
            <h2 id="zones-list-heading" className="text-sm font-semibold text-slate-100">
              Configured Tables ({zones.length})
            </h2>

            {zones.length === 0 ? (
              <p className="mt-3 text-xs text-slate-400">
                No zones defined. Click &ldquo;Auto-Detect Tables&rdquo; or &ldquo;Draw Table Box&rdquo; to create zones.
              </p>
            ) : (
              <ul className="mt-3 space-y-2">
                {zones.map((z) => {
                  const active = z.id === selectedId;
                  return (
                    <li
                      key={z.id}
                      className={`flex items-center justify-between gap-2 rounded-lg border px-3 py-2 text-xs transition ${
                        active
                          ? "border-emerald-500/60 bg-emerald-500/10 text-emerald-200"
                          : "border-slate-800 bg-slate-950/60 text-slate-300 hover:border-slate-700"
                      }`}
                    >
                      <button
                        type="button"
                        onClick={() => setSelectedId(z.id)}
                        className="flex flex-1 flex-col text-left"
                      >
                        <span className="font-semibold">{z.name}</span>
                        <span className="font-mono text-[11px] text-slate-400">
                          {z.id} · {z.points.length} vertices · Cap {z.capacity}
                        </span>
                      </button>
                      <button
                        type="button"
                        onClick={() => handleDeleteZone(z.id)}
                        aria-label={`Delete ${z.name}`}
                        className="rounded p-1.5 text-slate-400 hover:bg-rose-500/15 hover:text-rose-400"
                      >
                        <Trash2 className="h-4 w-4" aria-hidden="true" />
                      </button>
                    </li>
                  );
                })}
              </ul>
            )}
          </div>

          {selectedZone && (
            <div className="rounded-2xl border border-slate-800 bg-slate-900/70 p-4">
              <h3 className="text-sm font-semibold text-slate-100">
                Edit Selected Zone
              </h3>
              <div className="mt-3 space-y-3">
                <div>
                  <label
                    htmlFor="zone-id-input"
                    className="block text-xs font-medium text-slate-300"
                  >
                    Table ID
                  </label>
                  <input
                    id="zone-id-input"
                    type="text"
                    value={selectedZone.id}
                    onChange={(e) =>
                      handleUpdateZoneField(selectedZone.id, "id", e.target.value)
                    }
                    className="mt-1 w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-1.5 font-mono text-xs text-slate-100 focus:border-emerald-500 focus:outline-none"
                  />
                </div>

                <div>
                  <label
                    htmlFor="zone-name-input"
                    className="block text-xs font-medium text-slate-300"
                  >
                    Display Name
                  </label>
                  <input
                    id="zone-name-input"
                    type="text"
                    value={selectedZone.name}
                    onChange={(e) =>
                      handleUpdateZoneField(selectedZone.id, "name", e.target.value)
                    }
                    className="mt-1 w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-1.5 text-xs text-slate-100 focus:border-emerald-500 focus:outline-none"
                  />
                </div>

                <div>
                  <label
                    htmlFor="zone-cap-input"
                    className="block text-xs font-medium text-slate-300"
                  >
                    Seating Capacity
                  </label>
                  <input
                    id="zone-cap-input"
                    type="number"
                    min={1}
                    max={24}
                    value={selectedZone.capacity}
                    onChange={(e) =>
                      handleUpdateZoneField(
                        selectedZone.id,
                        "capacity",
                        Number(e.target.value)
                      )
                    }
                    className="mt-1 w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-1.5 font-mono text-xs text-slate-100 focus:border-emerald-500 focus:outline-none"
                  />
                </div>

                <div className="rounded-lg bg-slate-950/80 p-2.5">
                  <div className="text-[11px] font-medium text-slate-400">
                    Normalized Coordinates (0.0 – 1.0)
                  </div>
                  <pre className="mt-1 max-h-32 overflow-auto font-mono text-[11px] text-slate-300">
                    {JSON.stringify(selectedZone.points)}
                  </pre>
                </div>
              </div>
            </div>
          )}
        </aside>
      </div>
    </div>
  );
}
