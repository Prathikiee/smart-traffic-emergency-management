import { Cpu } from "lucide-react";
import type { IntersectionLiveState } from "../types/contracts";
import {
  formatControlMode,
  getSignalDotColor,
} from "../utils/trafficHelpers";

interface AdaptiveSignalsPanelProps {
  intersections: IntersectionLiveState[];
}

export function AdaptiveSignalsPanel({
  intersections,
}: AdaptiveSignalsPanelProps) {
  return (
    <section className="section-block" aria-label="Adaptive Signal Management">
      <div className="section-header">
        <div className="section-title">
          <Cpu size={18} color="#a78bfa" />
          <span>Adaptive Signal Management</span>
        </div>
        <span className="section-subtitle">
          Simulation &amp; recommendation monitor (read-only view)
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
                <th>Signal Status</th>
                <th>Current Phase &amp; Timing</th>
                <th>Recommended Green (NS / EW)</th>
                <th>Baseline / Wait Reduction</th>
                <th>Reason</th>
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

                const isPreempted = signal.control_mode === "preempted";
                const statusBg = isPreempted
                  ? "rgba(239, 68, 68, 0.18)"
                  : "rgba(59, 130, 246, 0.16)";
                const statusColor = isPreempted ? "#fca5a5" : "#93c5fd";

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
                          backgroundColor: statusBg,
                          color: statusColor,
                        }}
                      >
                        {formatControlMode(signal.control_mode)}
                      </span>
                      {signal.preempted_for_vehicle_id && (
                        <div
                          className="mono"
                          style={{ fontSize: "0.72rem", color: "#fca5a5", marginTop: "0.25rem" }}
                        >
                          For: {signal.preempted_for_vehicle_id}
                        </div>
                      )}
                    </td>
                    <td>
                      <div style={{ display: "flex", alignItems: "center", gap: "0.5rem" }}>
                        <span
                          className="dot"
                          style={{
                            backgroundColor: getSignalDotColor(
                              signal.current_phase_id === "NS"
                                ? signal.phase_colors.N
                                : signal.phase_colors.E
                            ),
                          }}
                        />
                        <strong className="mono">{signal.current_phase_id}</strong>
                        <span style={{ color: "var(--text-secondary)" }}>
                          {Math.round(signal.remaining_sec)}s / {signal.cycle_length_sec}s cycle
                        </span>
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
                    <td className="mono" style={{ fontSize: "0.75rem", color: "var(--text-muted)" }}>
                      {signal.reason}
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
