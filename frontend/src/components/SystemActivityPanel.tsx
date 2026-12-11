import { Activity, Server, Wifi } from "lucide-react";
import type { WsConnectionStatus } from "../services/wsClient";
import type { DashboardSnapshot, HealthStatus } from "../types/contracts";
import { formatTime, formatUptime } from "../utils/trafficHelpers";

export interface SystemEventLogItem {
  id: string;
  timestamp: string;
  type: string;
  summary: string;
}

interface SystemActivityPanelProps {
  health: HealthStatus | null;
  snapshot: DashboardSnapshot | null;
  backendConnected: boolean;
  wsStatus: WsConnectionStatus;
  events: SystemEventLogItem[];
}

export function SystemActivityPanel({
  health,
  snapshot,
  backendConnected,
  wsStatus,
  events,
}: SystemActivityPanelProps) {
  const simRunning = snapshot?.sim_running ?? health?.sim_running ?? false;
  const simStep = snapshot?.sim_step ?? 0;

  return (
    <section className="section-block" aria-label="System Activity">
      <div className="section-header">
        <div className="section-title">
          <Activity size={18} color="#38bdf8" />
          <span>System Activity &amp; Health</span>
        </div>
        <span className="section-subtitle">
          Backend diagnostics, WebSocket feed &amp; simulation telemetry
        </span>
      </div>

      <div className="equal-two-col">
        <div
          className="panel-card"
          style={{ display: "flex", flexDirection: "column", gap: "0.85rem" }}
        >
          <h3 style={{ fontSize: "0.9rem", fontWeight: 600 }}>
            Service &amp; Simulation Status
          </h3>

          <div
            style={{
              display: "grid",
              gridTemplateColumns: "repeat(2, minmax(0, 1fr))",
              gap: "0.75rem",
              fontSize: "0.82rem",
            }}
          >
            <div className="signal-strip" style={{ flexDirection: "column", alignItems: "flex-start" }}>
              <span style={{ color: "var(--text-muted)", fontSize: "0.72rem" }}>
                <Server size={12} style={{ marginRight: "0.3rem", verticalAlign: "middle" }} />
                Backend API
              </span>
              <strong style={{ color: backendConnected ? "#6ee7b7" : "#fca5a5" }}>
                {backendConnected ? `Online (${health?.service ?? "smart-traffic-backend"})` : "Offline"}
              </strong>
            </div>

            <div className="signal-strip" style={{ flexDirection: "column", alignItems: "flex-start" }}>
              <span style={{ color: "var(--text-muted)", fontSize: "0.72rem" }}>
                <Wifi size={12} style={{ marginRight: "0.3rem", verticalAlign: "middle" }} />
                WebSocket Stream
              </span>
              <strong
                style={{
                  color: wsStatus === "connected" ? "#6ee7b7" : "#fcd34d",
                  textTransform: "capitalize",
                }}
              >
                {wsStatus} ({health?.ws_clients ?? 0} clients)
              </strong>
            </div>

            <div className="signal-strip" style={{ flexDirection: "column", alignItems: "flex-start" }}>
              <span style={{ color: "var(--text-muted)", fontSize: "0.72rem" }}>
                Simulation Loop
              </span>
              <strong>
                {simRunning ? "Running" : "Paused / Idle"} (Step {simStep})
              </strong>
            </div>

            <div className="signal-strip" style={{ flexDirection: "column", alignItems: "flex-start" }}>
              <span style={{ color: "var(--text-muted)", fontSize: "0.72rem" }}>
                Backend Uptime
              </span>
              <strong className="mono">
                {health ? formatUptime(health.uptime_sec) : "—"}
              </strong>
            </div>
          </div>
        </div>

        <div className="panel-card">
          <div
            style={{
              display: "flex",
              justifyContent: "space-between",
              alignItems: "center",
              marginBottom: "0.75rem",
            }}
          >
            <h3 style={{ fontSize: "0.9rem", fontWeight: 600 }}>Recent System Events</h3>
            <span style={{ fontSize: "0.74rem", color: "var(--text-muted)" }}>
              Last {events.length} event(s)
            </span>
          </div>

          {events.length === 0 ? (
            <p className="empty-note">
              No system events logged yet. Waiting for WebSocket or API updates.
            </p>
          ) : (
            <div className="event-log">
              {events.map((ev) => (
                <div key={ev.id} className="event-row">
                  <div style={{ display: "flex", alignItems: "center", gap: "0.55rem", minWidth: 0 }}>
                    <span
                      className="badge"
                      style={{
                        backgroundColor: "rgba(59, 130, 246, 0.16)",
                        color: "#93c5fd",
                        fontSize: "0.68rem",
                      }}
                    >
                      {ev.type}
                    </span>
                    <span
                      style={{
                        color: "var(--text-secondary)",
                        overflow: "hidden",
                        textOverflow: "ellipsis",
                        whiteSpace: "nowrap",
                      }}
                    >
                      {ev.summary}
                    </span>
                  </div>
                  <span className="mono" style={{ fontSize: "0.72rem", color: "var(--text-muted)", flexShrink: 0 }}>
                    {formatTime(ev.timestamp)}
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
