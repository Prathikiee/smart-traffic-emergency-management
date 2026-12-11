import { Cpu } from "lucide-react";
import type { Direction, IntersectionLiveState } from "../types/contracts";
import { formatPreemptionDisplay } from "../utils/emergencyHelpers";
import { formatTime, getSignalDotColor } from "../utils/trafficHelpers";

interface AdaptiveSignalsPanelProps {
  intersections: IntersectionLiveState[];
}

const DIRECTIONS: Direction[] = ["N", "S", "E", "W"];

export function AdaptiveSignalsPanel({
  intersections,
}: AdaptiveSignalsPanelProps) {
  return (
    <section className="section-block" aria-label="Adaptive Signal Management">
      <div className="section-header">
        <div className="section-title">
          <Cpu size={18} color="#a78bfa" />
          <span>Adaptive Signal Management &amp; Preemption State</span>
        </div>
        <span className="section-subtitle">
          Simulation &amp; safety-clearances monitor (read-only view)
        </span>
      </div>

      <div className="panel-card table-wrap">
        {intersections.length === 0 ? (
          <p className="empty-note">No signal timing records available.</p>
        ) : (
          <table className="data-table">
            <thead>
              <tr>
                <th>Intersection</th>
                <th>Preemption &amp; Mode</th>
                <th>Phase Colors &amp; Clearance</th>
                <th>Recommended Green (NS / EW)</th>
                <th>Baseline / Wait Reduction</th>
                <th>Reason &amp; Restoration</th>
              </tr>
            </thead>
            <tbody>
              {intersections.map((item) => {
                const { config, signal, latest_recommendation } = item;
                const nsPhase = signal.recommended_phases.find(
                  (p) => p.phase_id === "NS"
                );
                const ewPhase = signal.recommended_phases.find(
                  (p) => p.phase_id === "EW"
                );

                const recNs =
                  latest_recommendation?.recommended_ns_green_sec ??
                  nsPhase?.recommended_green_sec;
                const recEw =
                  latest_recommendation?.recommended_ew_green_sec ??
                  ewPhase?.recommended_green_sec;
                const baseNs = nsPhase?.baseline_green_sec ?? 30;
                const baseEw = ewPhase?.baseline_green_sec ?? 30;

                const preemptInfo = formatPreemptionDisplay(signal);
                const pedRem = signal.pedestrian_clearance_remaining_sec ?? 0;

                return (
                  <tr key={config.intersection_id}>
                    <td>
                      <div className="mono" style={{ fontWeight: 700, color: "#93c5fd" }}>
                        {config.intersection_id}
                      </div>
                      <div style={{ fontSize: "0.75rem", color: "var(--text-secondary)" }}>
                        {config.name}
                      </div>
                    </td>
                    <td>
                      <span
                        className="badge"
                        style={{
                          backgroundColor: preemptInfo.bgColor,
                          color: preemptInfo.color,
                          border: `1px solid ${preemptInfo.color}55`,
                        }}
                      >
                        {preemptInfo.badgeLabel}
                      </span>
                      {signal.preempted_for_vehicle_id && (
                        <div
                          className="mono"
                          style={{ fontSize: "0.72rem", color: "#fca5a5", marginTop: "0.25rem" }}
                        >
                          For: {signal.preempted_for_vehicle_id}
                          {signal.target_approach_id ? ` · ${signal.target_approach_id}` : ""}
                        </div>
                      )}
                    </td>
                    <td>
                      <div style={{ display: "flex", alignItems: "center", gap: "0.5rem", flexWrap: "wrap" }}>
                        <strong className="mono">{signal.current_phase_id}</strong>
                        <span style={{ color: "var(--text-secondary)" }}>
                          {Math.round(signal.remaining_sec)}s / {signal.cycle_length_sec}s cycle
                        </span>
                      </div>
                      <div className="signal-dots" style={{ marginTop: "0.3rem" }}>
                        {DIRECTIONS.map((dir) => (
                          <span key={dir} className="dir-pill">
                            {dir}
                            <span
                              className="dot"
                              style={{ backgroundColor: getSignalDotColor(signal.phase_colors[dir]) }}
                            />
                          </span>
                        ))}
                        {pedRem > 0 && (
                          <span className="mono" style={{ fontSize: "0.7rem", color: "#7dd3fc" }}>
                            · Ped {pedRem.toFixed(1)}s
                          </span>
                        )}
                      </div>
                    </td>
                    <td className="mono">
                      {recNs !== undefined && recEw !== undefined
                        ? `NS: ${recNs}s · EW: ${recEw}s`
                        : "Unavailable"}
                    </td>
                    <td style={{ color: "var(--text-secondary)" }}>
                      <span className="mono">
                        {baseNs}s / {baseEw}s
                      </span>
                      {latest_recommendation ? (
                        <span style={{ color: "#6ee7b7", marginLeft: "0.5rem" }}>
                          (-{latest_recommendation.estimated_wait_reduction_pct.toFixed(1)}% wait)
                        </span>
                      ) : (
                        <span style={{ color: "var(--text-muted)", marginLeft: "0.4rem" }}>
                          (baseline)
                        </span>
                      )}
                    </td>
                    <td className="mono" style={{ fontSize: "0.74rem", color: "var(--text-muted)" }}>
                      <div>{signal.reason}</div>
                      {signal.restored_from_preemption_at && signal.control_mode === "adaptive" && (
                        <div style={{ color: "#6ee7b7", marginTop: "0.18rem" }}>
                          Restored adaptive: {formatTime(signal.restored_from_preemption_at)}
                        </div>
                      )}
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        )}
      </div>
    </section>
  );
}
