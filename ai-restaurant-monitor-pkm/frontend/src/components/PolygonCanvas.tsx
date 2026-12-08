import { useCallback, useEffect, useRef, useState } from "react";
import type { TableZone } from "../api/client";

export type DrawTool = "polygon" | "rectangle";

interface PolygonCanvasProps {
  snapshotUrl: string;
  zones: TableZone[];
  selectedZoneId: string | null;
  draftPoints: [number, number][];
  isDrawing: boolean;
  drawTool: DrawTool;
  peoplePoints?: [number, number][];
  showPeople?: boolean;
  onSelectZone: (id: string | null) => void;
  onAddDraftPoint: (pt: [number, number]) => void;
  onUndoDraftPoint: () => void;
  onFinishDraft: (overridePoints?: [number, number][]) => void;
  onMoveVertex: (zoneId: string, vertexIndex: number, pt: [number, number]) => void;
  onMovePolygon: (zoneId: string, nextPoints: [number, number][]) => void;
  onCommitZoneDrag: () => void;
}

const ZONE_PALETTE = [
  "#10b981",
  "#38bdf8",
  "#f59e0b",
  "#a855f7",
  "#f43f5e",
  "#14b8a6",
  "#eab308",
];
const SERVICE_COLOR = "#06b6d4";

function pointInPolygon(x: number, y: number, pts: [number, number][]): boolean {
  let inside = false;
  for (let i = 0, j = pts.length - 1; i < pts.length; j = i++) {
    const [xi, yi] = pts[i];
    const [xj, yj] = pts[j];
    const intersect =
      yi > y !== yj > y && x < ((xj - xi) * (y - yi)) / (yj - yi + 1e-12) + xi;
    if (intersect) inside = !inside;
  }
  return inside;
}

