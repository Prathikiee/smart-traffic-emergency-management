import type {
  AdaptiveTimingRecommendation,
  CameraStatusResponse,
  CityTopology,
  DashboardSnapshot,
  EdgeWeight,
  EmergencyAlert,
  EmergencyRoute,
  EmergencyRouteStatusResponse,
  HealthStatus,
  PreemptionStatusResponse,
  V2VMessage,
  V2VStatusResponse,
} from "../types/contracts";
import { parseCameraStatusResponse } from "../utils/cameraHelpers";

async function fetchJson<T>(
  url: string,
  errorPrefix: string,
  signal?: AbortSignal
): Promise<T> {
  const response = await fetch(url, { signal });
  if (!response.ok) {
    throw new Error(`${errorPrefix} (HTTP ${response.status})`);
  }
  return response.json() as Promise<T>;
}

export function fetchHealth(): Promise<HealthStatus> {
  return fetchJson<HealthStatus>("/api/health", "Health check failed");
}

export function fetchTopology(): Promise<CityTopology> {
  return fetchJson<CityTopology>("/api/v1/topology", "Topology fetch failed");
}

export function fetchStateSnapshot(): Promise<DashboardSnapshot> {
  return fetchJson<DashboardSnapshot>("/api/v1/state", "State snapshot fetch failed");
}

export function fetchNetworkWeights(): Promise<Record<string, EdgeWeight>> {
  return fetchJson<Record<string, EdgeWeight>>(
    "/api/v1/network/weights",
    "Network weights fetch failed"
  );
}

export function fetchSignalRecommendations(): Promise<
  Record<string, AdaptiveTimingRecommendation>
> {
  return fetchJson<Record<string, AdaptiveTimingRecommendation>>(
    "/api/v1/signals/recommendations",
    "Signal recommendations fetch failed"
  );
}

export function fetchActiveEmergencies(
  signal?: AbortSignal
): Promise<{
  vehicles: EmergencyAlert[];
  routes: Record<string, EmergencyRoute>;
}> {
  return fetchJson<{
    vehicles: EmergencyAlert[];
    routes: Record<string, EmergencyRoute>;
  }>("/api/v1/emergency/active", "Active emergencies fetch failed", signal);
}

export function fetchEmergencyHistory(
  limit = 20,
  signal?: AbortSignal
): Promise<EmergencyAlert[]> {
  return fetchJson<EmergencyAlert[]>(
    `/api/v1/emergency/history?limit=${limit}`,
    "Emergency history fetch failed",
    signal
  );
}

export function fetchEmergencyRoute(
  identifier: string,
  signal?: AbortSignal
): Promise<EmergencyRouteStatusResponse> {
  return fetchJson<EmergencyRouteStatusResponse>(
    `/api/v1/emergency/${encodeURIComponent(identifier)}/route`,
    "Emergency route fetch failed",
    signal
  );
}

export function fetchV2VAlerts(
  limit = 50,
  signal?: AbortSignal
): Promise<V2VMessage[]> {
  return fetchJson<V2VMessage[]>(
    `/api/v1/v2v/alerts?limit=${limit}`,
    "V2V alerts fetch failed",
    signal
  );
}

export function fetchV2VStatus(
  limit = 50,
  signal?: AbortSignal
): Promise<V2VStatusResponse> {
  return fetchJson<V2VStatusResponse>(
    `/api/v1/v2v/status?limit=${limit}`,
    "V2V status fetch failed",
    signal
  );
}

export function fetchPreemptionStatus(
  signal?: AbortSignal
): Promise<PreemptionStatusResponse> {
  return fetchJson<PreemptionStatusResponse>(
    "/api/v1/signals/preemptions",
    "Preemption status fetch failed",
    signal
  );
}

export async function fetchCameraStatus(
  signal?: AbortSignal
): Promise<CameraStatusResponse> {
  const raw = await fetchJson<unknown>(
    "/api/v1/camera/status",
    "Camera status fetch failed",
    signal
  );
  return parseCameraStatusResponse(raw);
}
