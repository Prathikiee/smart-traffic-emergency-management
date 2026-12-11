import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  AlertCircle,
  Camera,
  RefreshCw,
  Video,
  VideoOff,
  WifiOff,
} from "lucide-react";
import { fetchCameraStatus } from "../services/api";
import type {
  CameraStatusResponse,
  CityTopology,
  IntersectionLiveState,
} from "../types/contracts";
import {
  buildCameraStreamUrl,
  deriveCameraDisplayState,
  formatBytes,
  getApiBaseUrl,
  getCameraIntersectionOptions,
  getSelectedIntersectionCamera,
  type StreamPhase,
} from "../utils/cameraHelpers";
import {
  formatTime,
  getCongestionColor,
  getCongestionLabel,
  getIntersectionVehicleCount,
  hasIntersectionTelemetry,
} from "../utils/trafficHelpers";

export interface CameraFeedProps {
  topology: CityTopology | null;
  intersections: IntersectionLiveState[];
  backendConnected: boolean;
  initialIntersectionId?: string;
  initialSourceId?: string;
  pollIntervalMs?: number;
  reconnectDelayMs?: number;
  initialCameraStatus?: CameraStatusResponse | null;
  initialStreamPhase?: StreamPhase;
  initialStatusError?: string | null;
  disablePolling?: boolean;
}