export function PolygonCanvas({
  snapshotUrl,
  zones,
  selectedZoneId,
  draftPoints,
  isDrawing,
  drawTool,
  peoplePoints = [],
  showPeople = false,
  onSelectZone,
  onAddDraftPoint,
  onUndoDraftPoint,
  onFinishDraft,
  onMoveVertex,
  onMovePolygon,
  onCommitZoneDrag,
}: PolygonCanvasProps) {
  const canvasRef = useRef<HTMLCanvasElement | null>(null);
  const imgRef = useRef<HTMLImageElement | null>(null);
  const [imgSize, setImgSize] = useState<{ w: number; h: number }>({
    w: 1280,
    h: 720,
  });
  const [snapshotVersion, setSnapshotVersion] = useState<number>(0);
  const [imgLoaded, setImgLoaded] = useState<boolean>(false);
  const [hoverPt, setHoverPt] = useState<[number, number] | null>(null);
  const [rectStart, setRectStart] = useState<[number, number] | null>(null);
  const [rectEnd, setRectEnd] = useState<[number, number] | null>(null);
  const [draggingVertex, setDraggingVertex] = useState<{
    zoneId: string;
    index: number;
  } | null>(null);
  const [draggingPoly, setDraggingPoly] = useState<{
    zoneId: string;
    startPointer: [number, number];
    origPoints: [number, number][];
  } | null>(null);

  useEffect(() => {
    let cancelled = false;
    const img = new Image();
    img.crossOrigin = "anonymous";
    img.onload = () => {
      if (cancelled) return;
      imgRef.current = img;
      setImgSize({ w: img.naturalWidth || 1280, h: img.naturalHeight || 720 });
      setImgLoaded(true);
      setSnapshotVersion((v) => v + 1);
    };
    img.onerror = () => {
      if (cancelled) return;
      imgRef.current = null;
      setImgLoaded(false);
      setSnapshotVersion((v) => v + 1);
    };
    img.src = snapshotUrl;
    return () => {
      cancelled = true;
    };
  }, [snapshotUrl]);

  const draw = useCallback(() => {
    const canvas = canvasRef.current;
    if (!canvas) return;
    const ctx = canvas.getContext("2d");
    if (!ctx) return;

    const w = canvas.width;
    const h = canvas.height;
    ctx.clearRect(0, 0, w, h);

    if (imgRef.current && imgLoaded) {
      ctx.drawImage(imgRef.current, 0, 0, w, h);
    } else {
      ctx.fillStyle = "#0f172a";
      ctx.fillRect(0, 0, w, h);
      ctx.fillStyle = "#94a3b8";
      ctx.font = "18px sans-serif";
      ctx.textAlign = "center";
      ctx.fillText(
        "Snapshot unavailable — select a video or click Refresh Snapshot",
        w / 2,
        h / 2
      );
    }

    // Draw saved table and service polygons
    zones.forEach((zone, zIdx) => {
      if (zone.points.length < 3) return;
      const isService = zone.kind === "service";
      const color = isService
        ? SERVICE_COLOR
        : ZONE_PALETTE[zIdx % ZONE_PALETTE.length];
      const isSelected = zone.id === selectedZoneId;

      ctx.save();
      ctx.beginPath();
      zone.points.forEach(([nx, ny], idx) => {
        const px = nx * w;
        const py = ny * h;
        if (idx === 0) ctx.moveTo(px, py);
        else ctx.lineTo(px, py);
      });
      ctx.closePath();

      ctx.fillStyle = isSelected ? `${color}55` : `${color}30`;
      ctx.fill();
      ctx.lineWidth = isSelected ? 3 : 2;
      if (isService) ctx.setLineDash([7, 4]);
      ctx.strokeStyle = isSelected ? "#ffffff" : color;
      ctx.stroke();
      ctx.setLineDash([]);

      const avgX =
        (zone.points.reduce((acc, p) => acc + p[0], 0) / zone.points.length) * w;
      const avgY =
        (zone.points.reduce((acc, p) => acc + p[1], 0) / zone.points.length) * h;
      const label = isService
        ? `${zone.name} [SERVICE]`
        : `${zone.name} (${zone.id})`;
      ctx.font = "600 13px sans-serif";
      const metrics = ctx.measureText(label);
      const padX = 8;
      const boxW = metrics.width + padX * 2;
      ctx.fillStyle = "rgba(15, 23, 42, 0.88)";
      ctx.fillRect(avgX - boxW / 2, avgY - 12, boxW, 24);
      ctx.strokeStyle = color;
      ctx.lineWidth = 1;
      ctx.strokeRect(avgX - boxW / 2, avgY - 12, boxW, 24);
      ctx.fillStyle = "#f8fafc";
      ctx.textAlign = "center";
      ctx.textBaseline = "middle";
      ctx.fillText(label, avgX, avgY);

      if (isSelected) {
        zone.points.forEach(([nx, ny]) => {
          ctx.beginPath();
          ctx.arc(nx * w, ny * h, 6, 0, Math.PI * 2);
          ctx.fillStyle = "#ffffff";
          ctx.fill();
          ctx.lineWidth = 2;
          ctx.strokeStyle = color;
          ctx.stroke();
        });
      }
      ctx.restore();
    });

    // Draw detected people dots overlay (helps verify seated diners sit inside polygons)
    if (showPeople && peoplePoints.length > 0) {
      ctx.save();
      peoplePoints.forEach(([nx, ny]) => {
        ctx.beginPath();
        ctx.arc(nx * w, ny * h, 5.5, 0, Math.PI * 2);
        ctx.fillStyle = "#ff00b4";
        ctx.fill();
        ctx.lineWidth = 1.5;
        ctx.strokeStyle = "#ffffff";
        ctx.stroke();
      });
      ctx.restore();
    }

    // Draw active rectangle drag preview
    if (isDrawing && drawTool === "rectangle" && rectStart && rectEnd) {
      const x1 = Math.min(rectStart[0], rectEnd[0]) * w;
      const y1 = Math.min(rectStart[1], rectEnd[1]) * h;
      const rw = Math.abs(rectEnd[0] - rectStart[0]) * w;
      const rh = Math.abs(rectEnd[1] - rectStart[1]) * h;
      ctx.save();
      ctx.fillStyle = "rgba(52, 211, 153, 0.25)";
      ctx.fillRect(x1, y1, rw, rh);
      ctx.strokeStyle = "#34d399";
      ctx.lineWidth = 2.5;
      ctx.setLineDash([6, 4]);
      ctx.strokeRect(x1, y1, rw, rh);
      ctx.restore();
    }

    // Draw active polygon draft
    if (isDrawing && drawTool === "polygon" && draftPoints.length > 0) {
      ctx.save();
      ctx.beginPath();
      draftPoints.forEach(([nx, ny], idx) => {
        const px = nx * w;
        const py = ny * h;
        if (idx === 0) ctx.moveTo(px, py);
        else ctx.lineTo(px, py);
      });
      if (hoverPt) {
        ctx.lineTo(hoverPt[0] * w, hoverPt[1] * h);
      }
      if (draftPoints.length >= 3) {
        ctx.closePath();
        ctx.fillStyle = "rgba(52, 211, 153, 0.22)";
        ctx.fill();
      }
      ctx.strokeStyle = "#34d399";
      ctx.lineWidth = 2.5;
      ctx.setLineDash([6, 4]);
      ctx.stroke();
      ctx.setLineDash([]);

      draftPoints.forEach(([nx, ny], idx) => {
        ctx.beginPath();
        ctx.arc(nx * w, ny * h, idx === 0 ? 7 : 5, 0, Math.PI * 2);
        ctx.fillStyle = idx === 0 ? "#fbbf24" : "#34d399";
        ctx.fill();
        ctx.strokeStyle = "#0f172a";
        ctx.lineWidth = 2;
        ctx.stroke();
      });
      ctx.restore();
    }
  }, [
    zones,
    selectedZoneId,
    draftPoints,
    isDrawing,
    drawTool,
    peoplePoints,
    showPeople,
    hoverPt,
    rectStart,
    rectEnd,
    imgLoaded,
    imgSize,
    snapshotVersion,
  ]);

  useEffect(() => {
    draw();
  }, [draw]);

  function getNormalizedCoords(
    e: React.PointerEvent<HTMLCanvasElement>
  ): [number, number] {
    const canvas = canvasRef.current!;
    const rect = canvas.getBoundingClientRect();
    const nx = Math.min(Math.max((e.clientX - rect.left) / rect.width, 0), 1);
    const ny = Math.min(Math.max((e.clientY - rect.top) / rect.height, 0), 1);
    return [Number(nx.toFixed(6)), Number(ny.toFixed(6))];
  }

  function handlePointerDown(e: React.PointerEvent<HTMLCanvasElement>) {
    if (e.button === 2) {
      if (isDrawing && drawTool === "polygon") {
        e.preventDefault();
        onUndoDraftPoint();
      }
      return;
    }

    const pt = getNormalizedCoords(e);

    if (isDrawing) {
      if (drawTool === "rectangle") {
        setRectStart(pt);
        setRectEnd(pt);
        e.currentTarget.setPointerCapture(e.pointerId);
        return;
      }

      if (draftPoints.length >= 3) {
        const [x0, y0] = draftPoints[0];
        const distPx = Math.hypot((pt[0] - x0) * imgSize.w, (pt[1] - y0) * imgSize.h);
        if (distPx <= 16) {
          onFinishDraft();
          return;
        }
      }
      onAddDraftPoint(pt);
      return;
    }

    // 1. Grab vertex handle on selected zone
    if (selectedZoneId) {
      const sel = zones.find((z) => z.id === selectedZoneId);
      if (sel) {
        for (let i = 0; i < sel.points.length; i++) {
          const [vx, vy] = sel.points[i];
          const distPx = Math.hypot((pt[0] - vx) * imgSize.w, (pt[1] - vy) * imgSize.h);
          if (distPx <= 14) {
            setDraggingVertex({ zoneId: sel.id, index: i });
            e.currentTarget.setPointerCapture(e.pointerId);
            return;
          }
        }
        // 2. Or drag the entire selected polygon if pointer starts inside it
        if (pointInPolygon(pt[0], pt[1], sel.points)) {
          setDraggingPoly({
            zoneId: sel.id,
            startPointer: pt,
            origPoints: sel.points.map((p) => [p[0], p[1]]),
          });
          e.currentTarget.setPointerCapture(e.pointerId);
          return;
        }
      }
    }

    const hit = zones.find((z) => pointInPolygon(pt[0], pt[1], z.points));
    onSelectZone(hit ? hit.id : null);
  }

  function handlePointerMove(e: React.PointerEvent<HTMLCanvasElement>) {
    const pt = getNormalizedCoords(e);
    if (isDrawing) {
      if (drawTool === "rectangle" && rectStart) {
        setRectEnd(pt);
      } else {
        setHoverPt(pt);
      }
      return;
    }
    if (draggingVertex) {
      onMoveVertex(draggingVertex.zoneId, draggingVertex.index, pt);
      return;
    }
    if (draggingPoly) {
      const dx = pt[0] - draggingPoly.startPointer[0];
      const dy = pt[1] - draggingPoly.startPointer[1];
      const minX = Math.min(...draggingPoly.origPoints.map((p) => p[0]));
      const maxX = Math.max(...draggingPoly.origPoints.map((p) => p[0]));
      const minY = Math.min(...draggingPoly.origPoints.map((p) => p[1]));
      const maxY = Math.max(...draggingPoly.origPoints.map((p) => p[1]));
      const clampedDx = Math.min(Math.max(dx, -minX), 1 - maxX);
      const clampedDy = Math.min(Math.max(dy, -minY), 1 - maxY);
      const moved = draggingPoly.origPoints.map(
        ([ox, oy]) =>
          [
            Number((ox + clampedDx).toFixed(6)),
            Number((oy + clampedDy).toFixed(6)),
          ] as [number, number]
      );
      onMovePolygon(draggingPoly.zoneId, moved);
    }
  }

  function handlePointerUp(e: React.PointerEvent<HTMLCanvasElement>) {
    if (isDrawing && drawTool === "rectangle" && rectStart) {
      const endPt = getNormalizedCoords(e);
      if (e.currentTarget.hasPointerCapture(e.pointerId)) {
        e.currentTarget.releasePointerCapture(e.pointerId);
      }
      const minX = Math.min(rectStart[0], endPt[0]);
      const maxX = Math.max(rectStart[0], endPt[0]);
      const minY = Math.min(rectStart[1], endPt[1]);
      const maxY = Math.max(rectStart[1], endPt[1]);
      setRectStart(null);
      setRectEnd(null);

      if (maxX - minX >= 0.015 && maxY - minY >= 0.015) {
        onFinishDraft([
          [minX, minY],
          [maxX, minY],
          [maxX, maxY],
          [minX, maxY],
        ]);
      }
      return;
    }

    if (draggingVertex || draggingPoly) {
      setDraggingVertex(null);
      setDraggingPoly(null);
      if (e.currentTarget.hasPointerCapture(e.pointerId)) {
        e.currentTarget.releasePointerCapture(e.pointerId);
      }
      onCommitZoneDrag();
    }
  }

  return (
    <div className="overflow-hidden rounded-xl border border-slate-800 bg-slate-950">
      <canvas
        ref={canvasRef}
        width={imgSize.w}
        height={imgSize.h}
        onPointerDown={handlePointerDown}
        onPointerMove={handlePointerMove}
        onPointerUp={handlePointerUp}
        onContextMenu={(e) => {
          if (isDrawing) e.preventDefault();
        }}
        onDoubleClick={() => {
          if (isDrawing && drawTool === "polygon" && draftPoints.length >= 3) {
            onFinishDraft();
          }
        }}
        style={{ touchAction: "none" }}
        className={`block w-full select-none ${
          isDrawing
            ? "cursor-crosshair"
            : draggingPoly
              ? "cursor-grabbing"
              : "cursor-pointer"
        }`}
        aria-label="Interactive table polygon setup canvas"
      />
    </div>
  );
}
