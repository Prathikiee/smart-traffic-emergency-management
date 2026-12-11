import type {
  CameraSourceStatus,
  CameraStatusResponse,
  CityTopology,
  IntersectionCameraStatus,
} from "../types/contracts";

export const CANONICAL_INTERSECTIONS: readonly {
  intersection_id: string;
  name: string;
}[] = [
  { intersection_id: "INT-01", name: "Central Ave & 1st St" },
  { intersection_id: "INT-02", name: "Central Ave & 2nd St" },
  { intersection_id: "INT-03", name: "Central Ave & Hospital Blvd" },
  { intersection_id: "INT-04", name: "Market Rd & 1st St" },
  { intersection_id: "INT-05", name: "Market Rd & 2nd St" },
  { intersection_id: "INT-06", name: "Market Rd & Hospital Blvd" },
];

export type StreamPhase = "idle" | "connecting" | "live" | "error";

export type CameraBadgeStatus =
  | "LIVE"
  | "CONNECTING"
  | "WAITING FOR CAMERA"
  | "DISCONNECTED"
  | "ERROR";

export function getApiBaseUrl(): string {
  const env = (import.meta as { env?: Record<string, string | undefined> }).env;
  const raw = env?.VITE_API_BASE_URL ?? "";
  return raw.trim().replace(/\/+$/, "");
}

export function resolveApiUrl(path: string, baseUrl = ""): string {
  const normalizedBase = baseUrl.trim().replace(/\/+$/, "");
  if (!normalizedBase) {
    return path.startsWith("/") ? path : `/${path}`;
  }
  const normalizedPath = path.startsWith("/") ? path : `/${path}`;
  return `${normalizedBase}${normalizedPath}`;
}

export interface BuildStreamUrlOptions {
  intersectionId: string;
  sourceId?: string | null;
  streamPath?: string | null;
  reconnectAttempt?: number;
  baseUrl?: string;
}

export function buildCameraStreamUrl({
  intersectionId,
  sourceId,
  streamPath,
  reconnectAttempt = 0,
  baseUrl = "",
}: BuildStreamUrlOptions): string {
  const path =
    streamPath && streamPath.trim().length > 0
      ? streamPath.trim()
      : `/api/v1/camera/stream/${encodeURIComponent(intersectionId)}`;

  const params = new URLSearchParams();
  if (sourceId && sourceId.trim().length > 0 && sourceId !== "auto") {
    params.set("source_id", sourceId.trim());
  }
  if (reconnectAttempt > 0) {
    params.set("retry", String(reconnectAttempt));
  }

  const query = params.toString();
  const fullPath = query ? `${path}?${query}` : path;
  return resolveApiUrl(fullPath, baseUrl);
}

export function parseCameraStatusResponse(raw: unknown): CameraStatusResponse {
  if (!raw || typeof raw !== "object") {
    throw new Error("Invalid camera status payload");
  }
  const record = raw as Record<string, unknown>;
  if (!Array.isArray(record.cameras)) {
    throw new Error("Invalid camera status payload: missing cameras array");
  }

  const cameras: IntersectionCameraStatus[] = record.cameras.map((entry) => {
    const cam = (entry ?? {}) as Record<string, unknown>;
    const intersectionId = String(cam.intersection_id ?? "");
    if (!intersectionId) {
      throw new Error("Invalid camera status item: missing intersection_id");
    }
    const sourcesRaw = Array.isArray(cam.sources) ? cam.sources : [];
    const sources: CameraSourceStatus[] = sourcesRaw.map((srcItem) => {
      const src = (srcItem ?? {}) as Record<string, unknown>;
      return {
        source_id: String(src.source_id ?? ""),
        has_frame: Boolean(src.has_frame),
        latest_frame_id:
          typeof src.latest_frame_id === "number" ? src.latest_frame_id : null,
        last_updated: typeof src.last_updated === "string" ? src.last_updated : null,
        frame_bytes_len:
          typeof src.frame_bytes_len === "number" ? src.frame_bytes_len : 0,
        active_viewers:
          typeof src.active_viewers === "number" ? src.active_viewers : 0,
      };
    });

    return {
      intersection_id: intersectionId,
      intersection_name: String(cam.intersection_name ?? intersectionId),
      has_frame: Boolean(cam.has_frame),
      latest_source_id:
        typeof cam.latest_source_id === "string" ? cam.latest_source_id : null,
      latest_frame_id:
        typeof cam.latest_frame_id === "number" ? cam.latest_frame_id : null,
      stream_url:
        typeof cam.stream_url === "string" && cam.stream_url
          ? cam.stream_url
          : `/api/v1/camera/stream/${encodeURIComponent(intersectionId)}`,
      ingest_url:
        typeof cam.ingest_url === "string" && cam.ingest_url
          ? cam.ingest_url
          : `/api/v1/camera/frames/${encodeURIComponent(intersectionId)}`,
      last_updated: typeof cam.last_updated === "string" ? cam.last_updated : null,
      frame_bytes_len:
        typeof cam.frame_bytes_len === "number" ? cam.frame_bytes_len : 0,
      active_viewers:
        typeof cam.active_viewers === "number" ? cam.active_viewers : 0,
      sources,
    };
  });

  return {
    total_intersections:
      typeof record.total_intersections === "number"
        ? record.total_intersections
        : cameras.length,
    active_cameras:
      typeof record.active_cameras === "number"
        ? record.active_cameras
        : cameras.filter((c) => c.has_frame).length,
    cameras,
  };
}

