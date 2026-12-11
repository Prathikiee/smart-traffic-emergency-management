import { useCallback, useEffect, useMemo, useRef, useState } from "react";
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
  fetchEmergencyHistory,
  fetchEmergencyRoute,
  fetchHealth,
  fetchNetworkWeights,
  fetchStateSnapshot,
  fetchTopology,
  fetchV2VStatus,
} from "./services/api";
import {
  connectDashboardSocket,
  type WsConnectionStatus,
} from "./services/wsClient";
import type {
  CityTopology,
  EmergencyRouteStatusResponse,
  HealthStatus,
  WsMessage,
} from "./types/contracts";
import {
  applyWsMessageToDashboard,
  buildRouteStatusFromRoute,
  mergeV2VMessages,
  updateEmergencyTimelines,
  type DashboardLiveState,
} from "./utils/emergencyHelpers";

const MAX_EVENT_LOG = 30;

const INITIAL_LIVE_STATE: DashboardLiveState = {
  snapshot: null,
  topology: null,
  edgeWeights: {},
  resolvedEmergencies: [],
  routeStatusByVehicle: {},
  v2vStatus: null,
  timelines: {},
};

export function App() {
  const [activeSection, setActiveSection] = useState<NavSection>("all");
  const [health, setHealth] = useState<HealthStatus | null>(null);
  const [liveState, setLiveState] = useState<DashboardLiveState>(INITIAL_LIVE_STATE);
  const [backendConnected, setBackendConnected] = useState<boolean>(false);
  const [wsStatus, setWsStatus] = useState<WsConnectionStatus>("connecting");
  const [loading, setLoading] = useState<boolean>(true);
  const [isRefreshing, setIsRefreshing] = useState<boolean>(false);
  const [error, setError] = useState<string | null>(null);
  const [lastUpdated, setLastUpdated] = useState<Date | null>(null);
  const [events, setEvents] = useState<SystemEventLogItem[]>([]);

  const seenWsSeqRef = useRef<Set<string>>(new Set());
  const prevWsStatusRef = useRef<WsConnectionStatus>("connecting");
  const isMountedRef = useRef<boolean>(true);
  useEffect(() => {
    isMountedRef.current = true;
    return () => {
      isMountedRef.current = false;
    };
  }, []);

  const pushEvent = useCallback((type: string, summary: string, timestamp?: string) => {
    const item: SystemEventLogItem = {
      id: `${Date.now()}-${Math.random().toString(36).slice(2, 7)}`,
      timestamp: timestamp ?? new Date().toISOString(),
      type,
      summary,
    };
    setEvents((prev) => [item, ...prev].slice(0, MAX_EVENT_LOG));
  }, []);

  const syncRoutesForEmergencies = useCallback(async (vehicleIds: string[]) => {
    if (vehicleIds.length === 0) return;
    const results = await Promise.allSettled(
      vehicleIds.map((id) => fetchEmergencyRoute(id))
    );
    const nextEntries: Record<string, EmergencyRouteStatusResponse> = {};
    results.forEach((res) => {
      if (res.status === "fulfilled" && res.value) {
        nextEntries[res.value.vehicle_id] = res.value;
      }
    });
    if (Object.keys(nextEntries).length === 0) return;

    setLiveState((prev) => {
      const nextRouteStatus = { ...prev.routeStatusByVehicle, ...nextEntries };
      if (!prev.snapshot) {
        return { ...prev, routeStatusByVehicle: nextRouteStatus };
      }
      const nextRoutes = { ...prev.snapshot.active_routes };
      Object.entries(nextEntries).forEach(([vid, info]) => {
        if (info.route) {
          nextRoutes[vid] = info.route;
        } else {
          delete nextRoutes[vid];
        }
      });
      return {
        ...prev,
        routeStatusByVehicle: nextRouteStatus,
        snapshot: {
          ...prev.snapshot,
          active_routes: nextRoutes,
        },
      };
    });
  }, []);

  const loadDashboardData = useCallback(
    async (isManual = false) => {
      if (isManual) setIsRefreshing(true);
      try {
        const [
          healthRes,
          topoRes,
          stateRes,
          weightsRes,
          historyRes,
          v2vStatusRes,
        ] = await Promise.allSettled([
          fetchHealth(),
          fetchTopology(),
          fetchStateSnapshot(),
          fetchNetworkWeights(),
          fetchEmergencyHistory(20),
          fetchV2VStatus(50),
        ]);

        let anySuccess = false;
        let nextHealth: HealthStatus | null = null;
        if (healthRes.status === "fulfilled") {
          nextHealth = healthRes.value;
          setHealth(nextHealth);
          anySuccess = true;
        }

        const fetchedTopo = topoRes.status === "fulfilled" ? topoRes.value : null;
        const fetchedSnap = stateRes.status === "fulfilled" ? stateRes.value : null;
        const fetchedWeights = weightsRes.status === "fulfilled" ? weightsRes.value : null;
        const fetchedHistory = historyRes.status === "fulfilled" ? historyRes.value : null;
        const fetchedV2V = v2vStatusRes.status === "fulfilled" ? v2vStatusRes.value : null;

        if (fetchedTopo || fetchedSnap || fetchedWeights || fetchedHistory || fetchedV2V) {
          anySuccess = true;
        }

        const activeVehicleIdsToSync: string[] = [];
        setLiveState((prev) => {
          const nextSnap = fetchedSnap
            ? {
                ...fetchedSnap,
                recent_v2v_messages: mergeV2VMessages(
                  [],
                  fetchedV2V?.recent_messages ?? fetchedSnap.recent_v2v_messages ?? [],
                  50
                ),
              }
            : prev.snapshot
              ? {
                  ...prev.snapshot,
                  recent_v2v_messages: fetchedV2V
                    ? mergeV2VMessages([], fetchedV2V.recent_messages, 50)
                    : prev.snapshot.recent_v2v_messages,
                }
              : null;

          const nextTopology: CityTopology | null =
            fetchedTopo ?? nextSnap?.topology ?? prev.topology;
          const nextWeights = fetchedWeights ?? nextSnap?.edge_weights ?? prev.edgeWeights;
          const nextResolved = fetchedHistory ?? prev.resolvedEmergencies;

          const routeMap: Record<string, EmergencyRouteStatusResponse> = {
            ...prev.routeStatusByVehicle,
          };
          if (nextSnap) {
            Object.entries(nextSnap.active_routes).forEach(([vid, r]) => {
              routeMap[vid] = buildRouteStatusFromRoute(r);
            });
            nextSnap.active_emergencies.forEach((emg) => {
              if (emg.destination_node && emg.destination_node !== "PENDING") {
                activeVehicleIdsToSync.push(emg.vehicle_id);
              }
            });
          }

          let nextTimelines = updateEmergencyTimelines(
            prev.timelines,
            nextSnap?.active_emergencies ?? []
          );
          if (fetchedHistory) {
            nextTimelines = updateEmergencyTimelines(nextTimelines, fetchedHistory);
          }

          return {
            ...prev,
            snapshot: nextSnap,
            topology: nextTopology,
            edgeWeights: nextWeights,
            resolvedEmergencies: nextResolved,
            routeStatusByVehicle: routeMap,
            v2vStatus: fetchedV2V ?? prev.v2vStatus,
            timelines: nextTimelines,
          };
        });

        if (activeVehicleIdsToSync.length > 0) {
          void syncRoutesForEmergencies(activeVehicleIdsToSync);
        }

        if (anySuccess) {
          setBackendConnected(true);
          setError(null);
          setLastUpdated(new Date());
          if (isManual) {
            pushEvent(
              "API_SYNC",
              "Refreshed health, topology, state, routes, V2V status, and edge weights"
            );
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
    [pushEvent, syncRoutesForEmergencies]
  );

  // Initial load + periodic health & V2V status sync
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
      fetchV2VStatus(50)
        .then((v2v) => {
          setLiveState((prev) => ({
            ...prev,
            v2vStatus: v2v,
            snapshot: prev.snapshot
              ? {
                  ...prev.snapshot,
                  recent_v2v_messages: mergeV2VMessages(
                    prev.snapshot.recent_v2v_messages,
                    v2v.recent_messages,
                    50
                  ),
                }
              : prev.snapshot,
          }));
        })
        .catch(() => {});
    }, 10000);
    return () => window.clearInterval(interval);
  }, [loadDashboardData]);

  // WebSocket live event stream with StrictMode-safe duplicate suppression and reconnect resync
  useEffect(() => {
    const handleWsMessage = (msg: WsMessage) => {
      if (typeof msg.seq === "number" && msg.seq > 0) {
        const dedupKey = `${msg.event}:${msg.seq}`;
        if (seenWsSeqRef.current.has(dedupKey)) {
          return;
        }
        seenWsSeqRef.current.add(dedupKey);
        if (seenWsSeqRef.current.size > 400) {
          const oldest = seenWsSeqRef.current.values().next().value;
          if (oldest) seenWsSeqRef.current.delete(oldest);
        }
      }

      setLastUpdated(new Date());
      setLiveState((prev) => applyWsMessageToDashboard(prev, msg).nextState);

      switch (msg.event) {
        case "STATE_SNAPSHOT":
          pushEvent("STATE_SNAPSHOT", "Received full dashboard state snapshot", msg.timestamp);
          break;
        case "DENSITY_UPDATE": {
          const p = msg.payload as {
            intersection_id?: string;
            telemetry_source?: string;
            avg_density?: number;
            congestion_level?: string;
            edge_weights?: Record<string, unknown>;
          };
          pushEvent(
            "DENSITY_UPDATE",
            `${p.intersection_id ?? "INT"} (${p.telemetry_source ?? "telemetry"}) density ${Math.round((p.avg_density ?? 0) * 100)}% (${p.congestion_level ?? "unknown"})`,
            msg.timestamp
          );
          if (!p.edge_weights) {
            void fetchNetworkWeights()
              .then((weights) => {
                if (!isMountedRef.current) return;
                setLiveState((sPrev) => ({
                  ...sPrev,
                  edgeWeights: weights,
                  snapshot: sPrev.snapshot
                    ? { ...sPrev.snapshot, edge_weights: weights }
                    : sPrev.snapshot,
                }));
              })
              .catch(() => {});
          }
          break;
        }
        case "SIGNAL_UPDATE": {
          const p = msg.payload as {
            signal?: { intersection_id?: string; current_phase_id?: string; preemption_stage?: string; control_mode?: string };
          };
          if (p?.signal) {
            pushEvent(
              "SIGNAL_UPDATE",
              `${p.signal.intersection_id ?? "INT"} ${p.signal.preemption_stage ?? p.signal.control_mode ?? "signal"} (${p.signal.current_phase_id ?? "—"})`,
              msg.timestamp
            );
          }
          break;
        }
        case "EMERGENCY_ALERT": {
          const a = msg.payload as {
            vehicle_id?: string;
            vehicle_type?: string;
            status?: string;
            lifecycle_state?: string;
            destination_node?: string;
          };
          if (a?.vehicle_id) {
            pushEvent(
              "EMERGENCY_ALERT",
              `${a.vehicle_id} (${a.vehicle_type ?? "unit"}) ${a.status ?? "updated"}`,
              msg.timestamp
            );
            const resolved =
              a.status === "cleared" ||
              a.status === "arrived" ||
              a.lifecycle_state === "resolved";
            if (resolved) {
              void fetchEmergencyHistory(20)
                .then((hist) => {
                  if (!isMountedRef.current) return;
                  setLiveState((sPrev) => ({ ...sPrev, resolvedEmergencies: hist }));
                })
                .catch(() => {});
            } else if (a.destination_node && a.destination_node !== "PENDING") {
              void syncRoutesForEmergencies([a.vehicle_id]);
            }
          }
          break;
        }
        case "ROUTE_UPDATE": {
          const r = msg.payload as {
            vehicle_id?: string;
            route_id?: string;
            node_sequence?: string[];
          };
          if (r?.vehicle_id) {
            pushEvent(
              "ROUTE_UPDATE",
              `Route ${r.route_id ?? ""} for ${r.vehicle_id}: ${(r.node_sequence ?? []).join(" -> ")}`,
              msg.timestamp
            );
          }
          void fetchV2VStatus(50)
            .then((v2v) => {
              if (!isMountedRef.current) return;
              setLiveState((sPrev) => ({ ...sPrev, v2vStatus: v2v }));
            })
            .catch(() => {});
          break;
        }
        case "V2V_NOTIFICATION": {
          const p = msg.payload as { alerts?: unknown[] };
          const count = p?.alerts?.length ?? 0;
          if (count > 0) {
            pushEvent("V2V_NOTIFICATION", `${count} simulated V2V corridor alert(s)`, msg.timestamp);
            void fetchV2VStatus(50)
              .then((v2v) => {
                if (!isMountedRef.current) return;
                setLiveState((sPrev) => ({ ...sPrev, v2vStatus: v2v }));
              })
              .catch(() => {});
          }
          break;
        }
        case "SYSTEM_STATUS": {
          const p = msg.payload as { component?: string; status?: string; detail?: string };
          const detail = p?.detail ?? "";
          const modeMatch = detail.match(/mode=(mock|cv_live|sumo|hybrid)/);
          if (modeMatch) {
            const nextMode = modeMatch[1] as NonNullable<DashboardLiveState["modeOverride"]>;
            setHealth((hPrev) => (hPrev ? { ...hPrev, mode: nextMode } : hPrev));
          }
          pushEvent(
            "SYSTEM_STATUS",
            `${p?.component ?? "system"}: ${p?.status ?? "update"}${detail ? ` (${detail})` : ""}`,
            msg.timestamp
          );
          break;
        }
        default:
          pushEvent(msg.event, JSON.stringify(msg.payload).slice(0, 90), msg.timestamp);
          break;
      }
    };

    const disconnect = connectDashboardSocket({
      onMessage: handleWsMessage,
      onStatusChange: (nextStatus) => {
        const prevStatus = prevWsStatusRef.current;
        prevWsStatusRef.current = nextStatus;
        setWsStatus(nextStatus);
        if (
          nextStatus === "connected" &&
          (prevStatus === "disconnected" || prevStatus === "error")
        ) {
          seenWsSeqRef.current.clear();
          void loadDashboardData(false);
        }
      },
    });
    return disconnect;
  }, [loadDashboardData, pushEvent, syncRoutesForEmergencies]);

  const snapshot = liveState.snapshot;
  const orderedIntersections = useMemo(() => {
    if (!snapshot) return [];
    const list = Object.values(snapshot.intersections);
    return list.sort((a, b) =>
      a.config.intersection_id.localeCompare(b.config.intersection_id)
    );
  }, [snapshot]);

  const effectiveTopology = liveState.topology ?? snapshot?.topology ?? null;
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
              edgeWeights={liveState.edgeWeights}
              activeEmergencies={snapshot?.active_emergencies ?? []}
              activeRoutes={snapshot?.active_routes ?? {}}
              loading={loading}
            />
          )}

          {(showAll || activeSection === "emergency") && (
            <EmergencyPanel
              emergencies={snapshot?.active_emergencies ?? []}
              resolvedEmergencies={liveState.resolvedEmergencies}
              routes={snapshot?.active_routes ?? {}}
              routeStatusByVehicle={liveState.routeStatusByVehicle}
              v2vMessages={snapshot?.recent_v2v_messages ?? []}
              v2vStatus={liveState.v2vStatus}
              intersections={orderedIntersections}
              edgeWeights={liveState.edgeWeights}
              timelines={liveState.timelines}
              mode={currentMode}
              loading={loading}
              backendConnected={backendConnected}
              error={error}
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
