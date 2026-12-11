import type {
  AdaptiveTimingRecommendation,
  ApproachDensity,
  CityTopology,
  CongestionLevel,
  DashboardSnapshot,
  DataSourceMode,
  Direction,
  EdgeWeight,
  EmergencyAlert,
  EmergencyRoute,
  EmergencyRouteStatusResponse,
  SignalTiming,
  V2VAction,
  V2VMessage,
  V2VStatusResponse,
  WsMessage,
} from "../types/contracts";
import { formatControlMode } from "./trafficHelpers";

export interface EmergencyTimelineEntry {
  detectedAt?: string;
  activatedAt?: string;
  resolvedAt?: string;
}

export interface PreemptionDisplayInfo {
  badgeLabel: string;
  tone: "normal" | "transition" | "clearance" | "priority_green" | "restored";
  priorityGreenConfirmed: boolean;
  color: string;
  bgColor: string;
}

export interface DashboardLiveState {
  snapshot: DashboardSnapshot | null;
  topology: CityTopology | null;
  edgeWeights: Record<string, EdgeWeight>;
  resolvedEmergencies: EmergencyAlert[];
  routeStatusByVehicle: Record<string, EmergencyRouteStatusResponse>;
  v2vStatus: V2VStatusResponse | null;
  timelines: Record<string, EmergencyTimelineEntry>;
  modeOverride?: DataSourceMode;
}

export interface WsApplyResult {
  nextState: DashboardLiveState;
  changed: boolean;
  duplicate: boolean;
  eventSummary: string | null;
  requiresWeightSync?: boolean;
  refreshRouteIdentifier?: string | null;
}

export function isResolvedAlert(alert: EmergencyAlert): boolean {
  return (
    alert.status === "arrived" ||
    alert.status === "cleared" ||
    alert.lifecycle_state === "resolved"
  );
}

export function formatLifecycleStage(alert: EmergencyAlert): {
  label: string;
  color: string;
  bgColor: string;
  borderColor: string;
  resolved: boolean;
} {
  if (isResolvedAlert(alert)) {
    return {
      label: `Resolved (${alert.status.replace("_", " ")})`,
      color: "#6ee7b7",
      bgColor: "rgba(16, 185, 129, 0.16)",
      borderColor: "rgba(16, 185, 129, 0.45)",
      resolved: true,
    };
  }
  if (alert.status === "detected" || alert.lifecycle_state === "detected") {
    return {
      label: "Detected",
      color: "#fcd34d",
      bgColor: "rgba(245, 158, 11, 0.18)",
      borderColor: "rgba(245, 158, 11, 0.45)",
      resolved: false,
    };
  }
  const activeLabel =
    alert.status === "en_route"
      ? "Active · En Route"
      : alert.status === "dispatched"
        ? "Active · Dispatched"
        : "Active";
  return {
    label: activeLabel,
    color: "#fecaca",
    bgColor: "rgba(239, 68, 68, 0.22)",
    borderColor: "rgba(239, 68, 68, 0.55)",
    resolved: false,
  };
}

export function formatEmergencyOriginSource(
  alert: EmergencyAlert,
  mode?: DataSourceMode
): { label: string; isMockOrDemo: boolean; color: string } {
  const src = (alert.detected_by ?? "").toLowerCase();
  if (src.includes("mock") || src.includes("sumo") || src.includes("manual")) {
    return {
      label: src.includes("manual") ? "DEMO / MANUAL" : "MOCK / SIM",
      isMockOrDemo: true,
      color: "#fcd34d",
    };
  }
  if (src.startsWith("cv")) {
    return { label: "CV LIVE", isMockOrDemo: false, color: "#6ee7b7" };
  }
  if (mode === "mock" || mode === "sumo") {
    return { label: "MOCK / SIM", isMockOrDemo: true, color: "#fcd34d" };
  }
  return {
    label: (alert.detected_by || "SIMULATED").toUpperCase(),
    isMockOrDemo: mode !== "cv_live",
    color: "#93c5fd",
  };
}

