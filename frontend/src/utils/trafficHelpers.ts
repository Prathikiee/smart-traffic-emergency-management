import type {
  CongestionLevel,
  DataSourceMode,
  IntersectionLiveState,
  SignalColor,
  SignalControlMode,
} from "../types/contracts";

export function getCongestionColor(level: CongestionLevel): string {
  switch (level) {
    case "low":
      return "#10b981";
    case "moderate":
      return "#f59e0b";
    case "high":
      return "#ef4444";
    case "critical":
      return "#dc2626";
  }
}

export function getCongestionLabel(level: CongestionLevel): string {
  switch (level) {
    case "low":
      return "Low";
    case "moderate":
      return "Moderate";
    case "high":
      return "High";
    case "critical":
      return "Critical";
  }
}

export function densityToCongestion(density: number): CongestionLevel {
  if (density >= 0.85) return "critical";
  if (density >= 0.6) return "high";
  if (density >= 0.3) return "moderate";
  return "low";
}

export function getSignalDotColor(color: SignalColor | undefined): string {
  switch (color) {
    case "green":
      return "#10b981";
    case "yellow":
      return "#f59e0b";
    case "red":
    default:
      return "#ef4444";
  }
}

export function formatControlMode(mode: SignalControlMode): string {
  switch (mode) {
    case "adaptive":
      return "Adaptive";
    case "fixed":
      return "Fixed";
    case "preempted":
      return "Preempted";
    case "recovery":
      return "Recovery";
    case "manual":
      return "Manual";
  }
}

export function formatDataSourceMode(mode: DataSourceMode): {
  label: string;
  badgeText: string;
  isDemo: boolean;
} {
  switch (mode) {
    case "mock":
      return { label: "MOCK / SIMULATION", badgeText: "MOCK / SIMULATION", isDemo: true };
    case "cv_live":
      return { label: "LIVE CV", badgeText: "LIVE CV", isDemo: false };
    case "sumo":
      return { label: "MOCK / SIMULATION (SUMO)", badgeText: "MOCK / SIMULATION", isDemo: true };
    case "hybrid":
      return { label: "HYBRID (CV + MOCK)", badgeText: "HYBRID", isDemo: false };
  }
}

export function formatTelemetrySource(source?: string | null): {
  label: string;
  color: string;
  isLive: boolean;
} {
  switch (source) {
    case "cv_live":
      return { label: "LIVE CV", color: "#10b981", isLive: true };
    case "mock":
      return { label: "MOCK / SIMULATION", color: "#f59e0b", isLive: false };
    case "sumo":
      return { label: "SIMULATION (SUMO)", color: "#f59e0b", isLive: false };
    default:
      return { label: "AWAITING TELEMETRY", color: "#64748b", isLive: false };
  }
}

export function getIntersectionVehicleCount(state: IntersectionLiveState): number {
  if (typeof state.total_detected_vehicles === "number") {
    return state.total_detected_vehicles;
  }
  const approaches = Object.values(state.approaches ?? {});
  return approaches.reduce((sum, app) => sum + (app?.total_vehicles ?? 0), 0);
}

export function hasIntersectionTelemetry(state: IntersectionLiveState): boolean {
  return Object.keys(state.approaches ?? {}).length > 0;
}

export function formatTime(isoOrDate: string | Date): string {
  const d = typeof isoOrDate === "string" ? new Date(isoOrDate) : isoOrDate;
  if (Number.isNaN(d.getTime())) return "--:--:--";
  return d.toLocaleTimeString([], {
    hour: "2-digit",
    minute: "2-digit",
    second: "2-digit",
  });
}

export function formatUptime(seconds: number): string {
  const hrs = Math.floor(seconds / 3600);
  const mins = Math.floor((seconds % 3600) / 60);
  const secs = Math.floor(seconds % 60);
  if (hrs > 0) return `${hrs}h ${mins}m ${secs}s`;
  if (mins > 0) return `${mins}m ${secs}s`;
  return `${secs}s`;
}
