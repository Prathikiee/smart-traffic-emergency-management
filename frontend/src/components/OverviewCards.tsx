import {
  Activity,
  AlertTriangle,
  Car,
  Cpu,
  Network,
} from "lucide-react";
import type { DashboardSnapshot, HealthStatus } from "../types/contracts";
import {
  densityToCongestion,
  formatDataSourceMode,
  getCongestionColor,
  getCongestionLabel,
  getIntersectionVehicleCount,
  hasIntersectionTelemetry,
} from "../utils/trafficHelpers";

interface OverviewCardsProps {
  snapshot: DashboardSnapshot | null;
  health: HealthStatus | null;
  topologyCount: number;
}

export function OverviewCards({
  snapshot,
  health,
  topologyCount,
}: OverviewCardsProps) {
  const intersections = snapshot ? Object.values(snapshot.intersections) : [];
  const totalIntersections =
    topologyCount ||
    intersections.length ||
    health?.intersections_loaded ||
    6;

  const anyTelemetry = intersections.some(hasIntersectionTelemetry);
  const liveCvCount = intersections.filter(
    (i) => i.telemetry_source === "cv_live"
  ).length;
  const totalVehicles = intersections.reduce(
    (sum, item) => sum + getIntersectionVehicleCount(item),
    0
  );

  const avgDensity = snapshot?.metrics.avg_network_density ?? 0;
  const congestionLevel = densityToCongestion(avgDensity);
  const congestionColor = getCongestionColor(congestionLevel);

  const activeEmergencies =
    snapshot?.metrics.active_emergency_count ??
    snapshot?.active_emergencies.length ??
    0;
  const preemptedCount = snapshot?.metrics.preempted_intersections ?? 0;

  const mode = snapshot?.mode ?? health?.mode ?? "mock";
  const modeInfo = formatDataSourceMode(mode);
  const simRunning = snapshot?.sim_running ?? health?.sim_running ?? false;

  return (
    <section className="section-block" aria-label="Overview KPIs">
      <div className="kpi-grid">
        <div className="kpi-card">
          <div className="kpi-label">
            <span>Total Intersections</span>
            <Network size={16} color="#60a5fa" />
          </div>
          <div className="kpi-value">{totalIntersections}</div>
          <div className="kpi-foot">
            {liveCvCount > 0
              ? `${liveCvCount}/${totalIntersections} reporting LIVE CV`
              : `${snapshot?.topology.city_name ?? "MetroGrid-6"} canonical nodes`}
          </div>
        </div>

        <div className="kpi-card">
          <div className="kpi-label">
            <span>Total Detected Vehicles</span>
            <Car size={16} color="#38bdf8" />
          </div>
          <div className="kpi-value">{snapshot ? totalVehicles : "—"}</div>
          <div className="kpi-foot">
            {!snapshot
              ? "Waiting for backend state"
              : liveCvCount > 0
                ? "Includes live CV camera detections"
                : anyTelemetry
                  ? "From mock / simulation telemetry"
                  : "No CV telemetry arrived yet"}
          </div>
        </div>

        <div className="kpi-card">
          <div className="kpi-label">
            <span>Congestion Level</span>
            <Activity size={16} color={congestionColor} />
          </div>
          <div className="kpi-value" style={{ color: congestionColor }}>
            {snapshot ? getCongestionLabel(congestionLevel) : "—"}
          </div>
          <div className="kpi-foot">
            {snapshot
              ? `Avg network density: ${Math.round(avgDensity * 100)}%`
              : "No density data yet"}
          </div>
        </div>

        <div className="kpi-card">
          <div className="kpi-label">
            <span>Active Emergency Alerts</span>
            <AlertTriangle
              size={16}
              color={activeEmergencies > 0 ? "#ef4444" : "#94a3b8"}
            />
          </div>
          <div
            className="kpi-value"
            style={{ color: activeEmergencies > 0 ? "#fca5a5" : undefined }}
          >
            {snapshot ? activeEmergencies : "—"}
          </div>
          <div className="kpi-foot">
            {preemptedCount > 0
              ? `${preemptedCount} intersection(s) preempted`
              : "No corridor preemption active"}
          </div>
        </div>

        <div className="kpi-card">
          <div className="kpi-label">
            <span>System Operating Mode</span>
            <Cpu size={16} color={modeInfo.isDemo ? "#f59e0b" : "#10b981"} />
          </div>
          <div
            className="kpi-value"
            style={{ fontSize: "1.25rem", paddingTop: "0.2rem" }}
          >
            {modeInfo.label}
          </div>
          <div className="kpi-foot">
            Simulation: {simRunning ? "Running" : "Idle"}
            {modeInfo.isDemo ? " · Demo/Mock Mode" : ""}
          </div>
        </div>
      </div>
    </section>
  );
}