export interface CameraIntersectionOption {
  intersection_id: string;
  name: string;
  has_frame: boolean;
  latest_source_id: string | null;
}

export function getCameraIntersectionOptions(
  cameraStatus: CameraStatusResponse | null,
  topology: CityTopology | null
): CameraIntersectionOption[] {
  const statusMap = new Map(
    (cameraStatus?.cameras ?? []).map((cam) => [cam.intersection_id, cam])
  );

  const baseList =
    topology && topology.intersections.length > 0
      ? topology.intersections.map((i) => ({
          intersection_id: i.intersection_id,
          name: i.name,
        }))
      : cameraStatus && cameraStatus.cameras.length > 0
        ? cameraStatus.cameras.map((c) => ({
            intersection_id: c.intersection_id,
            name: c.intersection_name,
          }))
        : [...CANONICAL_INTERSECTIONS];

  return baseList
    .map((item) => {
      const cam = statusMap.get(item.intersection_id);
      return {
        intersection_id: item.intersection_id,
        name: item.name,
        has_frame: cam?.has_frame ?? false,
        latest_source_id: cam?.latest_source_id ?? null,
      };
    })
    .sort((a, b) => a.intersection_id.localeCompare(b.intersection_id));
}

export function getSelectedIntersectionCamera(
  cameraStatus: CameraStatusResponse | null,
  intersectionId: string
): IntersectionCameraStatus | null {
  if (!cameraStatus) return null;
  return (
    cameraStatus.cameras.find((cam) => cam.intersection_id === intersectionId) ??
    null
  );
}

export function deriveCameraDisplayState(params: {
  selectedCamera: IntersectionCameraStatus | null;
  streamPhase: StreamPhase;
  statusError: string | null;
  backendConnected: boolean;
}): {
  status: CameraBadgeStatus;
  pillClass: "ok" | "warn" | "error" | "info";
  detailText: string;
} {
  const { selectedCamera, streamPhase, statusError, backendConnected } = params;

  if (!backendConnected || statusError) {
    return {
      status: "DISCONNECTED",
      pillClass: "error",
      detailText: statusError || "Backend camera service unreachable",
    };
  }

  if (!selectedCamera || !selectedCamera.has_frame) {
    return {
      status: "WAITING FOR CAMERA",
      pillClass: "warn",
      detailText: "No annotated frames received yet for this intersection",
    };
  }

  if (streamPhase === "error") {
    return {
      status: "ERROR",
      pillClass: "error",
      detailText: "MJPEG stream interrupted. Reconnecting...",
    };
  }

  if (streamPhase === "live") {
    return {
      status: "LIVE",
      pillClass: "ok",
      detailText: "Streaming live YOLO-annotated surveillance frames",
    };
  }

  return {
    status: "CONNECTING",
    pillClass: "info",
    detailText: "Opening MJPEG camera stream...",
  };
}

export function formatBytes(bytes: number): string {
  if (bytes <= 0) return "0 B";
  if (bytes < 1024) return `${bytes} B`;
  return `${(bytes / 1024).toFixed(1)} KB`;
}
