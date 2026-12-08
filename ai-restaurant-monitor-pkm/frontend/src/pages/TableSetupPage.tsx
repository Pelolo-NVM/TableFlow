import { useCallback, useEffect, useState } from "react";
import {
  Camera,
  Check,
  Compass,
  Eye,
  Link2,
  Plus,
  RefreshCw,
  Save,
  Sparkles,
  Square,
  Trash2,
  Undo2,
  X,
} from "lucide-react";
import {
  apiClient,
  type FloorConfig,
  type MasterTable,
  type TableZone,
  type ZoneKind,
} from "../api/client";
import { PolygonCanvas, type DrawTool } from "../components/PolygonCanvas";

const FLOOR_CALIBRATION_TARGETS: [number, number][] = [
  [0.1, 0.1],
  [0.9, 0.1],
  [0.9, 0.9],
  [0.1, 0.9],
];

const CALIBRATION_CORNER_LABELS = [
  "1/4: Click Top-Left corner of the shared dining floor",
  "2/4: Click Top-Right corner of the shared dining floor",
  "3/4: Click Bottom-Right corner of the shared dining floor",
  "4/4: Click Bottom-Left corner of the shared dining floor",
];

export function TableSetupPage() {
  const [floorConfig, setFloorConfig] = useState<FloorConfig | null>(null);
  const [activeCameraId, setActiveCameraId] = useState<string>("cam1");
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [snapshotUrl, setSnapshotUrl] = useState<string>(() =>
    apiClient.getSnapshotUrl("cam1")
  );
  const [peoplePoints, setPeoplePoints] = useState<[number, number][]>([]);
  const [showPeople, setShowPeople] = useState<boolean>(true);
  const [isDrawing, setIsDrawing] = useState<boolean>(false);
  const [drawTool, setDrawTool] = useState<DrawTool>("rectangle");
  const [isCalibrating, setIsCalibrating] = useState<boolean>(false);
  const [calibPoints, setCalibPoints] = useState<[number, number][]>([]);
  const [draftPoints, setDraftPoints] = useState<[number, number][]>([]);
  const [saving, setSaving] = useState<boolean>(false);
  const [detecting, setDetecting] = useState<boolean>(false);
  const [dirty, setDirty] = useState<boolean>(false);
  const [notice, setNotice] = useState<string>("");
  const [errorMsg, setErrorMsg] = useState<string | null>(null);

  const loadPeoplePoints = useCallback(async (cid: string) => {
    try {
      const res = await apiClient.getPeoplePoints(cid);
      setPeoplePoints(res.points);
    } catch {
      setPeoplePoints([]);
    }
  }, []);

  const loadFloorConfig = useCallback(async () => {
    try {
      const cfg = await apiClient.getFloorConfig();
      setFloorConfig(cfg);
      const cam =
        cfg.perspectives.find((p) => p.camera_id === "cam1") || cfg.perspectives[0];
      if (cam) {
        setSelectedId((prev) =>
          prev && cam.zones.some((z) => z.table_id === prev)
            ? prev
            : cam.zones[0]?.table_id ?? null
        );
      }
      setDirty(false);
      setErrorMsg(null);
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : String(err));
    }
  }, []);

  useEffect(() => {
    void loadFloorConfig();
    void loadPeoplePoints("cam1");
  }, [loadFloorConfig, loadPeoplePoints]);

  const perspectives = floorConfig?.perspectives ?? [
    {
      camera_id: "cam1",
      label: "Perspective 1 (Main)",
      calibration: { camera_points: [], floor_points: [] },
      zones: [],
    },
    {
      camera_id: "cam2",
      label: "Perspective 2 (Side)",
      calibration: { camera_points: [], floor_points: [] },
      zones: [],
    },
  ];
  const masterTables = floorConfig?.master_tables ?? [];
  const activePerspective =
    perspectives.find((p) => p.camera_id === activeCameraId) || perspectives[0];
  const isCalibrated =
    (activePerspective?.calibration?.camera_points?.length ?? 0) >= 4;

  const currentCamZones: TableZone[] = (activePerspective?.zones ?? []).map((b) => {
    const master = masterTables.find((m) => m.id === b.table_id);
    return {
      id: b.table_id,
      name: master?.name || b.table_id,
      kind: master?.kind || "table",
      capacity: master?.capacity || 4,
      points: b.points,
    };
  });

  function handleSwitchCamera(cid: string) {
    setActiveCameraId(cid);
    setIsDrawing(false);
    setIsCalibrating(false);
    setDraftPoints([]);
    setCalibPoints([]);
    setSnapshotUrl(apiClient.getSnapshotUrl(cid));
    if (showPeople) void loadPeoplePoints(cid);
    const target = perspectives.find((p) => p.camera_id === cid);
    setSelectedId(target?.zones[0]?.table_id ?? null);
    setNotice(`Switched to ${target?.label || cid}.`);
  }

  function handleRefreshSnapshot() {
    setSnapshotUrl(apiClient.getSnapshotUrl(activeCameraId));
    if (showPeople) void loadPeoplePoints(activeCameraId);
  }

  async function persistFloor(nextFloor: FloorConfig, message: string) {
    setSaving(true);
    setErrorMsg(null);
    try {
      const saved = await apiClient.saveFloorConfig(nextFloor);
      setFloorConfig(saved);
      setDirty(false);
      setNotice(message);
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : String(err));
    } finally {
      setSaving(false);
    }
  }

  function handleStartDrawing(tool: DrawTool) {
    setIsCalibrating(false);
    setCalibPoints([]);
    setDrawTool(tool);
    setIsDrawing(true);
    setDraftPoints([]);
    setSelectedId(null);
    setErrorMsg(null);
    setNotice(
      tool === "rectangle"
        ? `[${activeCameraId}] Drag on the frame to draw a zone box.`
        : `[${activeCameraId}] Click corners (min 3). Right-click to undo; double-click to finish.`
    );
  }

  function handleStartCalibration() {
    setIsDrawing(false);
    setDraftPoints([]);
    setIsCalibrating(true);
    setCalibPoints([]);
    setSelectedId(null);
    setErrorMsg(null);
    setNotice(CALIBRATION_CORNER_LABELS[0]);
  }

  function handleCanvasAddPoint(pt: [number, number]) {
    if (isCalibrating) {
      const next = [...calibPoints, pt];
      setCalibPoints(next);
      if (next.length < 4) {
        setNotice(CALIBRATION_CORNER_LABELS[next.length]);
      } else {
        setIsCalibrating(false);
        setCalibPoints([]);
        if (!floorConfig) return;
        const nextFloor: FloorConfig = {
          ...floorConfig,
          perspectives: floorConfig.perspectives.map((p) =>
            p.camera_id === activeCameraId
              ? {
                  ...p,
                  calibration: {
                    camera_points: next,
                    floor_points: FLOOR_CALIBRATION_TARGETS,
                  },
                }
              : p
          ),
        };
        void persistFloor(
          nextFloor,
          `Saved 4-point 2D Floor Homography calibration for ${activeCameraId}.`
        );
      }
      return;
    }

    setDraftPoints((prev) => [...prev, pt]);
  }

  function handleUndoDraftPoint() {
    if (isCalibrating) {
      setCalibPoints((p) => p.slice(0, -1));
      return;
    }
    setDraftPoints((prev) => prev.slice(0, -1));
  }

  async function handleFinishDraft(overridePoints?: [number, number][]) {
    if (isCalibrating) return;
    const pts = overridePoints ?? draftPoints;
    if (pts.length < 3 || !floorConfig) {
      setErrorMsg("A zone polygon needs at least 3 vertices.");
      return;
    }

    setIsDrawing(false);
    setDraftPoints([]);
    setErrorMsg(null);

    let matchedTid: string | null = null;
    if (isCalibrated && masterTables.length > 0) {
      try {
        const match = await apiClient.matchZoneViaHomography(activeCameraId, pts);
        const alreadyBoundHere = currentCamZones.some(
          (z) => z.id === match.table_id
        );
        if (match.matched && match.table_id && !alreadyBoundHere) {
          matchedTid = match.table_id;
        }
      } catch {
        // fallback to new global ID
      }
    }

    const nextMasters = [...floorConfig.master_tables];
    if (!matchedTid) {
      let idx = nextMasters.length + 1;
      let candidateId = `T${idx}`;
      while (nextMasters.some((m) => m.id === candidateId)) {
        idx += 1;
        candidateId = `T${idx}`;
      }
      matchedTid = candidateId;
      nextMasters.push({
        id: candidateId,
        name: `Table ${idx}`,
        kind: "table",
        capacity: 4,
        floor_points: pts,
      });
    }

    const nextFloor: FloorConfig = {
      master_tables: nextMasters,
      perspectives: floorConfig.perspectives.map((p) =>
        p.camera_id === activeCameraId
          ? {
              ...p,
              zones: [...p.zones, { table_id: matchedTid!, points: pts }],
            }
          : p
      ),
    };
    setSelectedId(matchedTid);
    await persistFloor(
      nextFloor,
      `Bound zone on ${activeCameraId} to Global ID ${matchedTid}.`
    );
  }

  function handleCancelDrawing() {
    setIsDrawing(false);
    setIsCalibrating(false);
    setDraftPoints([]);
    setCalibPoints([]);
    setNotice("Cancelled.");
  }

  function handleMoveVertex(
    zoneId: string,
    vertexIndex: number,
    pt: [number, number]
  ) {
    if (!floorConfig) return;
    setDirty(true);
    setFloorConfig({
      ...floorConfig,
      perspectives: floorConfig.perspectives.map((p) => {
        if (p.camera_id !== activeCameraId) return p;
        return {
          ...p,
          zones: p.zones.map((z) => {
            if (z.table_id !== zoneId) return z;
            const nextPts = [...z.points];
            nextPts[vertexIndex] = pt;
            return { ...z, points: nextPts };
          }),
        };
      }),
    });
  }

  function handleMovePolygon(zoneId: string, nextPoints: [number, number][]) {
    if (!floorConfig) return;
    setDirty(true);
    setFloorConfig({
      ...floorConfig,
      perspectives: floorConfig.perspectives.map((p) => {
        if (p.camera_id !== activeCameraId) return p;
        return {
          ...p,
          zones: p.zones.map((z) =>
            z.table_id === zoneId ? { ...z, points: nextPoints } : z
          ),
        };
      }),
    });
  }

  function handleCommitZoneDrag() {
    if (!floorConfig) return;
    void persistFloor(floorConfig, "Updated zone geometry and synced global floor.");
  }

  function handleRebindZoneToMaster(oldTableId: string, newTableId: string) {
    if (!floorConfig || oldTableId === newTableId) return;
    if (currentCamZones.some((z) => z.id === newTableId)) {
      setErrorMsg(
        `${activeCameraId} already has a zone bound to Global ID ${newTableId}.`
      );
      return;
    }

    const nextPersp = floorConfig.perspectives.map((p) =>
      p.camera_id === activeCameraId
        ? {
            ...p,
            zones: p.zones.map((z) =>
              z.table_id === oldTableId ? { ...z, table_id: newTableId } : z
            ),
          }
        : p
    );
    const usedIds = new Set(
      nextPersp.flatMap((p) => p.zones.map((z) => z.table_id))
    );
    const nextMasters = floorConfig.master_tables.filter((m) =>
      usedIds.has(m.id)
    );

    const nextFloor: FloorConfig = {
      master_tables: nextMasters,
      perspectives: nextPersp,
    };
    setSelectedId(newTableId);
    void persistFloor(
      nextFloor,
      `Re-linked polygon on ${activeCameraId} to Global ID ${newTableId}.`
    );
  }

  async function handleMatchSelectedViaHomography() {
    if (!selectedZone) return;
    try {
      const match = await apiClient.matchZoneViaHomography(
        activeCameraId,
        selectedZone.points
      );
      if (match.matched && match.table_id) {
        if (match.table_id === selectedZone.id) {
          setNotice(
            `Already linked to matching Global Table ${match.table_id} (score ${match.score}).`
          );
        } else {
          handleRebindZoneToMaster(selectedZone.id, match.table_id);
        }
      } else {
        setNotice(match.message);
      }
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : String(err));
    }
  }

  function handleUpdateMasterField(
    tableId: string,
    field: "name" | "capacity" | "kind",
    value: string | number
  ) {
    if (!floorConfig) return;
    const nextFloor: FloorConfig = {
      ...floorConfig,
      master_tables: floorConfig.master_tables.map((m) =>
        m.id === tableId ? { ...m, [field]: value } : m
      ),
    };
    if (field === "kind") {
      void persistFloor(
        nextFloor,
        `Updated ${tableId} zone type to ${value === "service" ? "Service/Bar Area" : "Dining Table"}.`
      );
      return;
    }
    setDirty(true);
    setFloorConfig(nextFloor);
  }

  function handleDeleteZone(tableId: string) {
    if (!floorConfig) return;
    const nextPersp = floorConfig.perspectives.map((p) =>
      p.camera_id === activeCameraId
        ? { ...p, zones: p.zones.filter((z) => z.table_id !== tableId) }
        : p
    );
    const usedIds = new Set(
      nextPersp.flatMap((p) => p.zones.map((z) => z.table_id))
    );
    const nextMasters = floorConfig.master_tables.filter((m) =>
      usedIds.has(m.id)
    );
    const nextFloor: FloorConfig = {
      master_tables: nextMasters,
      perspectives: nextPersp,
    };
    if (selectedId === tableId) {
      const remaining = nextPersp.find((p) => p.camera_id === activeCameraId)?.zones;
      setSelectedId(remaining?.[0]?.table_id ?? null);
    }
    void persistFloor(nextFloor, `Removed ${tableId} from ${activeCameraId}.`);
  }

  async function handleAutoDetect(scope: "current" | "all") {
    setDetecting(true);
    setErrorMsg(null);
    try {
      const res = await apiClient.autoDetectZones(
        scope === "all" ? "all" : activeCameraId
      );
      await loadFloorConfig();
      handleRefreshSnapshot();
      setNotice(res.message);
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : String(err));
    } finally {
      setDetecting(false);
    }
  }

  const selectedZone = currentCamZones.find((z) => z.id === selectedId) || null;
  const selectedMaster: MasterTable | null =
    masterTables.find((m) => m.id === selectedId) || null;

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-end justify-between gap-4">
        <div>
          <h1 className="text-2xl font-bold tracking-tight text-slate-100">
            Multi-Perspective Table Setup &amp; Calibration
          </h1>
          <p className="mt-1 text-sm text-slate-400">
            Align polygons with pink person-centroid dots, mark optional Service/Bar zones for waiter accuracy, and share Global Table IDs across cameras.
          </p>
        </div>

        <div className="flex flex-wrap items-center gap-2">
          <button
            type="button"
            disabled={detecting}
            onClick={() => void handleAutoDetect("current")}
            className="inline-flex min-h-10 items-center gap-1.5 rounded-lg bg-violet-600 px-3.5 py-2 text-xs font-semibold text-white shadow hover:bg-violet-500 disabled:opacity-50"
          >
            <Sparkles className="h-4 w-4" aria-hidden="true" />
            {detecting ? "Detecting..." : `Auto-Detect (${activeCameraId})`}
          </button>

          <button
            type="button"
            disabled={detecting}
            onClick={() => void handleAutoDetect("all")}
            className="inline-flex min-h-10 items-center gap-1.5 rounded-lg border border-violet-500/50 bg-violet-500/15 px-3.5 py-2 text-xs font-semibold text-violet-200 hover:bg-violet-500/25 disabled:opacity-50"
          >
            <Sparkles className="h-4 w-4" aria-hidden="true" />
            Auto-Detect All &amp; Merge
          </button>

          <button
            type="button"
            onClick={() => {
              const next = !showPeople;
              setShowPeople(next);
              if (next) void loadPeoplePoints(activeCameraId);
            }}
            className={`inline-flex min-h-10 items-center gap-1.5 rounded-lg px-3.5 py-2 text-xs font-medium ring-1 ${
              showPeople
                ? "bg-pink-500/15 text-pink-200 ring-pink-500/40"
                : "border-slate-700 bg-slate-800 text-slate-300 ring-slate-700"
            }`}
          >
            <Eye className="h-4 w-4" aria-hidden="true" />
            People Dots ({peoplePoints.length})
          </button>

          <button
            type="button"
            onClick={handleRefreshSnapshot}
            className="inline-flex min-h-10 items-center gap-1.5 rounded-lg border border-slate-700 bg-slate-800 px-3.5 py-2 text-xs font-medium text-slate-200 hover:bg-slate-700"
          >
            <RefreshCw className="h-4 w-4" aria-hidden="true" />
            Refresh Snapshot
          </button>

          <button
            type="button"
            disabled={saving || !floorConfig}
            onClick={() =>
              floorConfig &&
              void persistFloor(
                floorConfig,
                `Saved multi-perspective floor configuration (${masterTables.length} zones).`
              )
            }
            className="inline-flex min-h-10 items-center gap-1.5 rounded-lg bg-emerald-600 px-4 py-2 text-xs font-semibold text-white shadow hover:bg-emerald-500 disabled:opacity-50"
          >
            <Save className="h-4 w-4" aria-hidden="true" />
            {saving ? "Saving..." : dirty ? "Save Changes*" : "Save Floor"}
          </button>
        </div>
      </div>

      {/* Perspective Tabs */}
      <div className="flex flex-wrap items-center justify-between gap-3 rounded-xl border border-slate-800 bg-slate-900/70 p-2">
        <div className="flex flex-wrap items-center gap-2">
          {perspectives.map((p) => {
            const active = p.camera_id === activeCameraId;
            const calibrated = (p.calibration?.camera_points?.length ?? 0) >= 4;
            return (
              <button
                key={p.camera_id}
                type="button"
                onClick={() => handleSwitchCamera(p.camera_id)}
                className={`inline-flex items-center gap-2 rounded-lg px-3.5 py-2 text-xs font-semibold transition ${
                  active
                    ? "bg-emerald-600 text-white shadow"
                    : "bg-slate-950/60 text-slate-300 hover:bg-slate-800"
                }`}
              >
                <Camera className="h-3.5 w-3.5" aria-hidden="true" />
                <span>{p.label}</span>
                <span className="rounded bg-black/25 px-1.5 py-0.5 font-mono text-[10px]">
                  {p.zones.length}z
                </span>
                {calibrated && (
                  <span className="rounded bg-violet-400/20 px-1.5 py-0.5 text-[10px] text-violet-200">
                    2D
                  </span>
                )}
              </button>
            );
          })}
        </div>

        <button
          type="button"
          onClick={handleStartCalibration}
          className={`inline-flex items-center gap-1.5 rounded-lg px-3 py-1.5 text-xs font-medium transition ${
            isCalibrating
              ? "bg-amber-500 text-slate-950"
              : "border border-slate-700 bg-slate-800 text-slate-200 hover:bg-slate-700"
          }`}
        >
          <Compass className="h-3.5 w-3.5" aria-hidden="true" />
          {isCalibrated ? "Recalibrate Floor (4 Pts)" : "Calibrate Floor (4 Pts)"}
        </button>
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
              {activePerspective?.label || activeCameraId} — Zone Canvas
            </h2>
            <div className="flex flex-wrap items-center gap-2">
              {!isDrawing && !isCalibrating ? (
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
                  {(drawTool === "polygon" || isCalibrating) && (
                    <button
                      type="button"
                      disabled={
                        isCalibrating ? calibPoints.length === 0 : draftPoints.length === 0
                      }
                      onClick={handleUndoDraftPoint}
                      className="inline-flex min-h-9 items-center gap-1 rounded-lg border border-slate-700 bg-slate-800 px-2.5 py-1.5 text-xs text-slate-200 hover:bg-slate-700 disabled:opacity-40"
                    >
                      <Undo2 className="h-3.5 w-3.5" aria-hidden="true" />
                      Undo Point
                    </button>
                  )}
                  {isDrawing && drawTool === "polygon" && (
                    <button
                      type="button"
                      disabled={draftPoints.length < 3}
                      onClick={() => void handleFinishDraft()}
                      className="inline-flex min-h-9 items-center gap-1 rounded-lg bg-emerald-600 px-3 py-1.5 text-xs font-semibold text-white hover:bg-emerald-500 disabled:opacity-40"
                    >
                      <Check className="h-3.5 w-3.5" aria-hidden="true" />
                      Finish Polygon ({draftPoints.length} pts)
                    </button>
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
            zones={currentCamZones}
            selectedZoneId={selectedId}
            draftPoints={isCalibrating ? calibPoints : draftPoints}
            isDrawing={isDrawing || isCalibrating}
            drawTool={isCalibrating ? "polygon" : drawTool}
            peoplePoints={peoplePoints}
            showPeople={showPeople}
            onSelectZone={setSelectedId}
            onAddDraftPoint={handleCanvasAddPoint}
            onUndoDraftPoint={handleUndoDraftPoint}
            onFinishDraft={handleFinishDraft}
            onMoveVertex={handleMoveVertex}
            onMovePolygon={handleMovePolygon}
            onCommitZoneDrag={handleCommitZoneDrag}
          />
          <p className="text-xs text-slate-400">
            Tip: Pink dots show detected people centroids. Click a zone to select it, drag inside it to move the whole polygon, or drag white corner handles to refine perspective fit.
          </p>
        </section>

        <aside aria-labelledby="zones-list-heading" className="space-y-4 lg:col-span-4">
          <div className="rounded-2xl border border-slate-800 bg-slate-900/70 p-4">
            <h2 id="zones-list-heading" className="text-sm font-semibold text-slate-100">
              {activeCameraId.toUpperCase()} Zones ({currentCamZones.length})
            </h2>

            {currentCamZones.length === 0 ? (
              <p className="mt-3 text-xs text-slate-400">
                No zones bound on {activeCameraId}. Draw a table or run Auto-Detect.
              </p>
            ) : (
              <ul className="mt-3 space-y-2">
                {currentCamZones.map((z) => {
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
                        <span className="font-semibold">
                          {z.name}{" "}
                          {z.kind === "service" && (
                            <span className="ml-1 rounded bg-cyan-500/20 px-1.5 py-0.5 text-[10px] text-cyan-300">
                              SERVICE
                            </span>
                          )}
                        </span>
                        <span className="font-mono text-[11px] text-slate-400">
                          Global {z.id} · {z.points.length} vertices · Cap {z.capacity}
                        </span>
                      </button>
                      <button
                        type="button"
                        onClick={() => handleDeleteZone(z.id)}
                        aria-label={`Remove ${z.name} from ${activeCameraId}`}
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

          {selectedZone && selectedMaster && (
            <div className="rounded-2xl border border-slate-800 bg-slate-900/70 p-4">
              <h3 className="text-sm font-semibold text-slate-100">
                Global Zone Settings ({selectedZone.id})
              </h3>
              <div className="mt-3 space-y-3">
                <div>
                  <label
                    htmlFor="zone-kind-select"
                    className="block text-xs font-medium text-slate-300"
                  >
                    Zone Role
                  </label>
                  <select
                    id="zone-kind-select"
                    value={selectedMaster.kind || "table"}
                    onChange={(e) =>
                      handleUpdateMasterField(
                        selectedMaster.id,
                        "kind",
                        e.target.value as ZoneKind
                      )
                    }
                    className="mt-1 w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-1.5 text-xs text-slate-100 focus:border-emerald-500 focus:outline-none"
                  >
                    <option value="table">Dining Table (Occupancy + Turnover)</option>
                    <option value="service">Service / Bar Counter (Waiter Signal)</option>
                  </select>
                </div>

                <div>
                  <label
                    htmlFor="global-table-bind"
                    className="block text-xs font-medium text-slate-300"
                  >
                    Link to Canonical Global ID
                  </label>
                  <div className="mt-1 flex items-center gap-2">
                    <select
                      id="global-table-bind"
                      value={selectedZone.id}
                      onChange={(e) =>
                        handleRebindZoneToMaster(selectedZone.id, e.target.value)
                      }
                      className="flex-1 rounded-lg border border-slate-700 bg-slate-950 px-3 py-1.5 font-mono text-xs text-slate-100 focus:border-emerald-500 focus:outline-none"
                    >
                      {masterTables.map((m) => (
                        <option key={m.id} value={m.id}>
                          {m.id} — {m.name}
                        </option>
                      ))}
                    </select>
                    {isCalibrated && (
                      <button
                        type="button"
                        onClick={() => void handleMatchSelectedViaHomography()}
                        title="Auto-match via 2D Homography"
                        className="inline-flex items-center gap-1 rounded-lg bg-violet-600 px-2.5 py-1.5 text-xs font-semibold text-white hover:bg-violet-500"
                      >
                        <Link2 className="h-3.5 w-3.5" aria-hidden="true" />
                        Auto-Match
                      </button>
                    )}
                  </div>
                </div>

                <div>
                  <label
                    htmlFor="zone-name-input"
                    className="block text-xs font-medium text-slate-300"
                  >
                    Global Display Name
                  </label>
                  <input
                    id="zone-name-input"
                    type="text"
                    value={selectedMaster.name}
                    onChange={(e) =>
                      handleUpdateMasterField(selectedMaster.id, "name", e.target.value)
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
                    value={selectedMaster.capacity}
                    onChange={(e) =>
                      handleUpdateMasterField(
                        selectedMaster.id,
                        "capacity",
                        Number(e.target.value)
                      )
                    }
                    className="mt-1 w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-1.5 font-mono text-xs text-slate-100 focus:border-emerald-500 focus:outline-none"
                  />
                </div>

                <div className="rounded-lg bg-slate-950/80 p-2.5">
                  <div className="text-[11px] font-medium text-slate-400">
                    {activeCameraId.toUpperCase()} Normalized Vertices
                  </div>
                  <pre className="mt-1 max-h-28 overflow-auto font-mono text-[11px] text-slate-300">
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
