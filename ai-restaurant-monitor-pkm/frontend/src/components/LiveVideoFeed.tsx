import { useRef, useState } from "react";
import { Film, Pause, Play, Radio, RefreshCw, Square, Upload } from "lucide-react";
import { apiClient, type VideoFileInfo } from "../api/client";

interface LiveVideoFeedProps {
  cameraId: string;
  cameraLabel: string;
  calibrated?: boolean;
  zoneCount?: number;
  streamStatus: "running" | "paused" | "stopped" | "error";
  fps: number;
  activeSource: string | null;
  activeSourceType: string | null;
  videos: VideoFileInfo[];
  onRefreshVideos: () => Promise<void>;
  onStreamAction: (payload: {
    camera_id: string;
    source_type?: "file" | "rtsp";
    source?: string | null;
    action: "start" | "pause" | "resume" | "stop";
    loop?: boolean;
  }) => Promise<void>;
}

export function LiveVideoFeed({
  cameraId,
  cameraLabel,
  calibrated = false,
  zoneCount = 0,
  streamStatus,
  fps,
  activeSource,
  activeSourceType,
  videos,
  onRefreshVideos,
  onStreamAction,
}: LiveVideoFeedProps) {
  const [sourceType, setSourceType] = useState<"file" | "rtsp">(
    activeSourceType === "rtsp" ? "rtsp" : "file"
  );
  const [selectedFile, setSelectedFile] = useState<string>(
    videos[0]?.name || ""
  );
  const [rtspUrl, setRtspUrl] = useState<string>("rtsp://");
  const [loopVideo, setLoopVideo] = useState<boolean>(true);
  const [busy, setBusy] = useState<boolean>(false);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);
  const [streamKey, setStreamKey] = useState<number>(0);
  const fileInputRef = useRef<HTMLInputElement | null>(null);

  const effectiveFile = selectedFile || videos[0]?.name || "";

  async function handleStart() {
    setBusy(true);
    setErrorMsg(null);
    try {
      const source = sourceType === "file" ? effectiveFile : rtspUrl.trim();
      if (!source) {
        throw new Error(
          sourceType === "file"
            ? "Pilih atau upload file .mp4 terlebih dahulu."
            : "Masukkan URL RTSP yang valid."
        );
      }
      await onStreamAction({
        camera_id: cameraId,
        source_type: sourceType,
        source,
        action: "start",
        loop: loopVideo,
      });
      setStreamKey((k) => k + 1);
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : String(err));
    } finally {
      setBusy(false);
    }
  }

  async function handleControl(action: "pause" | "resume" | "stop") {
    setBusy(true);
    setErrorMsg(null);
    try {
      await onStreamAction({ camera_id: cameraId, action });
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : String(err));
    } finally {
      setBusy(false);
    }
  }

  async function handleUpload(e: React.ChangeEvent<HTMLInputElement>) {
    const file = e.target.files?.[0];
    if (!file) return;
    setBusy(true);
    setErrorMsg(null);
    try {
      const uploaded = await apiClient.uploadVideo(file);
      await onRefreshVideos();
      setSourceType("file");
      setSelectedFile(uploaded.name);
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : String(err));
    } finally {
      setBusy(false);
      if (fileInputRef.current) fileInputRef.current.value = "";
    }
  }

  const badgeStyles: Record<string, string> = {
    running: "bg-emerald-500/20 text-emerald-300 ring-emerald-500/40",
    paused: "bg-amber-500/20 text-amber-300 ring-amber-500/40",
    stopped: "bg-slate-700/60 text-slate-300 ring-slate-600",
    error: "bg-rose-500/20 text-rose-300 ring-rose-500/40",
  };

  return (
    <section
      aria-labelledby={`live-feed-heading-${cameraId}`}
      className="flex flex-col overflow-hidden rounded-2xl border border-slate-800 bg-slate-900/70 shadow-lg"
    >
      <div className="flex flex-wrap items-center justify-between gap-2 border-b border-slate-800 px-4 py-3">
        <div className="flex flex-wrap items-center gap-2">
          <span className="rounded bg-slate-800 px-2 py-0.5 font-mono text-[11px] font-bold uppercase text-sky-300">
            {cameraId}
          </span>
          <h2
            id={`live-feed-heading-${cameraId}`}
            className="text-sm font-semibold text-slate-100"
          >
            {cameraLabel}
          </h2>
          <span
            className={`inline-flex items-center gap-1.5 rounded-full px-2.5 py-0.5 text-[11px] font-semibold uppercase tracking-wide ring-1 ${
              badgeStyles[streamStatus] || badgeStyles.stopped
            }`}
          >
            <span
              className={`h-2 w-2 rounded-full ${
                streamStatus === "running"
                  ? "animate-pulse bg-emerald-400"
                  : streamStatus === "paused"
                    ? "bg-amber-400"
                    : "bg-slate-400"
              }`}
            />
            {streamStatus}
          </span>
        </div>
        <div className="flex items-center gap-2 text-xs text-slate-400">
          {calibrated && (
            <span className="rounded bg-violet-500/15 px-2 py-0.5 text-[11px] font-medium text-violet-300 ring-1 ring-violet-500/30">
              2D Calibrated
            </span>
          )}
          <span className="rounded bg-slate-800/80 px-2 py-0.5 font-mono text-[11px] text-slate-300">
            {zoneCount} zones
          </span>
          {activeSource && (
            <span className="hidden max-w-36 truncate font-mono text-slate-300 sm:inline">
              {activeSource}
            </span>
          )}
          <span className="rounded bg-slate-800 px-2 py-0.5 font-mono text-sky-300">
            {fps.toFixed(1)} FPS
          </span>
        </div>
      </div>

      <div className="relative aspect-video w-full bg-slate-950">
        <img
          key={streamKey}
          src={`${apiClient.getVideoStreamUrl(cameraId)}&v=${streamKey}`}
          alt={`Live annotated CCTV feed for ${cameraLabel}`}
          className="h-full w-full object-contain"
        />
      </div>

      <div className="flex flex-col gap-3 border-t border-slate-800 bg-slate-900/90 p-3.5">
        <div className="flex flex-wrap items-center gap-2.5">
          <div className="inline-flex rounded-lg bg-slate-950 p-1 ring-1 ring-slate-800">
            <button
              type="button"
              onClick={() => setSourceType("file")}
              className={`inline-flex items-center gap-1 rounded-md px-2.5 py-1 text-xs font-medium transition ${
                sourceType === "file"
                  ? "bg-slate-800 text-white"
                  : "text-slate-400 hover:text-slate-200"
              }`}
            >
              <Film className="h-3.5 w-3.5" aria-hidden="true" />
              .mp4
            </button>
            <button
              type="button"
              onClick={() => setSourceType("rtsp")}
              className={`inline-flex items-center gap-1 rounded-md px-2.5 py-1 text-xs font-medium transition ${
                sourceType === "rtsp"
                  ? "bg-slate-800 text-white"
                  : "text-slate-400 hover:text-slate-200"
              }`}
            >
              <Radio className="h-3.5 w-3.5" aria-hidden="true" />
              RTSP
            </button>
          </div>

          {sourceType === "file" ? (
            <div className="flex flex-1 flex-wrap items-center gap-2">
              <label htmlFor={`local-video-select-${cameraId}`} className="sr-only">
                Local video file for {cameraLabel}
              </label>
              <select
                id={`local-video-select-${cameraId}`}
                value={effectiveFile}
                onChange={(e) => setSelectedFile(e.target.value)}
                className="min-w-40 flex-1 rounded-lg border border-slate-700 bg-slate-950 px-2.5 py-1.5 text-xs text-slate-100 focus:border-emerald-500 focus:outline-none"
              >
                {videos.length === 0 ? (
                  <option value="">No video in backend/videos/</option>
                ) : (
                  videos.map((v) => (
                    <option key={v.name} value={v.name}>
                      {v.name} ({v.size_mb} MB)
                    </option>
                  ))
                )}
              </select>

              <button
                type="button"
                onClick={() => onRefreshVideos()}
                title="Refresh video list"
                aria-label="Refresh video list"
                className="inline-flex min-h-8 items-center justify-center rounded-lg border border-slate-700 bg-slate-800 px-2 text-slate-300 hover:bg-slate-700 hover:text-white"
              >
                <RefreshCw className="h-3.5 w-3.5" aria-hidden="true" />
              </button>

              <input
                ref={fileInputRef}
                type="file"
                accept=".mp4,.avi,.mov,.mkv,.webm"
                onChange={handleUpload}
                className="hidden"
                id={`upload-video-input-${cameraId}`}
              />
              <button
                type="button"
                disabled={busy}
                onClick={() => fileInputRef.current?.click()}
                className="inline-flex min-h-8 items-center gap-1 rounded-lg border border-slate-700 bg-slate-800 px-2.5 py-1 text-xs font-medium text-slate-200 hover:bg-slate-700 disabled:opacity-50"
              >
                <Upload className="h-3.5 w-3.5" aria-hidden="true" />
                Upload
              </button>

              <label className="inline-flex cursor-pointer items-center gap-1 text-xs text-slate-300">
                <input
                  type="checkbox"
                  checked={loopVideo}
                  onChange={(e) => setLoopVideo(e.target.checked)}
                  className="h-3.5 w-3.5 rounded border-slate-600 bg-slate-950 text-emerald-500"
                />
                Loop
              </label>
            </div>
          ) : (
            <div className="flex flex-1 items-center gap-2">
              <label htmlFor={`rtsp-url-input-${cameraId}`} className="sr-only">
                RTSP Stream URL for {cameraLabel}
              </label>
              <input
                id={`rtsp-url-input-${cameraId}`}
                type="url"
                value={rtspUrl}
                onChange={(e) => setRtspUrl(e.target.value)}
                placeholder="rtsp://user:pass@192.168.1.100:554/stream1"
                className="w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-1.5 font-mono text-xs text-slate-100 placeholder:text-slate-500 focus:border-emerald-500 focus:outline-none"
              />
            </div>
          )}
        </div>

        <div className="flex flex-wrap items-center gap-2">
          <button
            type="button"
            disabled={busy}
            onClick={handleStart}
            className="inline-flex min-h-8 items-center gap-1.5 rounded-lg bg-emerald-600 px-3 py-1 text-xs font-semibold text-white transition hover:bg-emerald-500 disabled:opacity-50"
          >
            <Play className="h-3.5 w-3.5" aria-hidden="true" />
            Start
          </button>

          {streamStatus === "running" && (
            <button
              type="button"
              disabled={busy}
              onClick={() => handleControl("pause")}
              className="inline-flex min-h-8 items-center gap-1.5 rounded-lg bg-amber-600 px-3 py-1 text-xs font-semibold text-white transition hover:bg-amber-500 disabled:opacity-50"
            >
              <Pause className="h-3.5 w-3.5" aria-hidden="true" />
              Pause
            </button>
          )}

          {streamStatus === "paused" && (
            <button
              type="button"
              disabled={busy}
              onClick={() => handleControl("resume")}
              className="inline-flex min-h-8 items-center gap-1.5 rounded-lg bg-sky-600 px-3 py-1 text-xs font-semibold text-white transition hover:bg-sky-500 disabled:opacity-50"
            >
              <Play className="h-3.5 w-3.5" aria-hidden="true" />
              Resume
            </button>
          )}

          <button
            type="button"
            disabled={busy || streamStatus === "stopped"}
            onClick={() => handleControl("stop")}
            className="inline-flex min-h-8 items-center gap-1.5 rounded-lg border border-slate-700 bg-slate-800 px-3 py-1 text-xs font-semibold text-slate-200 transition hover:bg-slate-700 disabled:opacity-40"
          >
            <Square className="h-3.5 w-3.5" aria-hidden="true" />
            Stop
          </button>
        </div>

        {errorMsg && (
          <p role="alert" className="text-xs font-medium text-rose-400">
            {errorMsg}
          </p>
        )}
      </div>
    </section>
  );
}