export function formatPreemptionDisplay(signal: SignalTiming): PreemptionDisplayInfo {
  const stage = signal.preemption_stage ?? "normal";
  if (signal.control_mode === "preempted") {
    switch (stage) {
      case "priority_green":
        return {
          badgeLabel: "Priority Green Confirmed",
          tone: "priority_green",
          priorityGreenConfirmed: true,
          color: "#6ee7b7",
          bgColor: "rgba(16, 185, 129, 0.2)",
        };
      case "min_green_hold":
        return {
          badgeLabel: "Transition: Min Green Hold",
          tone: "transition",
          priorityGreenConfirmed: false,
          color: "#fcd34d",
          bgColor: "rgba(245, 158, 11, 0.18)",
        };
      case "pedestrian_clearance":
        return {
          badgeLabel: "Transition: Ped Clearance",
          tone: "transition",
          priorityGreenConfirmed: false,
          color: "#7dd3fc",
          bgColor: "rgba(56, 189, 248, 0.18)",
        };
      case "yellow_clearance":
        return {
          badgeLabel: "Transition: Yellow Clearance",
          tone: "transition",
          priorityGreenConfirmed: false,
          color: "#fcd34d",
          bgColor: "rgba(245, 158, 11, 0.22)",
        };
      case "all_red_clearance":
        return {
          badgeLabel: "Transition: All-Red Safety Hold",
          tone: "clearance",
          priorityGreenConfirmed: false,
          color: "#fca5a5",
          bgColor: "rgba(239, 68, 68, 0.22)",
        };
      default:
        return {
          badgeLabel: `Transition: ${stage.replace(/_/g, " ")}`,
          tone: "transition",
          priorityGreenConfirmed: false,
          color: "#fcd34d",
          bgColor: "rgba(245, 158, 11, 0.18)",
        };
    }
  }

  if (signal.control_mode === "adaptive" && signal.restored_from_preemption_at) {
    return {
      badgeLabel: "Restored Adaptive",
      tone: "restored",
      priorityGreenConfirmed: false,
      color: "#6ee7b7",
      bgColor: "rgba(16, 185, 129, 0.14)",
    };
  }

  return {
    badgeLabel: formatControlMode(signal.control_mode),
    tone: "normal",
    priorityGreenConfirmed: false,
    color: "#93c5fd",
    bgColor: "rgba(59, 130, 246, 0.16)",
  };
}

export function formatV2VActionLabel(action: V2VAction | string): string {
  return String(action).toUpperCase();
}

export function formatV2VTypeMeta(msg: V2VMessage): {
  typeLabel: string;
  color: string;
  bgColor: string;
  borderColor: string;
  isCancelled: boolean;
} {
  const mType = (msg.message_type ?? (msg.action === "corridor_cleared" ? "cancellation" : "warning")).toLowerCase();
  const isCancelled = msg.status === "cancelled" || mType === "cancellation";
  if (mType === "cancellation") {
    return {
      typeLabel: "CANCELLATION",
      color: "#6ee7b7",
      bgColor: "rgba(16, 185, 129, 0.14)",
      borderColor: "rgba(16, 185, 129, 0.4)",
      isCancelled: true,
    };
  }
  if (mType === "yield") {
    return {
      typeLabel: "YIELD",
      color: isCancelled ? "#94a3b8" : "#fecaca",
      bgColor: isCancelled ? "rgba(100, 116, 139, 0.14)" : "rgba(239, 68, 68, 0.2)",
      borderColor: isCancelled ? "rgba(100, 116, 139, 0.35)" : "rgba(239, 68, 68, 0.5)",
      isCancelled,
    };
  }
  return {
    typeLabel: "WARNING",
    color: isCancelled ? "#94a3b8" : "#fcd34d",
    bgColor: isCancelled ? "rgba(100, 116, 139, 0.14)" : "rgba(245, 158, 11, 0.18)",
    borderColor: isCancelled ? "rgba(100, 116, 139, 0.35)" : "rgba(245, 158, 11, 0.45)",
    isCancelled,
  };
}

export function updateEmergencyTimelines(
  prev: Record<string, EmergencyTimelineEntry>,
  alerts: EmergencyAlert[]
): Record<string, EmergencyTimelineEntry> {
  if (alerts.length === 0) return prev;
  const next = { ...prev };
  let modified = false;
  for (const alert of alerts) {
    const existing = next[alert.alert_id] ?? {};
    const entry: EmergencyTimelineEntry = { ...existing };
    if (alert.status === "detected" || alert.lifecycle_state === "detected") {
      if (!entry.detectedAt) entry.detectedAt = alert.timestamp;
    } else if (isResolvedAlert(alert)) {
      entry.resolvedAt = alert.timestamp;
    } else {
      if (!entry.activatedAt) entry.activatedAt = alert.timestamp;
    }
    if (
      entry.detectedAt !== existing.detectedAt ||
      entry.activatedAt !== existing.activatedAt ||
      entry.resolvedAt !== existing.resolvedAt
    ) {
      next[alert.alert_id] = entry;
      modified = true;
    }
  }
  return modified ? next : prev;
}

