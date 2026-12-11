import { useState } from "react";
import {
  AlertTriangle,
  CheckCircle2,
  Navigation,
  Radio,
  ShieldAlert,
  ShieldCheck,
  TrafficCone,
} from "lucide-react";
import type {
  DataSourceMode,
  Direction,
  EdgeWeight,
  EmergencyAlert,
  EmergencyRoute,
  EmergencyRouteStatusResponse,
  IntersectionLiveState,
  V2VMessage,
  V2VStatusResponse,
} from "../types/contracts";
import {
  formatEmergencyOriginSource,
  formatLifecycleStage,
  formatPreemptionDisplay,
  formatV2VActionLabel,
  formatV2VTypeMeta,
  type EmergencyTimelineEntry,
} from "../utils/emergencyHelpers";
import {
  formatTime,
  getCongestionColor,
  getSignalDotColor,
} from "../utils/trafficHelpers";

interface EmergencyPanelProps {
  emergencies: EmergencyAlert[];
  resolvedEmergencies?: EmergencyAlert[];
  routes: Record<string, EmergencyRoute>;
  routeStatusByVehicle?: Record<string, EmergencyRouteStatusResponse>;
  v2vMessages: V2VMessage[];
  v2vStatus?: V2VStatusResponse | null;
  intersections?: IntersectionLiveState[];
  edgeWeights?: Record<string, EdgeWeight>;
  timelines?: Record<string, EmergencyTimelineEntry>;
  mode?: DataSourceMode;
  loading?: boolean;
  backendConnected?: boolean;
  error?: string | null;
}

const DIRECTIONS: Direction[] = ["N", "S", "E", "W"];

