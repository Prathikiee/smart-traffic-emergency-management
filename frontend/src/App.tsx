import { useCallback, useEffect, useMemo, useState } from "react";
import { AdaptiveSignalsPanel } from "./components/AdaptiveSignalsPanel";
import { CameraFeed } from "./components/CameraFeed";
import { EmergencyPanel } from "./components/EmergencyPanel";
import { Header } from "./components/Header";
import { IntersectionGrid } from "./components/IntersectionGrid";
import { OverviewCards } from "./components/OverviewCards";
import { type NavSection, Sidebar } from "./components/Sidebar";
import {
  SystemActivityPanel,
  type SystemEventLogItem,
} from "./components/SystemActivityPanel";
import { TrafficVisualization } from "./components/TrafficVisualization";
import {
  fetchHealth,
  fetchNetworkWeights,
  fetchStateSnapshot,
  fetchTopology,
} from "./services/api";
import {
  connectDashboardSocket,
  type WsConnectionStatus,
} from "./services/wsClient";
import type {
  AdaptiveTimingRecommendation,
  ApproachDensity,
  CityTopology,
  CongestionLevel,
  DashboardSnapshot,
  Direction,
  EdgeWeight,
  EmergencyAlert,
  EmergencyRoute,
  HealthStatus,
  SignalTiming,
  V2VMessage,
  WsMessage,
} from "./types/contracts";

const MAX_EVENT_LOG = 30;