export function mergeV2VMessages(
  existing: V2VMessage[],
  incoming: V2VMessage[],
  maxItems = 50
): V2VMessage[] {
  if (incoming.length === 0) return existing;

  const cancelledAlerts = new Set<string>();
  const cancelledVehicles = new Set<string>();
  for (const msg of incoming) {
    if (msg.message_type === "cancellation" || msg.action === "corridor_cleared") {
      if (msg.alert_id) cancelledAlerts.add(msg.alert_id);
      if (msg.emergency_id) cancelledAlerts.add(msg.emergency_id);
      if (msg.sender_vehicle_id) cancelledVehicles.add(msg.sender_vehicle_id);
    }
  }

  const normalizedExisting = existing.map((msg) => {
    const matchesCancelled =
      msg.status !== "cancelled" &&
      msg.message_type !== "cancellation" &&
      ((msg.alert_id && cancelledAlerts.has(msg.alert_id)) ||
        (msg.emergency_id && cancelledAlerts.has(msg.emergency_id)) ||
        cancelledVehicles.has(msg.sender_vehicle_id));
    return matchesCancelled ? { ...msg, status: "cancelled" } : msg;
  });

  const mergedById = new Map<string, V2VMessage>();
  // Incoming newest first, then existing non-duplicate entries
  for (const msg of [...incoming, ...normalizedExisting]) {
    if (!msg?.message_id) continue;
    if (!mergedById.has(msg.message_id)) {
      mergedById.set(msg.message_id, msg);
    }
  }
  return Array.from(mergedById.values()).slice(0, maxItems);
}

export function buildRouteStatusFromRoute(route: EmergencyRoute): EmergencyRouteStatusResponse {
  return {
    vehicle_id: route.vehicle_id,
    alert_id: "",
    origin_node: route.origin_node ?? route.node_sequence[0] ?? "",
    destination_node:
      route.destination_node ?? route.node_sequence[route.node_sequence.length - 1] ?? "",
    has_route: true,
    reachable: true,
    reason: route.recalculation_reason ?? "route_computed",
    detail: null,
    total_cost_sec: route.total_cost_sec ?? route.estimated_travel_time_sec,
    avoided_blocked_edges: route.avoided_blocked_edges ?? [],
    route,
  };
}