export function EmergencyPanel({
  emergencies,
  resolvedEmergencies = [],
  routes,
  routeStatusByVehicle = {},
  v2vMessages,
  v2vStatus = null,
  intersections = [],
  edgeWeights = {},
  timelines = {},
  mode,
  loading = false,
  backendConnected = true,
  error = null,
}: EmergencyPanelProps) {
  const [v2vFilter, setV2vFilter] = useState<"all" | "active" | "cancelled">("all");

  const filteredV2VMessages = v2vMessages.filter((msg) => {
    if (v2vFilter === "active") return msg.status !== "cancelled";
    if (v2vFilter === "cancelled") {
      return msg.status === "cancelled" || msg.message_type === "cancellation";
    }
    return true;
  });

  const relevantPreemptionSignals = intersections.filter(
    (item) =>
      item.signal.control_mode === "preempted" ||
      Boolean(item.signal.restored_from_preemption_at)
  );

  const isSimulationOnly = v2vStatus?.simulation_only ?? true;
  const activeV2VCount =
    v2vStatus?.active_instruction_count ??
    v2vMessages.filter((m) => m.status !== "cancelled").length;

  return (
    <section className="section-block" aria-label="Emergency Vehicle Priority">
      <div className="section-header">
        <div className="section-title">
          <AlertTriangle
            size={18}
            color={emergencies.length > 0 ? "#ef4444" : "#94a3b8"}
          />
          <span>Emergency Vehicle, Route Guidance &amp; V2V Coordination</span>
        </div>
        <span className="section-subtitle">
          {emergencies.length > 0
            ? `${emergencies.length} active emergency incident(s)`
            : resolvedEmergencies.length > 0
              ? `All clear · ${resolvedEmergencies.length} recent resolved`
              : "Monitoring CV emergency sightings, routes, and simulated V2V corridor"}
        </span>
      </div>

      {!backendConnected && error && (
        <div className="banner error" role="alert">
          <span>
            <strong>Emergency / V2V Feed Offline:</strong> {error}
          </span>
        </div>
      )}

      <div className="equal-two-col">
        {/* Left Column: Emergency Monitoring & Route Guidance */}
        <div className="panel-card" style={{ display: "flex", flexDirection: "column", gap: "0.95rem" }}>
          <div
            style={{
              display: "flex",
              alignItems: "center",
              justifyContent: "space-between",
              gap: "0.5rem",
              flexWrap: "wrap",
            }}
          >
            <h3 style={{ fontSize: "0.92rem", fontWeight: 600 }}>
              Emergency Overview &amp; Route Guidance
            </h3>
            <span className="badge" style={{ backgroundColor: "rgba(59, 130, 246, 0.14)", color: "#93c5fd" }}>
              {emergencies.length} Active · {resolvedEmergencies.length} Resolved
            </span>
          </div>

          {loading && emergencies.length === 0 && resolvedEmergencies.length === 0 ? (
            <div className="empty-state-box">
              <div style={{ fontWeight: 600 }}>Loading Emergency &amp; Route Telemetry...</div>
            </div>
          ) : emergencies.length === 0 ? (
            <div className="empty-state-box">
              <ShieldCheck size={28} color="#10b981" />
              <div style={{ fontWeight: 600, color: "var(--text-primary)" }}>
                No Active Emergency Alerts
              </div>
              <div style={{ fontSize: "0.8rem", maxWidth: "360px" }}>
                All corridors are running normally. When an emergency unit is detected or
                dispatched, its lifecycle, route, and priority status appear here.
              </div>
            </div>
          ) : (
            <div style={{ display: "flex", flexDirection: "column", gap: "0.85rem" }}>
              {emergencies.map((alert) => {
                const routeStatus = routeStatusByVehicle[alert.vehicle_id];
                const route = routes[alert.vehicle_id] ?? routeStatus?.route ?? undefined;
                const lifecycle = formatLifecycleStage(alert);
                const sourceMeta = formatEmergencyOriginSource(alert, mode);
                const timeline = timelines[alert.alert_id];
                const currentLocation = alert.intersection_id || alert.origin_node;
                const currentApproach =
                  alert.approach_id ?? alert.current_edge_id ?? "Unassigned";

                return (
                  <article key={alert.alert_id} className="emergency-card">
                    {/* Header Row: IDs, Type, Source & Lifecycle Badges */}
                    <div
                      style={{
                        display: "flex",
                        justifyContent: "space-between",
                        alignItems: "flex-start",
                        gap: "0.5rem",
                        flexWrap: "wrap",
                      }}
                    >
                      <div>
                        <div style={{ display: "flex", alignItems: "center", gap: "0.45rem", flexWrap: "wrap" }}>
                          <span className="mono" style={{ fontWeight: 700, color: "#fecaca" }}>
                            {alert.vehicle_id}
                          </span>
                          <span className="mono" style={{ fontSize: "0.74rem", color: "#cbd5e1" }}>
                            ({alert.alert_id})
                          </span>
                          <span
                            style={{
                              fontSize: "0.78rem",
                              textTransform: "capitalize",
                              color: "var(--text-secondary)",
                            }}
                          >
                            {alert.vehicle_type.replace(/_/g, " ")}
                            {alert.confidence !== null && alert.confidence !== undefined
                              ? ` · ${Math.round(alert.confidence * 100)}% conf`
                              : ""}
                          </span>
                        </div>
                      </div>

                      <div style={{ display: "flex", alignItems: "center", gap: "0.35rem", flexWrap: "wrap" }}>
                        <span
                          className="badge"
                          style={{
                            backgroundColor: "rgba(15, 23, 42, 0.7)",
                            color: sourceMeta.color,
                            border: `1px solid ${sourceMeta.color}55`,
                            fontSize: "0.66rem",
                          }}
                        >
                          {sourceMeta.label}
                        </span>
                        <span
                          className="badge"
                          style={{
                            backgroundColor: lifecycle.bgColor,
                            color: lifecycle.color,
                            border: `1px solid ${lifecycle.borderColor}`,
                          }}
                        >
                          P{alert.priority_level} · {lifecycle.label}
                        </span>
                      </div>
                    </div>

                    {/* Metadata Grid */}
                    <div
                      style={{
                        display: "grid",
                        gridTemplateColumns: "repeat(2, minmax(0, 1fr))",
                        gap: "0.45rem 0.75rem",
                        fontSize: "0.79rem",
                      }}
                    >
                      <div>
                        <span style={{ color: "var(--text-muted)" }}>Intersection / Approach: </span>
                        <span className="mono">
                          {currentLocation} · {currentApproach}
                        </span>
                      </div>
                      <div>
                        <span style={{ color: "var(--text-muted)" }}>Destination: </span>
                        <span className="mono">{alert.destination_node}</span>
                      </div>
                      <div>
                        <span style={{ color: "var(--text-muted)" }}>Activated / Updated: </span>
                        <span className="mono">
                          {timeline?.activatedAt
                            ? `${formatTime(timeline.activatedAt)}`
                            : formatTime(alert.timestamp)}
                        </span>
                      </div>
                      <div>
                        <span style={{ color: "var(--text-muted)" }}>Detected / Speed: </span>
                        <span className="mono">
                          {timeline?.detectedAt ? formatTime(timeline.detectedAt) : formatTime(alert.timestamp)} ·{" "}
                          {alert.speed_mps.toFixed(1)} m/s
                        </span>
                      </div>
                    </div>

                    {/* Route Guidance Details */}
                    {route ? (
                      <div
                        style={{
                          borderTop: "1px solid rgba(239, 68, 68, 0.25)",
                          paddingTop: "0.65rem",
                          display: "flex",
                          flexDirection: "column",
                          gap: "0.5rem",
                        }}
                      >
                        <div
                          style={{
                            display: "flex",
                            alignItems: "center",
                            justifyContent: "space-between",
                            gap: "0.45rem",
                            flexWrap: "wrap",
                            fontSize: "0.78rem",
                          }}
                        >
                          <span
                            style={{
                              display: "inline-flex",
                              alignItems: "center",
                              gap: "0.35rem",
                              color: "#93c5fd",
                              fontWeight: 600,
                            }}
                          >
                            <Navigation size={13} /> Corridor Route ({route.route_id})
                            {route.recalculation_count && route.recalculation_count > 0 ? (
                              <span
                                className="badge"
                                style={{
                                  backgroundColor: "rgba(56, 189, 248, 0.16)",
                                  color: "#7dd3fc",
                                  fontSize: "0.66rem",
                                }}
                              >
                                Rerouted x{route.recalculation_count}
                                {route.recalculation_reason
                                  ? ` (${route.recalculation_reason})`
                                  : ""}
                              </span>
                            ) : null}
                          </span>
                          <span className="mono" style={{ color: "#6ee7b7", fontSize: "0.74rem" }}>
                            Cost {(route.total_cost_sec ?? route.estimated_travel_time_sec).toFixed(1)}s · ETA{" "}
                            {Math.round(route.estimated_travel_time_sec)}s · Saved{" "}
                            {Math.round(route.time_saved_sec)}s
                          </span>
                        </div>

                        {/* Node Sequence */}
                        <div className="route-chips">
                          {route.node_sequence.map((node, idx) => (
                            <span key={`${node}-${idx}`} className="route-chip">
                              {node}
                              {idx < route.node_sequence.length - 1 ? " →" : ""}
                            </span>
                          ))}
                        </div>

                        {/* Edge Sequence with Live Congestion Color */}
                        {route.edge_sequence.length > 0 && (
                          <div style={{ display: "flex", alignItems: "center", gap: "0.35rem", flexWrap: "wrap", fontSize: "0.72rem" }}>
                            <span style={{ color: "var(--text-muted)" }}>Edges:</span>
                            {route.edge_sequence.map((eid) => {
                              const ew = edgeWeights[eid];
                              const edgeColor = ew ? getCongestionColor(ew.congestion_level) : "#64748b";
                              return (
                                <span
                                  key={eid}
                                  className="mono"
                                  style={{
                                    padding: "0.14rem 0.42rem",
                                    borderRadius: "4px",
                                    backgroundColor: "rgba(15, 23, 42, 0.7)",
                                    border: `1px solid ${edgeColor}66`,
                                    color: "#cbd5e1",
                                  }}
                                >
                                  {eid}
                                  {ew ? ` (${Math.round(ew.density_score * 100)}%)` : ""}
                                </span>
                              );
                            })}
                          </div>
                        )}

                        {/* Blocked / Avoided Edges */}
                        {(route.avoided_blocked_edges?.length ?? routeStatus?.avoided_blocked_edges?.length ?? 0) > 0 && (
                          <div style={{ display: "flex", alignItems: "center", gap: "0.35rem", flexWrap: "wrap", fontSize: "0.72rem", color: "#fcd34d" }}>
                            <TrafficCone size={13} />
                            <span>Avoided blocked edges:</span>
                            <span className="mono">
                              {(route.avoided_blocked_edges?.length
                                ? route.avoided_blocked_edges
                                : routeStatus?.avoided_blocked_edges ?? []
                              ).join(", ")}
                            </span>
                          </div>
                        )}

                        {/* Upcoming Corridor Intersections & ETAs */}
                        {route.upcoming_intersections && route.upcoming_intersections.length > 0 && (
                          <div style={{ display: "flex", flexWrap: "wrap", gap: "0.4rem", marginTop: "0.15rem" }}>
                            {route.upcoming_intersections.map((j) => (
                              <span
                                key={`${j.intersection_id}-${j.approach_direction}`}
                                className="mono"
                                style={{
                                  fontSize: "0.7rem",
                                  padding: "0.16rem 0.45rem",
                                  borderRadius: "4px",
                                  backgroundColor: j.preemption_required
                                    ? "rgba(239, 68, 68, 0.14)"
                                    : "rgba(15, 23, 42, 0.65)",
                                  border: `1px solid ${j.preemption_required ? "rgba(239, 68, 68, 0.4)" : "var(--border-subtle)"}`,
                                  color: "#e2e8f0",
                                }}
                              >
                                {j.intersection_id} ({j.approach_direction}) · ETA {Math.round(j.eta_sec)}s
                                {j.preemption_required ? " · PREEMPT" : ""}
                              </span>
                            ))}
                          </div>
                        )}
                      </div>
                    ) : routeStatus && !routeStatus.reachable ? (
                      <div
                        className="banner error"
                        style={{ padding: "0.55rem 0.75rem", fontSize: "0.76rem" }}
                      >
                        <span>
                          <strong>Route Unreachable:</strong>{" "}
                          {routeStatus.detail ?? routeStatus.reason ?? "No clear path"}
                          {routeStatus.avoided_blocked_edges.length > 0
                            ? ` (Blocked: ${routeStatus.avoided_blocked_edges.join(", ")})`
                            : ""}
                        </span>
                      </div>
                    ) : (
                      <div className="empty-note">
                        {alert.destination_node === "PENDING"
                          ? "Awaiting destination assignment to compute corridor route"
                          : "Computing congestion-aware route from backend..."}
                      </div>
                    )}
                  </article>
                );
              })}
            </div>
          )}

          {/* Resolved Emergencies History */}
          {resolvedEmergencies.length > 0 && (
            <div
              style={{
                borderTop: "1px solid var(--border-subtle)",
                paddingTop: "0.85rem",
                display: "flex",
                flexDirection: "column",
                gap: "0.55rem",
              }}
            >
              <div
                style={{
                  display: "flex",
                  alignItems: "center",
                  justifyContent: "space-between",
                  fontSize: "0.8rem",
                  color: "var(--text-secondary)",
                }}
              >
                <span style={{ display: "inline-flex", alignItems: "center", gap: "0.35rem", fontWeight: 600 }}>
                  <CheckCircle2 size={14} color="#10b981" />
                  Recently Resolved Emergencies
                </span>
                <span className="mono">{resolvedEmergencies.length} event(s)</span>
              </div>

              <div style={{ display: "flex", flexDirection: "column", gap: "0.45rem" }}>
                {resolvedEmergencies.slice(0, 5).map((item) => {
                  const timeline = timelines[item.alert_id];
                  const stage = formatLifecycleStage(item);
                  const srcMeta = formatEmergencyOriginSource(item, mode);
                  return (
                    <div
                      key={`${item.alert_id}-${item.timestamp}`}
                      style={{
                        padding: "0.55rem 0.75rem",
                        borderRadius: "var(--radius-sm)",
                        backgroundColor: "rgba(16, 185, 129, 0.06)",
                        border: "1px solid rgba(16, 185, 129, 0.28)",
                        display: "flex",
                        alignItems: "center",
                        justifyContent: "space-between",
                        gap: "0.5rem",
                        flexWrap: "wrap",
                        fontSize: "0.75rem",
                      }}
                    >
                      <div style={{ display: "flex", flexDirection: "column", gap: "0.15rem" }}>
                        <div>
                          <strong className="mono" style={{ color: "#6ee7b7" }}>
                            {item.vehicle_id}
                          </strong>{" "}
                          <span className="mono" style={{ color: "var(--text-muted)" }}>
                            ({item.alert_id})
                          </span>{" "}
                          <span style={{ color: "var(--text-secondary)", textTransform: "capitalize" }}>
                            · {item.vehicle_type.replace(/_/g, " ")} at{" "}
                            {item.intersection_id ?? item.origin_node}
                            {item.approach_id ? ` (${item.approach_id})` : ""}
                          </span>
                        </div>
                        <div className="mono" style={{ fontSize: "0.7rem", color: "var(--text-muted)" }}>
                          {timeline?.activatedAt
                            ? `Activated ${formatTime(timeline.activatedAt)} · `
                            : ""}
                          Resolved {formatTime(timeline?.resolvedAt ?? item.timestamp)}
                        </div>
                      </div>
                      <div style={{ display: "flex", alignItems: "center", gap: "0.35rem", flexWrap: "wrap" }}>
                        <span
                          className="badge"
                          style={{
                            backgroundColor: "rgba(15, 23, 42, 0.7)",
                            color: srcMeta.color,
                            border: `1px solid ${srcMeta.color}55`,
                            fontSize: "0.64rem",
                          }}
                        >
                          {srcMeta.label}
                        </span>
                        <span
                          className="badge"
                          style={{
                            backgroundColor: stage.bgColor,
                            color: stage.color,
                            border: `1px solid ${stage.borderColor}`,
                            fontSize: "0.68rem",
                          }}
                        >
                          {stage.label}
                        </span>
                      </div>
                    </div>
                  );
                })}
              </div>
            </div>
          )}
        </div>

        {/* Right Column: Simulated V2V Coordination Panel */}
        <div className="panel-card" style={{ display: "flex", flexDirection: "column", gap: "0.8rem" }}>
          <div
            style={{
              display: "flex",
              alignItems: "center",
              justifyContent: "space-between",
              gap: "0.5rem",
              flexWrap: "wrap",
            }}
          >
            <h3
              style={{
                fontSize: "0.92rem",
                fontWeight: 600,
                display: "flex",
                alignItems: "center",
                gap: "0.4rem",
              }}
            >
              <Radio size={15} color="#38bdf8" />
              Simulated V2V Priority Coordination
            </h3>
            <span
              className="badge"
              style={{
                backgroundColor: "rgba(245, 158, 11, 0.14)",
                color: "#fcd34d",
                border: "1px solid rgba(245, 158, 11, 0.4)",
                fontSize: "0.68rem",
              }}
            >
              {isSimulationOnly ? "SOFTWARE SIMULATION ONLY" : "V2V"}
            </span>
          </div>

          {/* Explicit Simulated Disclaimer Banner */}
          <div
            style={{
              padding: "0.5rem 0.7rem",
              borderRadius: "var(--radius-sm)",
              backgroundColor: "rgba(56, 189, 248, 0.08)",
              border: "1px solid rgba(56, 189, 248, 0.25)",
              fontSize: "0.74rem",
              color: "#bae6fd",
              display: "flex",
              justifyContent: "space-between",
              gap: "0.5rem",
              flexWrap: "wrap",
            }}
          >
            <span>
              <strong>Simulated V2V Bus:</strong> Software corridor warnings &amp; yield
              instructions only (no DSRC / C-V2X hardware radio).
            </span>
            <span className="mono" style={{ color: "#7dd3fc" }}>
              {activeV2VCount} active · {v2vStatus?.total_v2v_alerts_sent ?? v2vMessages.length} total
            </span>
          </div>

          {/* Filter Pills */}
          <div style={{ display: "flex", alignItems: "center", gap: "0.4rem", flexWrap: "wrap" }}>
            {(["all", "active", "cancelled"] as const).map((modeKey) => (
              <button
                key={modeKey}
                type="button"
                className="btn-refresh"
                style={{
                  padding: "0.22rem 0.6rem",
                  fontSize: "0.72rem",
                  backgroundColor:
                    v2vFilter === modeKey ? "rgba(59, 130, 246, 0.28)" : undefined,
                  borderColor:
                    v2vFilter === modeKey ? "rgba(59, 130, 246, 0.6)" : undefined,
                }}
                onClick={() => setV2vFilter(modeKey)}
              >
                {modeKey === "all"
                  ? `All (${v2vMessages.length})`
                  : modeKey === "active"
                    ? `Active (${v2vMessages.filter((m) => m.status !== "cancelled").length})`
                    : `Cancelled (${v2vMessages.filter((m) => m.status === "cancelled" || m.message_type === "cancellation").length})`}
              </button>
            ))}
          </div>

          {loading && v2vMessages.length === 0 ? (
            <div className="empty-state-box">
              <div style={{ fontWeight: 600 }}>Loading V2V Coordination Stream...</div>
            </div>
          ) : filteredV2VMessages.length === 0 ? (
            <div className="empty-state-box">
              <div style={{ fontWeight: 600, color: "var(--text-primary)" }}>
                No Matching Simulated V2V Broadcasts
              </div>
              <div style={{ fontSize: "0.8rem" }}>
                Targeted warning, yield, and cancellation instructions will appear here
                during active emergency corridor routing.
              </div>
            </div>
          ) : (
            <div className="event-log" style={{ maxHeight: "360px" }}>
              {filteredV2VMessages.slice(0, 15).map((msg) => {
                const typeMeta = formatV2VTypeMeta(msg);
                const statusBadge =
                  msg.status === "cancelled" || msg.message_type === "cancellation"
                    ? "CANCELLED"
                    : "ACTIVE";

                return (
                  <div
                    key={msg.message_id}
                    className="event-row"
                    style={{
                      flexDirection: "column",
                      alignItems: "stretch",
                      gap: "0.35rem",
                      opacity: statusBadge === "CANCELLED" && msg.message_type !== "cancellation" ? 0.72 : 1,
                    }}
                  >
                    <div
                      style={{
                        display: "flex",
                        alignItems: "center",
                        justifyContent: "space-between",
                        gap: "0.45rem",
                        flexWrap: "wrap",
                      }}
                    >
                      <div style={{ display: "flex", alignItems: "center", gap: "0.35rem", flexWrap: "wrap" }}>
                        <span
                          className="badge"
                          style={{
                            backgroundColor: typeMeta.bgColor,
                            color: typeMeta.color,
                            border: `1px solid ${typeMeta.borderColor}`,
                            fontSize: "0.66rem",
                          }}
                        >
                          {typeMeta.typeLabel}
                        </span>
                        <span className="mono" style={{ fontWeight: 700, color: "#93c5fd" }}>
                          {msg.sender_vehicle_id}
                        </span>
                        {(msg.emergency_id || msg.alert_id) && (
                          <span className="mono" style={{ fontSize: "0.7rem", color: "var(--text-muted)" }}>
                            [{msg.emergency_id ?? msg.alert_id}]
                          </span>
                        )}
                      </div>

                      <div style={{ display: "flex", alignItems: "center", gap: "0.35rem" }}>
                        <span
                          className="mono"
                          style={{
                            fontSize: "0.68rem",
                            fontWeight: 700,
                            padding: "0.1rem 0.38rem",
                            borderRadius: "4px",
                            backgroundColor: "rgba(15, 23, 42, 0.8)",
                            color: statusBadge === "ACTIVE" ? "#fca5a5" : "#6ee7b7",
                          }}
                        >
                          {statusBadge}
                        </span>
                        <span className="mono" style={{ fontSize: "0.68rem", color: "#cbd5e1" }}>
                          {formatV2VActionLabel(msg.action)}
                        </span>
                      </div>
                    </div>

                    <div style={{ fontSize: "0.78rem", color: "var(--text-primary)" }}>
                      {msg.message}
                    </div>

                    <div
                      className="mono"
                      style={{
                        display: "flex",
                        flexWrap: "wrap",
                        gap: "0.45rem 0.75rem",
                        fontSize: "0.7rem",
                        color: "var(--text-muted)",
                      }}
                    >
                      <span>
                        Intersections: {msg.target_intersection_ids?.join(", ") || "—"}
                      </span>
                      <span>Edges: {msg.target_edge_ids.join(", ") || "—"}</span>
                      {msg.target_vehicle_ids.length > 0 && (
                        <span>Vehicles: {msg.target_vehicle_ids.join(", ")}</span>
                      )}
                      <span>
                        Sent {formatTime(msg.timestamp)} · Expires {formatTime(msg.expires_at)}
                      </span>
                    </div>
                  </div>
                );
              })}
            </div>
          )}
        </div>
      </div>

      {/* Live Signal Preemption Transition Status Strip */}
      {relevantPreemptionSignals.length > 0 && (
        <div className="panel-card" style={{ display: "flex", flexDirection: "column", gap: "0.65rem" }}>
          <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", flexWrap: "wrap", gap: "0.5rem" }}>
            <h3
              style={{
                fontSize: "0.88rem",
                fontWeight: 600,
                display: "flex",
                alignItems: "center",
                gap: "0.4rem",
              }}
            >
              <ShieldAlert size={15} color="#f59e0b" />
              Emergency Signal Preemption Transitions
            </h3>
            <span style={{ fontSize: "0.74rem", color: "var(--text-secondary)" }}>
              Safety clearance stages enforced before Priority Green confirmation
            </span>
          </div>

          <div
            style={{
              display: "grid",
              gridTemplateColumns: "repeat(auto-fit, minmax(260px, 1fr))",
              gap: "0.65rem",
            }}
          >
            {relevantPreemptionSignals.map((item) => {
              const { signal } = item;
              const pMeta = formatPreemptionDisplay(signal);
              const pedRem = signal.pedestrian_clearance_remaining_sec ?? 0;

              return (
                <div
                  key={signal.intersection_id}
                  style={{
                    padding: "0.65rem 0.8rem",
                    borderRadius: "var(--radius-sm)",
                    backgroundColor: "rgba(15, 23, 42, 0.75)",
                    border: `1px solid ${pMeta.color}55`,
                    display: "flex",
                    flexDirection: "column",
                    gap: "0.4rem",
                    fontSize: "0.76rem",
                  }}
                >
                  <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", gap: "0.4rem" }}>
                    <span className="mono" style={{ fontWeight: 700, color: "#93c5fd" }}>
                      {signal.intersection_id}
                      {signal.target_approach_id ? ` · ${signal.target_approach_id}` : ""}
                    </span>
                    <span
                      className="badge"
                      style={{
                        backgroundColor: pMeta.bgColor,
                        color: pMeta.color,
                        border: `1px solid ${pMeta.color}55`,
                        fontSize: "0.68rem",
                      }}
                    >
                      {pMeta.badgeLabel}
                    </span>
                  </div>

                  <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", gap: "0.5rem" }}>
                    <div className="signal-dots">
                      {DIRECTIONS.map((dir) => (
                        <span key={dir} className="dir-pill">
                          {dir}
                          <span
                            className="dot"
                            style={{ backgroundColor: getSignalDotColor(signal.phase_colors[dir]) }}
                          />
                        </span>
                      ))}
                    </div>
                    <span className="mono" style={{ color: "var(--text-secondary)" }}>
                      {Math.round(signal.remaining_sec)}s rem
                    </span>
                  </div>

                  <div className="mono" style={{ fontSize: "0.7rem", color: "var(--text-muted)" }}>
                    {signal.preempted_for_vehicle_id
                      ? `Unit: ${signal.preempted_for_vehicle_id}`
                      : signal.restored_from_preemption_at
                        ? `Restored at ${formatTime(signal.restored_from_preemption_at)}`
                        : signal.reason}
                    {pedRem > 0 ? ` · Ped Clearance ${pedRem.toFixed(1)}s` : ""}
                  </div>
                </div>
              );
            })}
          </div>
        </div>
      )}
    </section>
  );
}
