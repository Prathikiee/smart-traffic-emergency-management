import type { HealthStatus } from "../types/contracts";

export async function fetchHealth(): Promise<HealthStatus> {
  const response = await fetch("/api/health");
  if (!response.ok) {
    throw new Error(`Health check failed with status ${response.status}`);
  }
  return response.json() as Promise<HealthStatus>;
}

export async function fetchStateSnapshot(): Promise<unknown> {
  const response = await fetch("/api/v1/state");
  if (!response.ok) {
    throw new Error(`State snapshot fetch failed with status ${response.status}`);
  }
  return response.json();
}
