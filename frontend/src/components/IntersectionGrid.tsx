import { Network } from "lucide-react";
import type { Direction, IntersectionLiveState } from "../types/contracts";
import {
  formatControlMode,
  getCongestionColor,
  getCongestionLabel,
  getIntersectionVehicleCount,
  getSignalDotColor,
  hasIntersectionTelemetry,
} from "../utils/trafficHelpers";

interface IntersectionGridProps {
  intersections: IntersectionLiveState[];
  loading: boolean;
}

const DIRECTIONS: Direction[] = ["N", "S", "E", "W"];

export function IntersectionGrid({
  intersections,
  loading,
}: IntersectionGridProps) {
  return (
    <section className="section-block" aria-label="Intersection Monitoring">
      <div className="section-header">
        <div className="section-title">
          <Network size={18} color="#60a5fa" />
          <span>Intersection Monitoring</span>
        </div>
        <span className="section-subtitle">
          Live state &amp; signal phase across {intersections.length} intersections
        </span>
      </div>

      {loading && intersections.length === 0 ? (
        <div className="panel-card">
          <p className="empty-note">Loading intersection topology and state...</p>
        </div>
      ) : intersections.length === 0 ? (
        <div className="panel-card">
          <p className="empty-note">
            Intersection state unavailable. Check backend connection.
          </p>
        </div>
      ) : (
        <div className="intersection-grid">
          {intersections.map((item) => {
            const { config, signal, avg_density, congestion_level, latest_recommendation } =
              item;
            const vehicleCount = getIntersectionVehicleCount(item);
            const telemetryAvailable = hasIntersectionTelemetry(item);
            const congestionColor = getCongestionColor(congestion_level);
            const isPreempted = signal.control_mode === "preempted";

            const nsRec =
              latest_recommendation?.recommended_ns_green_sec ??
              signal.recommended_phases.find((p) => p.phase_id === "NS")
                ?.recommended_green_sec;
            const ewRec =
              latest_recommendation?.recommended_ew_green_sec ??
              signal.recommended_phases.find((p) => p.phase_id === "EW")
                ?.recommended_green_sec;

            return (
              <article
                key={config.intersection_id}
                className={`intersection-card ${isPreempted ? "preempted" : ""}`}
              >
                <div className="int-card-top">
                  <div>
                    <div className="int-id">{config.intersection_id}</div>
                    <div className="int-name">{config.name}</div>
                  </div>
                  <span
                    className="badge"
                    style={{
                      backgroundColor: `${congestionColor}20`,
                      color: congestionColor,
                      border: `1px solid ${congestionColor}55`,
                    }}
                  >
                    {getCongestionLabel(congestion_level)}
                  </span>
                </div>

                <div className="int-metrics-row">
                  <div>
                    <div className="mini-stat-label">Vehicles</div>
                    <div className="mini-stat-val">
                      {telemetryAvailable ? vehicleCount : "0"}
                    </div>
                  </div>
                  <div>
                    <div className="mini-stat-label">Density</div>
                    <div className="mini-stat-val">
                      {Math.round(avg_density * 100)}%
                    </div>
                  </div>
                  <div>
                    <div className="mini-stat-label">Rec. Green</div>
                    <div className="mini-stat-val" style={{ fontSize: "0.82rem" }}>
                      {nsRec !== undefined && ewRec !== undefined
                        ? `${nsRec}s / ${ewRec}s`
                        : "—"}
                    </div>
                  </div>
                </div>

                <div className="signal-strip">
                  <div>
                    <span style={{ color: "var(--text-secondary)" }}>Phase: </span>
                    <strong className="mono">{signal.current_phase_id}</strong>
                    <span style={{ color: "var(--text-muted)", marginLeft: "0.4rem" }}>
                      ({Math.round(signal.remaining_sec)}s)
                    </span>
                  </div>
                  <div className="signal-dots" title="N / S / E / W signal colors">
                    {DIRECTIONS.map((dir) => (
                      <span key={dir} className="dir-pill">
                        {dir}
                        <span
                          className="dot"
                          style={{
                            backgroundColor: getSignalDotColor(
                              signal.phase_colors[dir]
                            ),
                          }}
                        />
                      </span>
                    ))}
                  </div>
                </div>

                <div
                  style={{
                    display: "flex",
                    alignItems: "center",
                    justifyContent: "space-between",
                    fontSize: "0.75rem",
                    color: "var(--text-secondary)",
                  }}
                >
                  <span>
                    Mode:{" "}
                    <strong
                      style={{
                        color: isPreempted ? "#fca5a5" : "#93c5fd",
                      }}
                    >
                      {formatControlMode(signal.control_mode)}
                    </strong>
                  </span>
                  <span className="mono" style={{ color: "var(--text-muted)" }}>
                    {signal.reason}
                  </span>
                </div>

                <div className="approach-list">
                  {telemetryAvailable ? (
                    Object.values(item.approaches).map(
                      (app) =>
                        app && (
                          <div key={app.approach_id} className="approach-row">
                            <span className="mono">{app.approach_id}</span>
                            <span>
                              {app.total_vehicles} veh ·{" "}
                              {Math.round(app.density_score * 100)}% (
                              {app.congestion_level})
                            </span>
                          </div>
                        )
                    )
                  ) : (
                    <div className="empty-note">
                      No CV approach telemetry received yet
                    </div>
                  )}
                </div>
              </article>
            );
          })}
        </div>
      )}
    </section>
  );
}