export function App() {
  const [activeSection, setActiveSection] = useState<NavSection>("all");
  const [health, setHealth] = useState<HealthStatus | null>(null);
  const [topology, setTopology] = useState<CityTopology | null>(null);
  const [snapshot, setSnapshot] = useState<DashboardSnapshot | null>(null);
  const [edgeWeights, setEdgeWeights] = useState<Record<string, EdgeWeight>>({});
  const [backendConnected, setBackendConnected] = useState<boolean>(false);
  const [wsStatus, setWsStatus] = useState<WsConnectionStatus>("connecting");
  const [loading, setLoading] = useState<boolean>(true);
  const [isRefreshing, setIsRefreshing] = useState<boolean>(false);
  const [error, setError] = useState<string | null>(null);
  const [lastUpdated, setLastUpdated] = useState<Date | null>(null);
  const [events, setEvents] = useState<SystemEventLogItem[]>([]);

  const pushEvent = useCallback((type: string, summary: string, timestamp?: string) => {
    const item: SystemEventLogItem = {
      id: `${Date.now()}-${Math.random().toString(36).slice(2, 7)}`,
      timestamp: timestamp ?? new Date().toISOString(),
      type,
      summary,
    };
    setEvents((prev) => [item, ...prev].slice(0, MAX_EVENT_LOG));
  }, []);

  const loadDashboardData = useCallback(
    async (isManual = false) => {
      if (isManual) setIsRefreshing(true);
      try {
        const [healthRes, topoRes, stateRes, weightsRes] = await Promise.allSettled([
          fetchHealth(),
          fetchTopology(),
          fetchStateSnapshot(),
          fetchNetworkWeights(),
        ]);

        let anySuccess = false;
        if (healthRes.status === "fulfilled") {
          setHealth(healthRes.value);
          anySuccess = true;
        }
        if (topoRes.status === "fulfilled") {
          setTopology(topoRes.value);
          anySuccess = true;
        }
        if (stateRes.status === "fulfilled") {
          setSnapshot(stateRes.value);
          setEdgeWeights(stateRes.value.edge_weights);
          anySuccess = true;
        }
        if (weightsRes.status === "fulfilled") {
          setEdgeWeights(weightsRes.value);
          anySuccess = true;
        }

        if (anySuccess) {
          setBackendConnected(true);
          setError(null);
          setLastUpdated(new Date());
          if (isManual) {
            pushEvent("API_SYNC", "Refreshed health, topology, state, and edge weights");
          }
        } else {
          const reason =
            healthRes.status === "rejected"
              ? String(healthRes.reason)
              : "Backend endpoints unreachable";
          setBackendConnected(false);
          setError(reason);
        }
      } catch (err) {
        setBackendConnected(false);
        setError(err instanceof Error ? err.message : "Failed to connect to backend");
      } finally {
        setLoading(false);
        setIsRefreshing(false);
      }
    },
    [pushEvent]
  );

  // Initial load + periodic health sync
  useEffect(() => {
    void loadDashboardData(false);
    const interval = window.setInterval(() => {
      fetchHealth()
        .then((h) => {
          setHealth(h);
          setBackendConnected(true);
          setError(null);
        })
        .catch(() => {
          setBackendConnected(false);
        });
    }, 10000);
    return () => window.clearInterval(interval);
  }, [loadDashboardData]);

  // WebSocket live updates
  useEffect(() => {
    const handleWsMessage = (msg: WsMessage) => {
      setLastUpdated(new Date());

      switch (msg.event) {
        case "STATE_SNAPSHOT": {
          const snap = msg.payload as unknown as DashboardSnapshot;
          if (snap && snap.intersections) {
            setSnapshot(snap);
            setTopology(snap.topology);
            setEdgeWeights(snap.edge_weights ?? {});
            setBackendConnected(true);
            pushEvent("STATE_SNAPSHOT", "Received full dashboard state snapshot", msg.timestamp);
          }
          break;
        }
        case "DENSITY_UPDATE": {
          const payload = msg.payload as {
            intersection_id: string;
            approaches: Partial<Record<Direction, ApproachDensity>>;
            avg_density: number;
            congestion_level: CongestionLevel;
            total_detected_vehicles?: number;
            telemetry_source?: string;
            last_source_id?: string | null;
            last_frame_id?: number | null;
          };
          setSnapshot((prev) => {
            if (!prev || !prev.intersections[payload.intersection_id]) return prev;
            const current = prev.intersections[payload.intersection_id];
            const updatedIntersections = {
              ...prev.intersections,
              [payload.intersection_id]: {
                ...current,
                approaches: payload.approaches,
                avg_density: payload.avg_density,
                congestion_level: payload.congestion_level,
                total_detected_vehicles:
                  payload.total_detected_vehicles ?? current.total_detected_vehicles,
                telemetry_source:
                  payload.telemetry_source ?? current.telemetry_source,
                last_source_id: payload.last_source_id ?? current.last_source_id,
                last_frame_id: payload.last_frame_id ?? current.last_frame_id,
                last_telemetry_at: msg.timestamp,
              },
            };
            const vals = Object.values(updatedIntersections);
            const avgNetDensity = vals.length
              ? Number(
                  (
                    vals.reduce((sum, s) => sum + s.avg_density, 0) / vals.length
                  ).toFixed(3)
                )
              : 0;
            return {
              ...prev,
              intersections: updatedIntersections,
              metrics: {
                ...prev.metrics,
                avg_network_density: avgNetDensity,
                avg_wait_time_sec: Number((12 + avgNetDensity * 35).toFixed(1)),
              },
            };
          });
          // Keep network edge weights in sync with incoming density updates
          void fetchNetworkWeights()
            .then(setEdgeWeights)
            .catch(() => {});
          pushEvent(
            "DENSITY_UPDATE",
            `${payload.intersection_id} (${payload.telemetry_source ?? "telemetry"}) density ${Math.round(payload.avg_density * 100)}% (${payload.congestion_level})`,
            msg.timestamp
          );
          break;
        }
        case "SIGNAL_UPDATE": {
          const payload = msg.payload as {
            signal: SignalTiming;
            recommendation?: AdaptiveTimingRecommendation | null;
          };
          if (!payload?.signal) break;
          setSnapshot((prev) => {
            if (!prev || !prev.intersections[payload.signal.intersection_id]) return prev;
            const current = prev.intersections[payload.signal.intersection_id];
            const updatedIntersections = {
              ...prev.intersections,
              [payload.signal.intersection_id]: {
                ...current,
                signal: payload.signal,
                latest_recommendation:
                  payload.recommendation ?? current.latest_recommendation,
              },
            };
            const preemptedCount = Object.values(updatedIntersections).filter(
              (s) => s.signal.control_mode === "preempted"
            ).length;
            return {
              ...prev,
              intersections: updatedIntersections,
              metrics: {
                ...prev.metrics,
                preempted_intersections: preemptedCount,
              },
            };
          });
          pushEvent(
            "SIGNAL_UPDATE",
            `${payload.signal.intersection_id} phase ${payload.signal.current_phase_id} (${payload.signal.control_mode})`,
            msg.timestamp
          );
          break;
        }
        case "SYSTEM_STATUS": {
          const payload = msg.payload as {
            component?: string;
            status?: string;
            detail?: string;
          };
          const detail = payload?.detail ?? "";
          const modeMatch = detail.match(/mode=(mock|cv_live|sumo|hybrid)/);
          if (modeMatch) {
            const nextMode = modeMatch[1] as DashboardSnapshot["mode"];
            setSnapshot((prev) => (prev ? { ...prev, mode: nextMode } : prev));
            setHealth((prev) => (prev ? { ...prev, mode: nextMode } : prev));
          }
          pushEvent(
            "SYSTEM_STATUS",
            `${payload?.component ?? "system"}: ${payload?.status ?? "update"}${detail ? ` (${detail})` : ""}`,
            msg.timestamp
          );
          break;
        }
        case "EMERGENCY_ALERT": {
          const alert = msg.payload as unknown as EmergencyAlert;
          if (!alert?.vehicle_id) break;
          setSnapshot((prev) => {
            if (!prev) return prev;
            const filtered = prev.active_emergencies.filter(
              (e) => e.vehicle_id !== alert.vehicle_id
            );
            const updated =
              alert.status === "arrived" || alert.status === "cleared"
                ? filtered
                : [alert, ...filtered];
            return {
              ...prev,
              active_emergencies: updated,
              metrics: {
                ...prev.metrics,
                active_emergency_count: updated.length,
              },
            };
          });
          pushEvent(
            "EMERGENCY_ALERT",
            `${alert.vehicle_id} (${alert.vehicle_type}) ${alert.status}`,
            msg.timestamp
          );
          break;
        }
        case "ROUTE_UPDATE": {
          const route = msg.payload as unknown as EmergencyRoute;
          if (!route?.vehicle_id) break;
          setSnapshot((prev) => {
            if (!prev) return prev;
            return {
              ...prev,
              active_routes: {
                ...prev.active_routes,
                [route.vehicle_id]: route,
              },
            };
          });
          pushEvent(
            "ROUTE_UPDATE",
            `Corridor route ${route.route_id} for ${route.vehicle_id}`,
            msg.timestamp
          );
          break;
        }
        case "V2V_NOTIFICATION": {
          const payload = msg.payload as { alerts?: V2VMessage[] };
          const incoming = payload?.alerts ?? [];
          if (incoming.length > 0) {
            setSnapshot((prev) => {
              if (!prev) return prev;
              return {
                ...prev,
                recent_v2v_messages: [...incoming, ...prev.recent_v2v_messages].slice(
                  0,
                  50
                ),
              };
            });
            pushEvent(
              "V2V_NOTIFICATION",
              `${incoming.length} V2V corridor alert(s) broadcast`,
              msg.timestamp
            );
          }
          break;
        }
        default: {
          pushEvent(msg.event, JSON.stringify(msg.payload).slice(0, 90), msg.timestamp);
          break;
        }
      }
    };

    const disconnect = connectDashboardSocket({
      onMessage: handleWsMessage,
      onStatusChange: setWsStatus,
    });
    return disconnect;
  }, [pushEvent]);

  const orderedIntersections = useMemo(() => {
    if (!snapshot) return [];
    const list = Object.values(snapshot.intersections);
    return list.sort((a, b) =>
      a.config.intersection_id.localeCompare(b.config.intersection_id)
    );
  }, [snapshot]);

  const effectiveTopology = topology ?? snapshot?.topology ?? null;
  const cityName = effectiveTopology?.city_name ?? "MetroGrid-6";
  const currentMode = snapshot?.mode ?? health?.mode ?? "mock";
  const showAll = activeSection === "all";

  return (
    <div className="app-shell">
      <Sidebar
        activeSection={activeSection}
        onSelectSection={setActiveSection}
        activeEmergencyCount={snapshot?.active_emergencies.length ?? 0}
        cityName={cityName}
      />

      <div className="main-container">
        <Header
          cityName={cityName}
          health={health}
          mode={currentMode}
          backendConnected={backendConnected}
          wsStatus={wsStatus}
          lastUpdated={lastUpdated}
          isRefreshing={isRefreshing}
          onRefresh={() => void loadDashboardData(true)}
        />

        <main className="dashboard-content">
          {error && !backendConnected && (
            <div className="banner error" role="alert">
              <span>
                <strong>Backend Unavailable:</strong> {error}. Displaying fallback
                waiting state until the API server responds.
              </span>
              <button
                type="button"
                className="btn-refresh"
                onClick={() => void loadDashboardData(true)}
              >
                Retry
              </button>
            </div>
          )}

          {backendConnected && currentMode === "mock" && (
            <div className="banner demo">
              <span>
                <strong>MOCK / SIMULATION Mode:</strong> Baseline signal timings and
                simulated/initial telemetry are displayed. No live CV camera feeds have
                reported yet.
              </span>
            </div>
          )}

          {backendConnected && currentMode === "hybrid" && (
            <div className="banner demo">
              <span>
                <strong>HYBRID Mode:</strong> Live CV telemetry is active on one or more
                intersections while remaining intersections await live feeds.
              </span>
            </div>
          )}

          {(showAll || activeSection === "overview") && (
            <OverviewCards
              snapshot={snapshot}
              health={health}
              topologyCount={effectiveTopology?.intersections.length ?? 0}
            />
          )}

          {(showAll || activeSection === "cameras") && (
            <CameraFeed
              topology={effectiveTopology}
              intersections={orderedIntersections}
              backendConnected={backendConnected}
            />
          )}

          {(showAll || activeSection === "intersections") && (
            <IntersectionGrid
              intersections={orderedIntersections}
              loading={loading}
            />
          )}

          {(showAll || activeSection === "visualization") && (
            <TrafficVisualization
              topology={effectiveTopology}
              intersections={orderedIntersections}
              edgeWeights={edgeWeights}
              activeEmergencies={snapshot?.active_emergencies ?? []}
              activeRoutes={snapshot?.active_routes ?? {}}
            />
          )}

          {(showAll || activeSection === "emergency") && (
            <EmergencyPanel
              emergencies={snapshot?.active_emergencies ?? []}
              routes={snapshot?.active_routes ?? {}}
              v2vMessages={snapshot?.recent_v2v_messages ?? []}
            />
          )}

          {(showAll || activeSection === "signals") && (
            <AdaptiveSignalsPanel intersections={orderedIntersections} />
          )}

          {(showAll || activeSection === "activity") && (
            <SystemActivityPanel
              health={health}
              snapshot={snapshot}
              backendConnected={backendConnected}
              wsStatus={wsStatus}
              events={events}
            />
          )}
        </main>
      </div>
    </div>
  );
}

export default App;