export function CameraFeed({
  topology,
  intersections,
  backendConnected,
  initialIntersectionId = "INT-01",
  initialSourceId = "auto",
  pollIntervalMs = 3500,
  reconnectDelayMs = 4000,
  initialCameraStatus = null,
  initialStreamPhase = "idle",
  initialStatusError = null,
  disablePolling = false,
}: CameraFeedProps) {
  const [selectedIntersectionId, setSelectedIntersectionId] =
    useState<string>(initialIntersectionId);
  const [selectedSourceId, setSelectedSourceId] =
    useState<string>(initialSourceId);
  const [cameraStatus, setCameraStatus] = useState<CameraStatusResponse | null>(
    initialCameraStatus
  );
  const [statusError, setStatusError] = useState<string | null>(
    initialStatusError
  );
  const [streamPhase, setStreamPhase] =
    useState<StreamPhase>(initialStreamPhase);
  const [reconnectAttempt, setReconnectAttempt] = useState<number>(0);

  const inFlightRef = useRef<boolean>(false);
  const retryTimerRef = useRef<number | null>(null);
  const apiBaseUrl = useMemo(() => getApiBaseUrl(), []);

  const clearRetryTimer = useCallback(() => {
    if (retryTimerRef.current !== null) {
      window.clearTimeout(retryTimerRef.current);
      retryTimerRef.current = null;
    }
  }, []);

  const refreshCameraStatus = useCallback(async (signal?: AbortSignal) => {
    if (inFlightRef.current) return;
    inFlightRef.current = true;
    try {
      const status = await fetchCameraStatus(signal);
      setCameraStatus(status);
      setStatusError(null);
    } catch (err) {
      if (err instanceof DOMException && err.name === "AbortError") {
        return;
      }
      setStatusError(
        err instanceof Error ? err.message : "Failed to load camera status"
      );
    } finally {
      inFlightRef.current = false;
    }
  }, []);

  useEffect(() => {
    if (disablePolling) return;

    const controller = new AbortController();
    void refreshCameraStatus(controller.signal);

    const intervalId = window.setInterval(() => {
      if (typeof document !== "undefined" && document.hidden) {
        return;
      }
      void refreshCameraStatus(controller.signal);
    }, pollIntervalMs);

    return () => {
      controller.abort();
      window.clearInterval(intervalId);
    };
  }, [disablePolling, pollIntervalMs, refreshCameraStatus]);

  useEffect(() => clearRetryTimer, [clearRetryTimer]);

  const intersectionOptions = useMemo(
    () => getCameraIntersectionOptions(cameraStatus, topology),
    [cameraStatus, topology]
  );

  const selectedCamera = useMemo(
    () => getSelectedIntersectionCamera(cameraStatus, selectedIntersectionId),
    [cameraStatus, selectedIntersectionId]
  );

  const selectedIntersectionLive = useMemo(
    () =>
      intersections.find(
        (item) => item.config.intersection_id === selectedIntersectionId
      ) ?? null,
    [intersections, selectedIntersectionId]
  );

  const availableSources = selectedCamera?.sources ?? [];
  const effectiveSourceFilter =
    selectedSourceId !== "auto" &&
    availableSources.some((src) => src.source_id === selectedSourceId)
      ? selectedSourceId
      : "auto";

  const activeSourceStatus = useMemo(() => {
    if (!selectedCamera) return null;
    if (effectiveSourceFilter !== "auto") {
      return (
        selectedCamera.sources.find(
          (src) => src.source_id === effectiveSourceFilter
        ) ?? null
      );
    }
    if (selectedCamera.latest_source_id) {
      return (
        selectedCamera.sources.find(
          (src) => src.source_id === selectedCamera.latest_source_id
        ) ?? null
      );
    }
    return null;
  }, [effectiveSourceFilter, selectedCamera]);

  const hasFrameForSelection = Boolean(
    activeSourceStatus ? activeSourceStatus.has_frame : selectedCamera?.has_frame
  );

  // Sync streamPhase cleanly when frame availability transitions
  useEffect(() => {
    if (!backendConnected || statusError || !hasFrameForSelection) {
      clearRetryTimer();
      if (streamPhase !== "idle") {
        setStreamPhase("idle");
      }
      return;
    }
    if (streamPhase === "idle") {
      setStreamPhase("connecting");
    }
  }, [
    backendConnected,
    clearRetryTimer,
    hasFrameForSelection,
    statusError,
    streamPhase,
  ]);

  const streamUrl = useMemo(
    () =>
      buildCameraStreamUrl({
        intersectionId: selectedIntersectionId,
        sourceId: effectiveSourceFilter,
        streamPath: selectedCamera?.stream_url,
        reconnectAttempt,
        baseUrl: apiBaseUrl,
      }),
    [
      apiBaseUrl,
      effectiveSourceFilter,
      reconnectAttempt,
      selectedCamera?.stream_url,
      selectedIntersectionId,
    ]
  );

  const displayState = useMemo(
    () =>
      deriveCameraDisplayState({
        selectedCamera: selectedCamera
          ? { ...selectedCamera, has_frame: hasFrameForSelection }
          : null,
        streamPhase,
        statusError,
        backendConnected,
      }),
    [
      backendConnected,
      hasFrameForSelection,
      selectedCamera,
      statusError,
      streamPhase,
    ]
  );

  const handleSelectIntersection = (intersectionId: string) => {
    if (intersectionId === selectedIntersectionId) return;
    clearRetryTimer();
    setSelectedIntersectionId(intersectionId);
    setSelectedSourceId("auto");
    setReconnectAttempt(0);
    setStreamPhase("idle");
  };

  const handleSelectSource = (sourceId: string) => {
    if (sourceId === selectedSourceId) return;
    clearRetryTimer();
    setSelectedSourceId(sourceId);
    setReconnectAttempt(0);
    setStreamPhase("idle");
  };

  const handleRetryStream = useCallback(() => {
    clearRetryTimer();
    setReconnectAttempt((prev) => prev + 1);
    setStreamPhase(hasFrameForSelection ? "connecting" : "idle");
    if (!disablePolling) {
      void refreshCameraStatus();
    }
  }, [clearRetryTimer, disablePolling, hasFrameForSelection, refreshCameraStatus]);

  const handleImageLoad = () => {
    clearRetryTimer();
    setStreamPhase("live");
  };

  const handleImageError = () => {
    setStreamPhase("error");
    clearRetryTimer();
    if (!disablePolling) {
      retryTimerRef.current = window.setTimeout(() => {
        setReconnectAttempt((prev) => prev + 1);
        setStreamPhase("connecting");
      }, reconnectDelayMs);
    }
  };

  const shouldRenderStreamImg =
    backendConnected &&
    !statusError &&
    hasFrameForSelection &&
    streamPhase !== "error";

  const displayedSourceId =
    activeSourceStatus?.source_id ?? selectedCamera?.latest_source_id ?? null;
  const displayedFrameId =
    activeSourceStatus?.latest_frame_id ?? selectedCamera?.latest_frame_id ?? null;
  const displayedLastUpdated =
    activeSourceStatus?.last_updated ?? selectedCamera?.last_updated ?? null;
  const displayedBytes =
    activeSourceStatus?.frame_bytes_len ?? selectedCamera?.frame_bytes_len ?? 0;

  return (
    <section className="section-block" aria-label="Live Camera Feed">
      <div className="section-header">
        <div className="section-title">
          <Video size={18} color="#38bdf8" />
          <span>LIVE CAMERA FEED</span>
        </div>
        <div className="camera-header-meta">
          <span className={`status-pill ${displayState.pillClass}`}>
            <span
              className={`dot ${displayState.status === "LIVE" ? "pulse" : ""}`}
              style={{
                backgroundColor:
                  displayState.pillClass === "ok"
                    ? "#10b981"
                    : displayState.pillClass === "warn"
                      ? "#f59e0b"
                      : displayState.pillClass === "info"
                        ? "#3b82f6"
                        : "#ef4444",
              }}
            />
            {displayState.status}
          </span>
          <span className="section-subtitle">
            {cameraStatus
              ? `${cameraStatus.active_cameras}/${cameraStatus.total_intersections} camera feeds active`
              : "Checking camera availability..."}
          </span>
        </div>
      </div>

      <div className="panel-card camera-feed-card">
        {/* Controls Toolbar */}
        <div className="camera-toolbar">
          <div
            className="camera-pill-group"
            role="tablist"
            aria-label="Select intersection camera"
          >
            {intersectionOptions.map((opt) => {
              const isSelected = opt.intersection_id === selectedIntersectionId;
              return (
                <button
                  key={opt.intersection_id}
                  type="button"
                  role="tab"
                  aria-selected={isSelected}
                  className={`camera-pill-btn ${isSelected ? "active" : ""}`}
                  onClick={() => handleSelectIntersection(opt.intersection_id)}
                  title={`${opt.intersection_id} — ${opt.name}`}
                >
                  <span
                    className="dot"
                    style={{
                      backgroundColor: opt.has_frame ? "#10b981" : "#64748b",
                    }}
                  />
                  <span className="mono">{opt.intersection_id}</span>
                </button>
              );
            })}
          </div>

          <div className="camera-select-controls">
            <label className="camera-select-label" htmlFor="camera-int-select">
              Intersection
              <select
                id="camera-int-select"
                className="camera-select"
                value={selectedIntersectionId}
                onChange={(e) => handleSelectIntersection(e.target.value)}
              >
                {intersectionOptions.map((opt) => (
                  <option key={opt.intersection_id} value={opt.intersection_id}>
                    {opt.intersection_id} — {opt.name}
                    {opt.has_frame ? " (LIVE)" : ""}
                  </option>
                ))}
              </select>
            </label>

            <label
              className="camera-select-label"
              htmlFor="camera-source-select"
            >
              Source
              <select
                id="camera-source-select"
                className="camera-select"
                value={effectiveSourceFilter}
                onChange={(e) => handleSelectSource(e.target.value)}
              >
                <option value="auto">
                  {selectedCamera?.latest_source_id
                    ? `Auto (${selectedCamera.latest_source_id})`
                    : "Auto (Latest)"}
                </option>
                {availableSources.map((src) => (
                  <option key={src.source_id} value={src.source_id}>
                    {src.source_id}
                  </option>
                ))}
              </select>
            </label>

            <button
              type="button"
              className="btn-refresh"
              onClick={handleRetryStream}
              title="Reconnect MJPEG stream and refresh camera status"
            >
              <RefreshCw size={13} />
              Reconnect
            </button>
          </div>
        </div>

        {/* Main Video + Telemetry Split */}
        <div className="camera-feed-layout">
          <div className="camera-viewport">
            {shouldRenderStreamImg ? (
              <>
                <img
                  key={streamUrl}
                  src={streamUrl}
                  alt={`Live annotated surveillance feed for ${selectedIntersectionId}`}
                  className="camera-mjpeg-img"
                  onLoad={handleImageLoad}
                  onError={handleImageError}
                />
                {streamPhase !== "live" && (
                  <div className="camera-overlay-badge">
                    <span className="dot pulse" style={{ backgroundColor: "#3b82f6" }} />
                    Connecting MJPEG stream...
                  </div>
                )}
              </>
            ) : (
              <div className="camera-placeholder" role="status">
                {!backendConnected || statusError ? (
                  <>
                    <WifiOff size={32} color="#ef4444" />
                    <div className="camera-placeholder-title">
                      {displayState.status}
                    </div>
                    <p className="camera-placeholder-text">
                      {displayState.detailText}
                    </p>
                  </>
                ) : streamPhase === "error" ? (
                  <>
                    <AlertCircle size={32} color="#ef4444" />
                    <div className="camera-placeholder-title">
                      STREAM INTERRUPTED
                    </div>
                    <p className="camera-placeholder-text">
                      Unable to load MJPEG frames for {selectedIntersectionId}.
                      Retrying automatically or click below to reconnect.
                    </p>
                  </>
                ) : (
                  <>
                    <VideoOff size={32} color="#f59e0b" />
                    <div className="camera-placeholder-title">
                      WAITING FOR CAMERA
                    </div>
                    <p className="camera-placeholder-text">
                      No annotated frames received for{" "}
                      <strong className="mono">{selectedIntersectionId}</strong>{" "}
                      yet. Start <code className="mono">cv_module</code> with{" "}
                      <code className="mono">--publish-video</code> to stream live
                      YOLO detections.
                    </p>
                  </>
                )}

                <button
                  type="button"
                  className="btn-refresh"
                  onClick={handleRetryStream}
                >
                  <RefreshCw size={13} />
                  Retry Stream
                </button>
              </div>
            )}
          </div>

          {/* Camera Metadata & Live Intersection Context */}
          <aside className="camera-meta-sidebar">
            <div className="camera-meta-box">
              <div className="camera-meta-heading">
                <Camera size={15} color="#38bdf8" />
                <span>Stream Diagnostics</span>
              </div>

              <dl className="camera-meta-list">
                <div className="camera-meta-row">
                  <dt>Intersection</dt>
                  <dd className="mono">
                    {selectedIntersectionId}
                  </dd>
                </div>
                <div className="camera-meta-row">
                  <dt>Camera Source</dt>
                  <dd className="mono">{displayedSourceId ?? "None"}</dd>
                </div>
                <div className="camera-meta-row">
                  <dt>Stream Status</dt>
                  <dd>{displayState.status}</dd>
                </div>
                <div className="camera-meta-row">
                  <dt>Latest Frame ID</dt>
                  <dd className="mono">
                    {displayedFrameId !== null ? `#${displayedFrameId}` : "—"}
                  </dd>
                </div>
                <div className="camera-meta-row">
                  <dt>Frame Size</dt>
                  <dd className="mono">
                    {displayedBytes > 0 ? formatBytes(displayedBytes) : "—"}
                  </dd>
                </div>
                <div className="camera-meta-row">
                  <dt>Last Frame Time</dt>
                  <dd className="mono">
                    {displayedLastUpdated
                      ? formatTime(displayedLastUpdated)
                      : "—"}
                  </dd>
                </div>
                <div className="camera-meta-row">
                  <dt>Active Viewers</dt>
                  <dd className="mono">{selectedCamera?.active_viewers ?? 0}</dd>
                </div>
              </dl>
            </div>

            <div className="camera-meta-box">
              <div className="camera-meta-heading">
                <span>Linked Intersection Telemetry</span>
              </div>
              {selectedIntersectionLive ? (
                <div className="camera-linked-stats">
                  <div className="camera-meta-row">
                    <span>Detected Vehicles</span>
                    <strong className="mono">
                      {hasIntersectionTelemetry(selectedIntersectionLive)
                        ? getIntersectionVehicleCount(selectedIntersectionLive)
                        : 0}
                    </strong>
                  </div>
                  <div className="camera-meta-row">
                    <span>Avg Density</span>
                    <strong className="mono">
                      {Math.round(selectedIntersectionLive.avg_density * 100)}%
                    </strong>
                  </div>
                  <div className="camera-meta-row">
                    <span>Congestion</span>
                    <strong
                      style={{
                        color: getCongestionColor(
                          selectedIntersectionLive.congestion_level
                        ),
                      }}
                    >
                      {getCongestionLabel(
                        selectedIntersectionLive.congestion_level
                      )}
                    </strong>
                  </div>
                  <div className="camera-meta-row">
                    <span>Active Phase</span>
                    <strong className="mono">
                      {selectedIntersectionLive.signal.current_phase_id} (
                      {selectedIntersectionLive.signal.control_mode})
                    </strong>
                  </div>
                </div>
              ) : (
                <p className="empty-note">Waiting for intersection state...</p>
              )}
            </div>

            <div className="camera-endpoint-note">
              <span className="mini-stat-label">MJPEG Endpoint</span>
              <code className="mono">{streamUrl}</code>
            </div>
          </aside>
        </div>
      </div>
    </section>
  );
}
