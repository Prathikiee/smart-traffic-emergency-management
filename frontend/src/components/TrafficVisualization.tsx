import { BarChart3, Map as MapIcon } from "lucide-react";
import type {
  CityTopology,
  EdgeWeight,
  EmergencyAlert,
  EmergencyRoute,
  IntersectionLiveState,
} from "../types/contracts";
import {
  getCongestionColor,
  getCongestionLabel,
  getIntersectionVehicleCount,
  getSignalDotColor,
} from "../utils/trafficHelpers";

interface TrafficVisualizationProps {
  topology: CityTopology | null;
  intersections: IntersectionLiveState[];
  edgeWeights: Record<string, EdgeWeight>;
  activeEmergencies: EmergencyAlert[];
  activeRoutes: Record<string, EmergencyRoute>;
  loading?: boolean;
}

export function TrafficVisualization({
  topology,
  intersections,
  edgeWeights,
  activeEmergencies,
  activeRoutes,
  loading = false,
}: TrafficVisualizationProps) {
  const maxVehicles = Math.max(
    1,
    ...intersections.map((i) => getIntersectionVehicleCount(i))
  );

  // Collect ordered active route edges & corridor junction ETAs from canonical route data
  const routesList = Object.values(activeRoutes);
  const emergencyEdgeSet = new Set<string>();
  const corridorEtaByNode = new Map<string, { etaSec: number; hopOrder: number }>();
  routesList.forEach((route) => {
    route.edge_sequence.forEach((eid) => emergencyEdgeSet.add(eid));
    route.node_sequence.forEach((nid, idx) => {
      if (!corridorEtaByNode.has(nid)) {
        const etaMatch = route.upcoming_intersections?.find(
          (u) => u.intersection_id === nid
        );
        corridorEtaByNode.set(nid, {
          etaSec: etaMatch?.eta_sec ?? 0,
          hopOrder: idx + 1,
        });
      }
    });
  });

  // Map intersection coordinates (x: 0..800, y: 0..400) to SVG viewport (760 x 320)
  const mapX = (x: number) => 90 + (x / 800) * 580;
  const mapY = (y: number) => 250 - (y / 400) * 180;

  const intersectionById = new Map(
    intersections.map((item) => [item.config.intersection_id, item])
  );

  return (
    <section className="section-block" aria-label="Traffic Visualization">
      <div className="section-header">
        <div className="section-title">
          <MapIcon size={18} color="#10b981" />
          <span>Traffic Visualization &amp; Network Map</span>
        </div>
        <div
          style={{
            display: "flex",
            gap: "0.75rem",
            fontSize: "0.75rem",
            flexWrap: "wrap",
          }}
        >
          <span style={{ display: "inline-flex", alignItems: "center", gap: "0.3rem" }}>
            <span className="dot" style={{ backgroundColor: "#10b981" }} /> Low
          </span>
          <span style={{ display: "inline-flex", alignItems: "center", gap: "0.3rem" }}>
            <span className="dot" style={{ backgroundColor: "#f59e0b" }} /> Moderate
          </span>
          <span style={{ display: "inline-flex", alignItems: "center", gap: "0.3rem" }}>
            <span className="dot" style={{ backgroundColor: "#ef4444" }} /> High / Blocked
          </span>
          <span style={{ display: "inline-flex", alignItems: "center", gap: "0.3rem", color: "#7dd3fc" }}>
            <span className="dot" style={{ backgroundColor: "#38bdf8" }} /> Active Emergency Route
          </span>
        </div>
      </div>

      <div className="two-col-grid">
        {/* City Grid Network Map */}
        <div className="panel-card">
          <div
            style={{
              display: "flex",
              justifyContent: "space-between",
              alignItems: "center",
              marginBottom: "0.75rem",
              gap: "0.5rem",
              flexWrap: "wrap",
            }}
          >
            <h3 style={{ fontSize: "0.9rem", fontWeight: 600 }}>
              {topology?.city_name ?? "MetroGrid-6"} Corridor Topology
            </h3>
            <span style={{ fontSize: "0.74rem", color: "var(--text-secondary)" }}>
              {topology?.edges.length ?? 14} directed road segments
              {routesList.length > 0
                ? ` · ${routesList.length} active corridor route(s)`
                : ""}
            </span>
          </div>

          {loading && !topology ? (
            <div className="empty-state-box">Loading city corridor topology...</div>
          ) : topology && topology.intersections.length > 0 ? (
            <svg
              viewBox="0 0 760 320"
              style={{
                width: "100%",
                height: "auto",
                background: "rgba(7, 11, 20, 0.7)",
                borderRadius: "10px",
                border: "1px solid var(--border-subtle)",
              }}
              role="img"
              aria-label="City traffic grid topology map"
            >
              <defs>
                <pattern
                  id="gridPattern"
                  width="40"
                  height="40"
                  patternUnits="userSpaceOnUse"
                >
                  <path
                    d="M 40 0 L 0 0 0 40"
                    fill="none"
                    stroke="rgba(148,163,184,0.06)"
                    strokeWidth="1"
                  />
                </pattern>
                <marker
                  id="emergencyArrow"
                  markerWidth="7"
                  markerHeight="7"
                  refX="6"
                  refY="3.5"
                  orient="auto"
                >
                  <polygon points="0 0, 7 3.5, 0 7" fill="#38bdf8" />
                </marker>
              </defs>
              <rect width="760" height="320" fill="url(#gridPattern)" />

              {/* Canonical Road Edges */}
              {topology.edges.map((edge) => {
                const fromNode = topology.intersections.find(
                  (i) => i.intersection_id === edge.from_intersection
                );
                const toNode = topology.intersections.find(
                  (i) => i.intersection_id === edge.to_intersection
                );
                if (!fromNode || !toNode) return null;

                const x1 = mapX(fromNode.position.x);
                const y1 = mapY(fromNode.position.y);
                const x2 = mapX(toNode.position.x);
                const y2 = mapY(toNode.position.y);

                // Offset parallel opposite-direction edges slightly
                const dx = x2 - x1;
                const dy = y2 - y1;
                const len = Math.hypot(dx, dy) || 1;
                const nx = (-dy / len) * 5;
                const ny = (dx / len) * 5;

                // Shorten line end slightly so arrow stays clear of destination node circle
                const trim = 22 / len;
                const ex2 = x2 - dx * trim;
                const ey2 = y2 - dy * trim;

                const weight = edgeWeights[edge.edge_id];
                const isBlocked = Boolean(weight?.blocked);
                const isEmergencyRoute = !isBlocked && emergencyEdgeSet.has(edge.edge_id);
                const strokeColor = isBlocked
                  ? "#f87171"
                  : isEmergencyRoute
                    ? "#38bdf8"
                    : weight
                      ? getCongestionColor(weight.congestion_level)
                      : "#475569";

                const midX = (x1 + x2) / 2 + nx;
                const midY = (y1 + y2) / 2 + ny;

                return (
                  <g key={edge.edge_id} data-edge-id={edge.edge_id}>
                    <line
                      x1={x1 + nx}
                      y1={y1 + ny}
                      x2={(isEmergencyRoute ? ex2 : x2) + nx}
                      y2={(isEmergencyRoute ? ey2 : y2) + ny}
                      stroke={strokeColor}
                      strokeWidth={isEmergencyRoute ? 4.5 : isBlocked ? 2.5 : 3}
                      strokeOpacity={isBlocked ? 0.55 : isEmergencyRoute ? 0.96 : 0.72}
                      strokeDasharray={
                        isBlocked ? "4 4" : isEmergencyRoute ? "8 4" : undefined
                      }
                      markerEnd={isEmergencyRoute ? "url(#emergencyArrow)" : undefined}
                    />
                    {isBlocked && (
                      <text
                        x={midX}
                        y={midY - 4}
                        textAnchor="middle"
                        fill="#fca5a5"
                        fontSize="8"
                        fontWeight="700"
                      >
                        CLOSED
                      </text>
                    )}
                    <title>
                      {`${edge.edge_id}: ${edge.from_intersection} -> ${edge.to_intersection}` +
                        (isBlocked ? " | BLOCKED" : "") +
                        (isEmergencyRoute ? " | EMERGENCY ROUTE" : "") +
                        (weight
                          ? ` | Density ${Math.round(weight.density_score * 100)}% | ${weight.travel_time_sec}s`
                          : "")}
                    </title>
                  </g>
                );
              })}

              {/* Canonical Intersection Nodes */}
              {topology.intersections.map((node) => {
                const cx = mapX(node.position.x);
                const cy = mapY(node.position.y);
                const live = intersectionById.get(node.intersection_id);
                const congColor = live
                  ? getCongestionColor(live.congestion_level)
                  : "#64748b";
                const isPreempted = live?.signal.control_mode === "preempted";
                const isPriorityGreen =
                  isPreempted && live?.signal.preemption_stage === "priority_green";
                const corridorInfo = corridorEtaByNode.get(node.intersection_id);

                return (
                  <g key={node.intersection_id}>
                    {isPreempted && (
                      <circle
                        cx={cx}
                        cy={cy}
                        r={26}
                        fill={
                          isPriorityGreen
                            ? "rgba(16, 185, 129, 0.16)"
                            : "rgba(245, 158, 11, 0.18)"
                        }
                        stroke={isPriorityGreen ? "#10b981" : "#f59e0b"}
                        strokeWidth={1.6}
                      />
                    )}
                    {corridorInfo && !isPreempted && (
                      <circle
                        cx={cx}
                        cy={cy}
                        r={24}
                        fill="rgba(56, 189, 248, 0.12)"
                        stroke="#38bdf8"
                        strokeWidth={1.4}
                        strokeDasharray="3 2"
                      />
                    )}
                    <circle
                      cx={cx}
                      cy={cy}
                      r={19}
                      fill="#0f172a"
                      stroke={corridorInfo ? "#38bdf8" : congColor}
                      strokeWidth={3}
                    />
                    {live && (
                      <circle
                        cx={cx + 13}
                        cy={cy - 13}
                        r={4.5}
                        fill={getSignalDotColor(live.signal.phase_colors.N)}
                        stroke="#070b14"
                        strokeWidth={1.2}
                      />
                    )}
                    {corridorInfo && (
                      <text
                        x={cx - 18}
                        y={cy - 17}
                        textAnchor="middle"
                        fill="#7dd3fc"
                        fontSize="9"
                        fontWeight="700"
                        fontFamily="ui-monospace, monospace"
                      >
                        #{corridorInfo.hopOrder}
                      </text>
                    )}
                    <text
                      x={cx}
                      y={cy + 3}
                      textAnchor="middle"
                      fill="#f1f5f9"
                      fontSize="10"
                      fontWeight="700"
                      fontFamily="ui-monospace, monospace"
                    >
                      {node.intersection_id}
                    </text>
                    <text
                      x={cx}
                      y={cy + 33}
                      textAnchor="middle"
                      fill="#94a3b8"
                      fontSize="10"
                    >
                      {node.name}
                    </text>
                  </g>
                );
              })}

              {/* Active Emergency Vehicles */}
              {activeEmergencies.map((emg) => {
                const ex = mapX(emg.position.x);
                const ey = mapY(emg.position.y);
                return (
                  <g key={emg.vehicle_id}>
                    <circle
                      cx={ex}
                      cy={ey}
                      r={11}
                      fill="#ef4444"
                      stroke="#ffffff"
                      strokeWidth={2}
                    />
                    <text
                      x={ex}
                      y={ey - 15}
                      textAnchor="middle"
                      fill="#fecaca"
                      fontSize="10"
                      fontWeight="700"
                    >
                      {emg.vehicle_id}
                    </text>
                  </g>
                );
              })}
            </svg>
          ) : (
            <div className="empty-state-box">
              Topology data unavailable. Waiting for backend connection.
            </div>
          )}

          {/* Active Route Corridor Strip below Map */}
          {routesList.length > 0 && (
            <div
              style={{
                marginTop: "0.75rem",
                paddingTop: "0.65rem",
                borderTop: "1px solid var(--border-subtle)",
                display: "flex",
                flexDirection: "column",
                gap: "0.4rem",
              }}
            >
              {routesList.map((route) => (
                <div
                  key={route.route_id}
                  style={{
                    display: "flex",
                    alignItems: "center",
                    justifyContent: "space-between",
                    gap: "0.5rem",
                    flexWrap: "wrap",
                    fontSize: "0.76rem",
                  }}
                >
                  <span style={{ color: "#7dd3fc" }}>
                    <strong className="mono">{route.vehicle_id}</strong> corridor:{" "}
                    <span className="mono">{route.node_sequence.join(" → ")}</span>
                  </span>
                  <span className="mono" style={{ color: "var(--text-secondary)" }}>
                    {route.edge_sequence.join(" → ")}
                    {route.avoided_blocked_edges &&
                    route.avoided_blocked_edges.length > 0
                      ? ` · Avoided: ${route.avoided_blocked_edges.join(", ")}`
                      : ""}
                  </span>
                </div>
              ))}
            </div>
          )}
        </div>

        {/* Distribution & Density Charts */}
        <div
          className="panel-card"
          style={{ display: "flex", flexDirection: "column", gap: "1.15rem" }}
        >
          <div>
            <div
              style={{
                display: "flex",
                alignItems: "center",
                gap: "0.45rem",
                marginBottom: "0.7rem",
              }}
            >
              <BarChart3 size={16} color="#60a5fa" />
              <h3 style={{ fontSize: "0.9rem", fontWeight: 600 }}>
                Traffic Density by Intersection
              </h3>
            </div>
            <div className="chart-bars">
              {intersections.map((item) => {
                const pct = Math.round(item.avg_density * 100);
                const color = getCongestionColor(item.congestion_level);
                return (
                  <div key={item.config.intersection_id} className="chart-bar-row">
                    <span className="mono" style={{ color: "#cbd5e1" }}>
                      {item.config.intersection_id}
                    </span>
                    <div className="chart-track">
                      <div
                        className="chart-fill"
                        style={{
                          width: `${Math.max(pct, 2)}%`,
                          backgroundColor: color,
                        }}
                      />
                    </div>
                    <span
                      className="mono"
                      style={{ textAlign: "right", color: "var(--text-secondary)" }}
                    >
                      {pct}% ({getCongestionLabel(item.congestion_level)})
                    </span>
                  </div>
                );
              })}
            </div>
          </div>

          <div
            style={{
              borderTop: "1px solid var(--border-subtle)",
              paddingTop: "1rem",
            }}
          >
            <div
              style={{
                display: "flex",
                alignItems: "center",
                justifyContent: "space-between",
                marginBottom: "0.7rem",
              }}
            >
              <h3 style={{ fontSize: "0.9rem", fontWeight: 600 }}>
                Vehicle Distribution
              </h3>
              <span style={{ fontSize: "0.74rem", color: "var(--text-muted)" }}>
                Detected count per node
              </span>
            </div>
            <div className="chart-bars">
              {intersections.map((item) => {
                const count = getIntersectionVehicleCount(item);
                const widthPct = Math.round((count / maxVehicles) * 100);
                return (
                  <div key={item.config.intersection_id} className="chart-bar-row">
                    <span className="mono" style={{ color: "#cbd5e1" }}>
                      {item.config.intersection_id}
                    </span>
                    <div className="chart-track">
                      <div
                        className="chart-fill"
                        style={{
                          width: `${count > 0 ? Math.max(widthPct, 4) : 0}%`,
                          backgroundColor: "#38bdf8",
                        }}
                      />
                    </div>
                    <span
                      className="mono"
                      style={{ textAlign: "right", color: "var(--text-secondary)" }}
                    >
                      {count} veh
                    </span>
                  </div>
                );
              })}
            </div>
          </div>
        </div>
      </div>
    </section>
  );
}
