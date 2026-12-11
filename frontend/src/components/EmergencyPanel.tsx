import { AlertTriangle, Navigation, Radio, ShieldCheck } from "lucide-react";
import type {
  EmergencyAlert,
  EmergencyRoute,
  V2VMessage,
} from "../types/contracts";
import { formatTime } from "../utils/trafficHelpers";

interface EmergencyPanelProps {
  emergencies: EmergencyAlert[];
  routes: Record<string, EmergencyRoute>;
  v2vMessages: V2VMessage[];
}

export function EmergencyPanel({
  emergencies,
  routes,
  v2vMessages,
}: EmergencyPanelProps) {
  return (
    <section className="section-block" aria-label="Emergency Vehicle Priority">
      <div className="section-header">
        <div className="section-title">
          <AlertTriangle
            size={18}
            color={emergencies.length > 0 ? "#ef4444" : "#94a3b8"}
          />
          <span>Emergency Vehicle &amp; Corridor Priority</span>
        </div>
        <span className="section-subtitle">
          {emergencies.length > 0
            ? `${emergencies.length} active emergency dispatch(es)`
            : "Monitoring emergency telemetry & V2V corridor"}
        </span>
      </div>

      <div className="equal-two-col">
        {/* Active Emergency Alerts & Routes */}
        <div className="panel-card">
          <h3 style={{ fontSize: "0.9rem", fontWeight: 600, marginBottom: "0.8rem" }}>
            Active Emergency Alerts
          </h3>

          {emergencies.length === 0 ? (
            <div className="empty-state-box">
              <ShieldCheck size={28} color="#10b981" />
              <div style={{ fontWeight: 600, color: "var(--text-primary)" }}>
                No Active Emergency Alerts
              </div>
              <div style={{ fontSize: "0.8rem", maxWidth: "340px" }}>
                All corridors are operating normally. When an ambulance, fire truck, or
                police unit is dispatched, its priority status and route will appear here.
              </div>
            </div>
          ) : (
            <div style={{ display: "flex", flexDirection: "column", gap: "0.85rem" }}>
              {emergencies.map((alert) => {
                const route = routes[alert.vehicle_id];
                const locationLabel =
                  alert.current_edge_id ??
                  `(${Math.round(alert.position.x)}m, ${Math.round(alert.position.y)}m)`;

                return (
                  <div key={alert.alert_id} className="emergency-card">
                    <div
                      style={{
                        display: "flex",
                        justifyContent: "space-between",
                        alignItems: "center",
                        gap: "0.5rem",
                      }}
                    >
                      <div>
                        <span className="mono" style={{ fontWeight: 700, color: "#fecaca" }}>
                          {alert.vehicle_id}
                        </span>
                        <span
                          style={{
                            marginLeft: "0.5rem",
                            fontSize: "0.8rem",
                            textTransform: "capitalize",
                            color: "var(--text-secondary)",
                          }}
                        >
                          {alert.vehicle_type.replace("_", " ")}
                        </span>
                      </div>
                      <span
                        className="badge"
                        style={{
                          backgroundColor: "rgba(239, 68, 68, 0.25)",
                          color: "#fecaca",
                          border: "1px solid rgba(239, 68, 68, 0.5)",
                        }}
                      >
                        P{alert.priority_level} · {alert.status.replace("_", " ")}
                      </span>
                    </div>

                    <div
                      style={{
                        display: "grid",
                        gridTemplateColumns: "repeat(2, minmax(0, 1fr))",
                        gap: "0.5rem",
                        fontSize: "0.8rem",
                      }}
                    >
                      <div>
                        <span style={{ color: "var(--text-muted)" }}>Current Location: </span>
                        <span className="mono">{locationLabel}</span>
                      </div>
                      <div>
                        <span style={{ color: "var(--text-muted)" }}>Destination: </span>
                        <span className="mono">{alert.destination_node}</span>
                      </div>
                      <div>
                        <span style={{ color: "var(--text-muted)" }}>Origin: </span>
                        <span className="mono">{alert.origin_node}</span>
                      </div>
                      <div>
                        <span style={{ color: "var(--text-muted)" }}>Speed: </span>
                        <span className="mono">{alert.speed_mps.toFixed(1)} m/s</span>
                      </div>
                    </div>

                    {route ? (
                      <div
                        style={{
                          borderTop: "1px solid rgba(239, 68, 68, 0.25)",
                          paddingTop: "0.65rem",
                          display: "flex",
                          flexDirection: "column",
                          gap: "0.45rem",
                        }}
                      >
                        <div
                          style={{
                            display: "flex",
                            alignItems: "center",
                            justifyContent: "space-between",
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
                            <Navigation size={13} /> Suggested Route ({route.route_id})
                          </span>
                          <span style={{ color: "#6ee7b7", fontSize: "0.75rem" }}>
                            ETA {Math.round(route.estimated_travel_time_sec)}s · Saved{" "}
                            {Math.round(route.time_saved_sec)}s
                          </span>
                        </div>
                        <div className="route-chips">
                          {route.node_sequence.map((node, idx) => (
                            <span key={`${node}-${idx}`} className="route-chip">
                              {node}
                              {idx < route.node_sequence.length - 1 ? " →" : ""}
                            </span>
                          ))}
                        </div>
                      </div>
                    ) : (
                      <div className="empty-note">
                        Suggested route pending from emergency routing module
                      </div>
                    )}
                  </div>
                );
              })}
            </div>
          )}
        </div>

        {/* V2V Cooperative Alerts */}
        <div className="panel-card">
          <div
            style={{
              display: "flex",
              alignItems: "center",
              justifyContent: "space-between",
              marginBottom: "0.8rem",
            }}
          >
            <h3
              style={{
                fontSize: "0.9rem",
                fontWeight: 600,
                display: "flex",
                alignItems: "center",
                gap: "0.4rem",
              }}
            >
              <Radio size={15} color="#38bdf8" />
              V2V Corridor Broadcasts
            </h3>
            <span style={{ fontSize: "0.75rem", color: "var(--text-muted)" }}>
              Latest {v2vMessages.length} message(s)
            </span>
          </div>

          {v2vMessages.length === 0 ? (
            <div className="empty-state-box">
              <div style={{ fontWeight: 600, color: "var(--text-primary)" }}>
                No Recent V2V Broadcasts
              </div>
              <div style={{ fontSize: "0.8rem" }}>
                Vehicle-to-vehicle yield notifications will appear here during active
                emergency corridor clearing.
              </div>
            </div>
          ) : (
            <div className="event-log">
              {v2vMessages.slice(0, 12).map((msg) => (
                <div key={msg.message_id} className="event-row">
                  <div style={{ display: "flex", flexDirection: "column", gap: "0.2rem" }}>
                    <div>
                      <strong className="mono" style={{ color: "#93c5fd" }}>
                        {msg.sender_vehicle_id}
                      </strong>
                      <span style={{ marginLeft: "0.45rem", color: "var(--text-primary)" }}>
                        {msg.message}
                      </span>
                    </div>
                    <div style={{ fontSize: "0.72rem", color: "var(--text-muted)" }}>
                      Action: {msg.action.replace(/_/g, " ")} · Edges:{" "}
                      {msg.target_edge_ids.join(", ") || "N/A"}
                    </div>
                  </div>
                  <span className="mono" style={{ fontSize: "0.72rem", color: "var(--text-muted)" }}>
                    {formatTime(msg.timestamp)}
                  </span>
                </div>
              ))}
            </div>
          )}
        </div>
      </div>
    </section>
  );
}