export function applyWsMessageToDashboard(
  state: DashboardLiveState,
  msg: WsMessage,
  seenSeq?: Set<string>
): WsApplyResult {
  if (seenSeq && typeof msg.seq === "number" && msg.seq > 0) {
    const dedupKey = `${msg.event}:${msg.seq}`;
    if (seenSeq.has(dedupKey)) {
      return { nextState: state, changed: false, duplicate: true, eventSummary: null };
    }
    seenSeq.add(dedupKey);
    if (seenSeq.size > 400) {
      const oldest = seenSeq.values().next().value;
      if (oldest) seenSeq.delete(oldest);
    }
  }

  switch (msg.event) {
    case "STATE_SNAPSHOT": {
      const snap = msg.payload as unknown as DashboardSnapshot;
      if (!snap || !snap.intersections) {
        return { nextState: state, changed: false, duplicate: false, eventSummary: null };
      }
      const nextRouteStatus = { ...state.routeStatusByVehicle };
      for (const [vid, r] of Object.entries(snap.active_routes ?? {})) {
        nextRouteStatus[vid] = buildRouteStatusFromRoute(r);
      }
      return {
        nextState: {
          ...state,
          snapshot: {
            ...snap,
            recent_v2v_messages: mergeV2VMessages([], snap.recent_v2v_messages ?? []),
          },
          topology: snap.topology ?? state.topology,
          edgeWeights: snap.edge_weights ?? state.edgeWeights,
          routeStatusByVehicle: nextRouteStatus,
          timelines: updateEmergencyTimelines(state.timelines, snap.active_emergencies ?? []),
        },
        changed: true,
        duplicate: false,
        eventSummary: "Received full dashboard state snapshot",
      };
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
        edge_weights?: Record<string, EdgeWeight>;
      };
      const prevSnap = state.snapshot;
      if (!prevSnap || !prevSnap.intersections[payload.intersection_id]) {
        return { nextState: state, changed: false, duplicate: false, eventSummary: null };
      }
      const current = prevSnap.intersections[payload.intersection_id];
      const updatedIntersections = {
        ...prevSnap.intersections,
        [payload.intersection_id]: {
          ...current,
          approaches: payload.approaches,
          avg_density: payload.avg_density,
          congestion_level: payload.congestion_level,
          total_detected_vehicles:
            payload.total_detected_vehicles ?? current.total_detected_vehicles,
          telemetry_source: payload.telemetry_source ?? current.telemetry_source,
          last_source_id: payload.last_source_id ?? current.last_source_id,
          last_frame_id: payload.last_frame_id ?? current.last_frame_id,
          last_telemetry_at: msg.timestamp,
        },
      };
      const vals = Object.values(updatedIntersections);
      const avgNetDensity = vals.length
        ? Number((vals.reduce((sum, s) => sum + s.avg_density, 0) / vals.length).toFixed(3))
        : 0;
      const mergedWeights = payload.edge_weights
        ? { ...state.edgeWeights, ...payload.edge_weights }
        : state.edgeWeights;

      return {
        nextState: {
          ...state,
          edgeWeights: mergedWeights,
          snapshot: {
            ...prevSnap,
            edge_weights: mergedWeights,
            intersections: updatedIntersections,
            metrics: {
              ...prevSnap.metrics,
              avg_network_density: avgNetDensity,
              avg_wait_time_sec: Number((12 + avgNetDensity * 35).toFixed(1)),
            },
          },
        },
        changed: true,
        duplicate: false,
        requiresWeightSync: !payload.edge_weights,
        eventSummary: `${payload.intersection_id} (${payload.telemetry_source ?? "telemetry"}) density ${Math.round(payload.avg_density * 100)}% (${payload.congestion_level})`,
      };
    }

    case "SIGNAL_UPDATE": {
      const payload = msg.payload as {
        signal: SignalTiming;
        recommendation?: AdaptiveTimingRecommendation | null;
      };
      if (!payload?.signal || !state.snapshot?.intersections[payload.signal.intersection_id]) {
        return { nextState: state, changed: false, duplicate: false, eventSummary: null };
      }
      const current = state.snapshot.intersections[payload.signal.intersection_id];
      const updatedIntersections = {
        ...state.snapshot.intersections,
        [payload.signal.intersection_id]: {
          ...current,
          signal: payload.signal,
          latest_recommendation: payload.recommendation ?? current.latest_recommendation,
        },
      };
      const preemptedCount = Object.values(updatedIntersections).filter(
        (s) => s.signal.control_mode === "preempted"
      ).length;

      return {
        nextState: {
          ...state,
          snapshot: {
            ...state.snapshot,
            intersections: updatedIntersections,
            metrics: {
              ...state.snapshot.metrics,
              preempted_intersections: preemptedCount,
            },
          },
        },
        changed: true,
        duplicate: false,
        eventSummary: `${payload.signal.intersection_id} ${payload.signal.preemption_stage ?? payload.signal.control_mode} (${payload.signal.current_phase_id})`,
      };
    }

    case "EMERGENCY_ALERT": {
      const alert = msg.payload as unknown as EmergencyAlert;
      if (!alert?.vehicle_id) {
        return { nextState: state, changed: false, duplicate: false, eventSummary: null };
      }
      const resolved = isResolvedAlert(alert);
      const nextTimelines = updateEmergencyTimelines(state.timelines, [alert]);

      const nextResolved = resolved
        ? [
            alert,
            ...state.resolvedEmergencies.filter(
              (r) => r.alert_id !== alert.alert_id && r.vehicle_id !== alert.vehicle_id
            ),
          ].slice(0, 25)
        : state.resolvedEmergencies;

      if (!state.snapshot) {
        return {
          nextState: { ...state, timelines: nextTimelines, resolvedEmergencies: nextResolved },
          changed: true,
          duplicate: false,
          eventSummary: `${alert.vehicle_id} (${alert.vehicle_type}) ${alert.status}`,
        };
      }

      const filteredActive = state.snapshot.active_emergencies.filter(
        (e) => e.vehicle_id !== alert.vehicle_id && e.alert_id !== alert.alert_id
      );
      const nextActive = resolved ? filteredActive : [alert, ...filteredActive];

      const nextRoutes = { ...state.snapshot.active_routes };
      const nextRouteStatus = { ...state.routeStatusByVehicle };
      if (resolved) {
        delete nextRoutes[alert.vehicle_id];
        delete nextRouteStatus[alert.vehicle_id];
      }

      return {
        nextState: {
          ...state,
          timelines: nextTimelines,
          resolvedEmergencies: nextResolved,
          routeStatusByVehicle: nextRouteStatus,
          snapshot: {
            ...state.snapshot,
            active_emergencies: nextActive,
            active_routes: nextRoutes,
            metrics: {
              ...state.snapshot.metrics,
              active_emergency_count: nextActive.length,
            },
          },
        },
        changed: true,
        duplicate: false,
        refreshRouteIdentifier:
          !resolved && alert.destination_node && alert.destination_node !== "PENDING"
            ? alert.vehicle_id
            : null,
        eventSummary: `${alert.vehicle_id} (${alert.vehicle_type}) ${alert.status}`,
      };
    }

    case "ROUTE_UPDATE": {
      const route = msg.payload as unknown as EmergencyRoute;
      if (!route?.vehicle_id || !state.snapshot) {
        return { nextState: state, changed: false, duplicate: false, eventSummary: null };
      }
      const nextRoutes = {
        ...state.snapshot.active_routes,
        [route.vehicle_id]: route,
      };
      const statusEntry = buildRouteStatusFromRoute(route);
      return {
        nextState: {
          ...state,
          routeStatusByVehicle: {
            ...state.routeStatusByVehicle,
            [route.vehicle_id]: statusEntry,
          },
          snapshot: {
            ...state.snapshot,
            active_routes: nextRoutes,
          },
        },
        changed: true,
        duplicate: false,
        eventSummary: `Route ${route.route_id} for ${route.vehicle_id}: ${route.node_sequence.join(" -> ")}`,
      };
    }

    case "V2V_NOTIFICATION": {
      const payload = msg.payload as { alerts?: V2VMessage[] };
      const incoming = payload?.alerts ?? [];
      if (incoming.length === 0 || !state.snapshot) {
        return { nextState: state, changed: false, duplicate: false, eventSummary: null };
      }
      const prevIds = new Set(state.snapshot.recent_v2v_messages.map((m) => m.message_id));
      const newCount = incoming.filter((m) => m.message_id && !prevIds.has(m.message_id)).length;
      const mergedMessages = mergeV2VMessages(state.snapshot.recent_v2v_messages, incoming, 50);

      let nextV2VStatus = state.v2vStatus;
      if (nextV2VStatus) {
        const activeCount = mergedMessages.filter((m) => m.status === "active").length;
        nextV2VStatus = {
          ...nextV2VStatus,
          active_instruction_count: activeCount,
          total_v2v_alerts_sent: nextV2VStatus.total_v2v_alerts_sent + newCount,
          recent_messages: mergedMessages,
        };
      }

      return {
        nextState: {
          ...state,
          v2vStatus: nextV2VStatus,
          snapshot: {
            ...state.snapshot,
            recent_v2v_messages: mergedMessages,
            metrics: {
              ...state.snapshot.metrics,
              total_v2v_alerts_sent: state.snapshot.metrics.total_v2v_alerts_sent + newCount,
            },
          },
        },
        changed: true,
        duplicate: false,
        eventSummary: `${incoming.length} simulated V2V corridor alert(s)`,
      };
    }

    case "SYSTEM_STATUS": {
      const payload = msg.payload as {
        component?: string;
        status?: string;
        detail?: string;
      };
      const detail = payload?.detail ?? "";
      const modeMatch = detail.match(/mode=(mock|cv_live|sumo|hybrid)/);
      let nextSnap = state.snapshot;
      let modeOverride = state.modeOverride;
      if (modeMatch) {
        const nextMode = modeMatch[1] as DataSourceMode;
        modeOverride = nextMode;
        if (nextSnap) {
          nextSnap = { ...nextSnap, mode: nextMode };
        }
      }
      return {
        nextState: { ...state, snapshot: nextSnap, modeOverride },
        changed: true,
        duplicate: false,
        eventSummary: `${payload?.component ?? "system"}: ${payload?.status ?? "update"}${detail ? ` (${detail})` : ""}`,
      };
    }

    default:
      return {
        nextState: state,
        changed: true,
        duplicate: false,
        eventSummary: JSON.stringify(msg.payload).slice(0, 90),
      };
  }
}
