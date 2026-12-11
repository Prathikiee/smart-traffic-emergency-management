import assert from "node:assert/strict";
import test from "node:test";
import { renderToStaticMarkup } from "react-dom/server";

import { AdaptiveSignalsPanel } from "../src/components/AdaptiveSignalsPanel";
import { EmergencyPanel } from "../src/components/EmergencyPanel";
import { TrafficVisualization } from "../src/components/TrafficVisualization";
import {
  fetchEmergencyHistory,
  fetchEmergencyRoute,
  fetchV2VStatus,
} from "../src/services/api";
import type {
  CityTopology,
  DashboardSnapshot,
  EdgeWeight,
  EmergencyAlert,
  EmergencyRoute,
  EmergencyRouteStatusResponse,
  IntersectionLiveState,
  SignalTiming,
  V2VMessage,
  V2VStatusResponse,
} from "../src/types/contracts";
import {
  applyWsMessageToDashboard,
  formatPreemptionDisplay,
  mergeV2VMessages,
  type DashboardLiveState,
} from "../src/utils/emergencyHelpers";

const SAMPLE_TOPOLOGY: CityTopology = {
  city_name: "MetroGrid-6",
  intersections: [
    {
      intersection_id: "INT-01",
      name: "Central Ave & 1st St",
      position: { x: 0, y: 400 },
      approaches: [
        {
          approach_id: "INT-01_E",
          direction: "E",
          incoming_edge_id: "EDGE_02_01",
          lanes: 2,
          sumo_lane_ids: [],
        },
      ],
    },
    {
      intersection_id: "INT-02",
      name: "Central Ave & 2nd St",
      position: { x: 400, y: 400 },
      approaches: [],
    },
    {
      intersection_id: "INT-04",
      name: "Market Rd & 1st St",
      position: { x: 0, y: 0 },
      approaches: [
        {
          approach_id: "INT-04_N",
          direction: "N",
          incoming_edge_id: "EDGE_01_04",
          lanes: 2,
          sumo_lane_ids: [],
        },
      ],
    },
    {
      intersection_id: "INT-05",
      name: "Market Rd & 2nd St",
      position: { x: 400, y: 0 },
      approaches: [
        {
          approach_id: "INT-05_W",
          direction: "W",
          incoming_edge_id: "EDGE_04_05",
          lanes: 2,
          sumo_lane_ids: [],
        },
      ],
    },
  ],
  edges: [
    {
      edge_id: "EDGE_01_04",
      from_intersection: "INT-01",
      to_intersection: "INT-04",
      length_m: 400,
      speed_limit_mps: 13.89,
      lanes: 2,
      direction: "S",
    },
    {
      edge_id: "EDGE_04_05",
      from_intersection: "INT-04",
      to_intersection: "INT-05",
      length_m: 400,
      speed_limit_mps: 13.89,
      lanes: 2,
      direction: "E",
    },
    {
      edge_id: "EDGE_02_01",
      from_intersection: "INT-02",
      to_intersection: "INT-01",
      length_m: 400,
      speed_limit_mps: 13.89,
      lanes: 2,
      direction: "W",
    },
  ],
};

function makeSignal(
  intersectionId: string,
  overrides: Partial<SignalTiming> = {}
): SignalTiming {
  return {
    intersection_id: intersectionId,
    control_mode: "adaptive",
    current_phase_id: "NS",
    phase_colors: { N: "green", S: "green", E: "red", W: "red" },
    remaining_sec: 22,
    cycle_length_sec: 70,
    recommended_phases: [
      {
        phase_id: "NS",
        green_directions: ["N", "S"],
        recommended_green_sec: 35,
        baseline_green_sec: 30,
        min_green_sec: 15,
        max_green_sec: 45,
      },
      {
        phase_id: "EW",
        green_directions: ["E", "W"],
        recommended_green_sec: 25,
        baseline_green_sec: 30,
        min_green_sec: 15,
        max_green_sec: 45,
      },
    ],
    preempted_for_vehicle_id: null,
    target_approach_id: null,
    preemption_stage: "normal",
    pedestrian_clearance_remaining_sec: 0,
    preemption_started_at: null,
    restored_from_preemption_at: null,
    reason: "adaptive_baseline",
    updated_at: "2026-12-11T15:00:00Z",
    ...overrides,
  };
}

function makeIntersectionState(
  id: string,
  signal: SignalTiming
): IntersectionLiveState {
  const cfg =
    SAMPLE_TOPOLOGY.intersections.find((i) => i.intersection_id === id) ??
    SAMPLE_TOPOLOGY.intersections[0];
  return {
    config: cfg,
    approaches: {},
    avg_density: 0.32,
    congestion_level: "moderate",
    signal,
    latest_recommendation: null,
    telemetry_source: "cv_live",
  };
}

const SAMPLE_ACTIVE_ALERT: EmergencyAlert = {
  alert_id: "EMG-ACT01",
  vehicle_id: "AMB-101",
  vehicle_type: "ambulance",
  status: "en_route",
  position: { x: 0, y: 400 },
  current_edge_id: "EDGE_01_04",
  heading_deg: 180,
  speed_mps: 16.0,
  origin_node: "INT-01",
  destination_node: "INT-05",
  priority_level: 1,
  detected_by: "cv",
  timestamp: "2026-12-11T15:00:10Z",
  track_id: 14,
  intersection_id: "INT-01",
  approach_id: "INT-01_E",
  confidence: 0.94,
  lifecycle_state: "active",
  target_edge_ids: ["EDGE_01_04", "EDGE_04_05"],
};

const SAMPLE_RESOLVED_ALERT: EmergencyAlert = {
  alert_id: "EMG-RES01",
  vehicle_id: "FIRE-202",
  vehicle_type: "fire_truck",
  status: "cleared",
  position: { x: 400, y: 0 },
  origin_node: "INT-04",
  destination_node: "INT-05",
  heading_deg: 90,
  speed_mps: 14.0,
  priority_level: 1,
  detected_by: "manual",
  timestamp: "2026-12-11T14:58:00Z",
  intersection_id: "INT-04",
  approach_id: "INT-04_N",
  lifecycle_state: "resolved",
};

const SAMPLE_ROUTE: EmergencyRoute = {
  vehicle_id: "AMB-101",
  route_id: "RT-901",
  node_sequence: ["INT-01", "INT-04", "INT-05"],
  edge_sequence: ["EDGE_01_04", "EDGE_04_05"],
  total_distance_m: 800,
  estimated_travel_time_sec: 46,
  baseline_travel_time_sec: 72,
  time_saved_sec: 26,
  total_cost_sec: 58.2,
  origin_node: "INT-01",
  destination_node: "INT-05",
  avoided_blocked_edges: ["EDGE_02_01"],
  recalculation_count: 1,
  recalculation_reason: "edge_blocked:EDGE_02_01",
  upcoming_intersections: [
    {
      intersection_id: "INT-04",
      approach_direction: "N",
      eta_sec: 22,
      distance_m: 400,
      preemption_required: true,
    },
    {
      intersection_id: "INT-05",
      approach_direction: "W",
      eta_sec: 46,
      distance_m: 800,
      preemption_required: true,
    },
  ],
  computed_at: "2026-12-11T15:00:11Z",
};

const SAMPLE_V2V_MESSAGES: V2VMessage[] = [
  {
    message_id: "V2V-WARN-1",
    alert_id: "EMG-ACT01",
    emergency_id: "EMG-ACT01",
    sender_vehicle_id: "AMB-101",
    target_edge_ids: ["EDGE_01_04", "EDGE_04_05"],
    target_intersection_ids: ["INT-01", "INT-04", "INT-05"],
    target_vehicle_ids: ["SIM-INT-04-T501"],
    broadcast_center: { x: 0, y: 400 },
    radius_m: 350,
    action: "hold_before_intersection",
    severity: "warning",
    message_type: "warning",
    status: "active",
    simulated: true,
    message: "[SIMULATED V2V] Hold clear of INT-04 and INT-05 intersections.",
    eta_sec: 22,
    timestamp: "2026-12-11T15:00:11Z",
    expires_at: "2026-12-11T15:00:31Z",
  },
  {
    message_id: "V2V-YLD-1",
    alert_id: "EMG-ACT01",
    emergency_id: "EMG-ACT01",
    sender_vehicle_id: "AMB-101",
    target_edge_ids: ["EDGE_01_04", "EDGE_04_05"],
    target_intersection_ids: ["INT-01", "INT-04", "INT-05"],
    target_vehicle_ids: ["SIM-INT-04-T501"],
    broadcast_center: { x: 0, y: 400 },
    radius_m: 350,
    action: "yield_right",
    severity: "critical",
    message_type: "yield",
    status: "active",
    simulated: true,
    message: "[SIMULATED YIELD] Yield right lane on EDGE_01_04 and EDGE_04_05.",
    eta_sec: 22,
    timestamp: "2026-12-11T15:00:11Z",
    expires_at: "2026-12-11T15:00:26Z",
  },
  {
    message_id: "V2V-CLR-0",
    alert_id: "EMG-RES01",
    emergency_id: "EMG-RES01",
    sender_vehicle_id: "FIRE-202",
    target_edge_ids: ["EDGE_04_05"],
    target_intersection_ids: ["INT-04", "INT-05"],
    target_vehicle_ids: [],
    broadcast_center: { x: 400, y: 0 },
    radius_m: 350,
    action: "corridor_cleared",
    severity: "info",
    message_type: "cancellation",
    status: "cancelled",
    simulated: true,
    message: "[SIMULATED V2V CLEAR] FIRE-202 cleared; resume normal flow.",
    eta_sec: 0,
    timestamp: "2026-12-11T14:58:01Z",
    expires_at: "2026-12-11T14:58:11Z",
  },
];

const SAMPLE_V2V_STATUS: V2VStatusResponse = {
  simulation_only: true,
  hardware_radio: false,
  active_vehicle_count: 1,
  active_instruction_count: 2,
  total_v2v_alerts_sent: 3,
  active_by_vehicle: {
    "AMB-101": {
      vehicle_id: "AMB-101",
      alert_id: "EMG-ACT01",
      target_edge_ids: ["EDGE_01_04", "EDGE_04_05"],
      target_intersection_ids: ["INT-01", "INT-04", "INT-05"],
      messages: SAMPLE_V2V_MESSAGES.slice(0, 2),
    },
  },
  recent_messages: SAMPLE_V2V_MESSAGES,
};

test("API helpers fetch route, history, and V2V status from canonical backend shapes", async () => {
  const routePayload: EmergencyRouteStatusResponse = {
    vehicle_id: "AMB-101",
    alert_id: "EMG-ACT01",
    origin_node: "INT-01",
    destination_node: "INT-05",
    has_route: true,
    reachable: true,
    reason: "edge_blocked:EDGE_02_01",
    detail: null,
    total_cost_sec: 58.2,
    avoided_blocked_edges: ["EDGE_02_01"],
    route: SAMPLE_ROUTE,
  };

  const originalFetch = globalThis.fetch;
  globalThis.fetch = (async (input: RequestInfo | URL) => {
    const url = String(input);
    if (url.includes("/route")) {
      return new Response(JSON.stringify(routePayload), {
        status: 200,
        headers: { "Content-Type": "application/json" },
      });
    }
    if (url.includes("/v2v/status")) {
      return new Response(JSON.stringify(SAMPLE_V2V_STATUS), {
        status: 200,
        headers: { "Content-Type": "application/json" },
      });
    }
    return new Response(JSON.stringify([SAMPLE_RESOLVED_ALERT]), {
      status: 200,
      headers: { "Content-Type": "application/json" },
    });
  }) as typeof fetch;

  try {
    const routeRes = await fetchEmergencyRoute("AMB-101");
    assert.equal(routeRes.reachable, true);
    assert.deepEqual(routeRes.avoided_blocked_edges, ["EDGE_02_01"]);
    assert.equal(routeRes.route?.route_id, "RT-901");

    const v2vRes = await fetchV2VStatus();
    assert.equal(v2vRes.simulation_only, true);
    assert.equal(v2vRes.hardware_radio, false);
    assert.equal(v2vRes.active_instruction_count, 2);

    const histRes = await fetchEmergencyHistory(10);
    assert.equal(histRes.length, 1);
    assert.equal(histRes[0].alert_id, "EMG-RES01");
  } finally {
    globalThis.fetch = originalFetch;
  }
});

test("EmergencyPanel renders active & resolved emergencies, route guidance, avoided edges, and simulated V2V messages", () => {
  const edgeWeights: Record<string, EdgeWeight> = {
    EDGE_01_04: {
      edge_id: "EDGE_01_04",
      from_intersection: "INT-01",
      to_intersection: "INT-04",
      density_score: 0.4,
      congestion_level: "moderate",
      effective_speed_mps: 9.72,
      travel_time_sec: 41.15,
      blocked: false,
    },
    EDGE_04_05: {
      edge_id: "EDGE_04_05",
      from_intersection: "INT-04",
      to_intersection: "INT-05",
      density_score: 0.15,
      congestion_level: "low",
      effective_speed_mps: 12.3,
      travel_time_sec: 32.5,
      blocked: false,
    },
    EDGE_02_01: {
      edge_id: "EDGE_02_01",
      from_intersection: "INT-02",
      to_intersection: "INT-01",
      density_score: 0.9,
      congestion_level: "critical",
      effective_speed_mps: 2.0,
      travel_time_sec: 200.0,
      blocked: true,
    },
  };

  const intStates: IntersectionLiveState[] = [
    makeIntersectionState(
      "INT-04",
      makeSignal("INT-04", {
        control_mode: "preempted",
        preempted_for_vehicle_id: "AMB-101",
        target_approach_id: "INT-04_N",
        preemption_stage: "pedestrian_clearance",
        pedestrian_clearance_remaining_sec: 3.5,
        remaining_sec: 3.5,
        phase_colors: { N: "red", S: "red", E: "green", W: "green" },
      })
    ),
  ];

  const html = renderToStaticMarkup(
    <EmergencyPanel
      emergencies={[SAMPLE_ACTIVE_ALERT]}
      resolvedEmergencies={[SAMPLE_RESOLVED_ALERT]}
      routes={{ "AMB-101": SAMPLE_ROUTE }}
      v2vMessages={SAMPLE_V2V_MESSAGES}
      v2vStatus={SAMPLE_V2V_STATUS}
      intersections={intStates}
      edgeWeights={edgeWeights}
      timelines={{
        "EMG-ACT01": {
          detectedAt: "2026-12-11T15:00:05Z",
          activatedAt: "2026-12-11T15:00:10Z",
        },
        "EMG-RES01": {
          activatedAt: "2026-12-11T14:56:00Z",
          resolvedAt: "2026-12-11T14:58:00Z",
        },
      }}
      mode="cv_live"
      loading={false}
      backendConnected={true}
    />
  );

  // Active & resolved emergency details
  assert.match(html, /AMB-101/);
  assert.match(html, /EMG-ACT01/);
  assert.match(html, /94% conf/);
  assert.match(html, /INT-01 · INT-01_E/);
  assert.match(html, /Active · En Route/);
  assert.match(html, /FIRE-202/);
  assert.match(html, /Resolved \(cleared\)/);
  assert.match(html, /DEMO \/ MANUAL/);

  // Route & avoided blocked edges
  assert.match(html, /RT-901/);
  assert.match(html, /Rerouted x1/);
  assert.match(html, /EDGE_01_04/);
  assert.match(html, /Avoided blocked edges:/);
  assert.match(html, /EDGE_02_01/);
  assert.match(html, /INT-04 \(N\) · ETA 22s · PREEMPT/);

  // Simulated V2V banner & messages (warning, yield, cancellation)
  assert.match(html, /SOFTWARE SIMULATION ONLY/);
  assert.match(html, /no DSRC \/ C-V2X hardware radio/);
  assert.match(html, /HOLD_BEFORE_INTERSECTION/);
  assert.match(html, /YIELD_RIGHT/);
  assert.match(html, /CORRIDOR_CLEARED/);
  assert.match(html, /SIM-INT-04-T501/);

  // Signal preemption transition must NOT falsely say Priority Green Confirmed during ped clearance
  assert.match(html, /Transition: Ped Clearance/);
  assert.doesNotMatch(html, /Priority Green Confirmed/);
  assert.match(html, /Ped Clearance 3\.5s/);
});

test("TrafficVisualization highlights active canonical route corridor and blocked roads", () => {
  const weights: Record<string, EdgeWeight> = {
    EDGE_02_01: {
      edge_id: "EDGE_02_01",
      from_intersection: "INT-02",
      to_intersection: "INT-01",
      density_score: 0.9,
      congestion_level: "critical",
      effective_speed_mps: 2.0,
      travel_time_sec: 200,
      blocked: true,
    },
  };
  const html = renderToStaticMarkup(
    <TrafficVisualization
      topology={SAMPLE_TOPOLOGY}
      intersections={[
        makeIntersectionState("INT-01", makeSignal("INT-01")),
        makeIntersectionState("INT-04", makeSignal("INT-04")),
        makeIntersectionState("INT-05", makeSignal("INT-05")),
      ]}
      edgeWeights={weights}
      activeEmergencies={[SAMPLE_ACTIVE_ALERT]}
      activeRoutes={{ "AMB-101": SAMPLE_ROUTE }}
    />
  );

  assert.match(html, /id="emergencyArrow"/);
  assert.match(html, /marker-end="url\(#emergencyArrow\)"/);
  assert.match(html, /CLOSED/);
  assert.match(html, /Avoided: EDGE_02_01/);
});

test("AdaptiveSignalsPanel and formatPreemptionDisplay distinguish transition, priority green, and restoration", () => {
  const pedTransition = makeSignal("INT-01", {
    control_mode: "preempted",
    preemption_stage: "pedestrian_clearance",
    target_approach_id: "INT-01_E",
    pedestrian_clearance_remaining_sec: 4.0,
    phase_colors: { N: "green", S: "green", E: "red", W: "red" },
  });
  const yellowClear = makeSignal("INT-04", {
    control_mode: "preempted",
    preemption_stage: "yellow_clearance",
    target_approach_id: "INT-04_N",
    phase_colors: { N: "red", S: "red", E: "yellow", W: "yellow" },
  });
  const granted = makeSignal("INT-05", {
    control_mode: "preempted",
    preemption_stage: "priority_green",
    target_approach_id: "INT-05_W",
    phase_colors: { N: "red", S: "red", E: "green", W: "green" },
    preempted_for_vehicle_id: "AMB-101",
  });
  const restored = makeSignal("INT-02", {
    control_mode: "adaptive",
    preemption_stage: "normal",
    restored_from_preemption_at: "2026-12-11T15:02:00Z",
    reason: "restored_adaptive_after_preemption:AMB-101",
  });

  assert.equal(formatPreemptionDisplay(pedTransition).priorityGreenConfirmed, false);
  assert.equal(formatPreemptionDisplay(yellowClear).priorityGreenConfirmed, false);
  assert.equal(formatPreemptionDisplay(granted).priorityGreenConfirmed, true);
  assert.equal(formatPreemptionDisplay(restored).tone, "restored");

  const tableHtml = renderToStaticMarkup(
    <AdaptiveSignalsPanel
      intersections={[
        makeIntersectionState("INT-01", pedTransition),
        makeIntersectionState("INT-05", granted),
        makeIntersectionState("INT-04", restored),
      ]}
    />
  );
  assert.match(tableHtml, /Transition: Ped Clearance/);
  assert.match(tableHtml, /Priority Green Confirmed/);
  assert.match(tableHtml, /Restored Adaptive/);
  assert.match(tableHtml, /Restored adaptive:/);
});

test("WebSocket state helper updates emergency, route, V2V, signal, and suppresses duplicate events", () => {
  const initialSnap: DashboardSnapshot = {
    mode: "cv_live",
    sim_running: false,
    sim_step: 1,
    topology: SAMPLE_TOPOLOGY,
    intersections: {
      "INT-04": makeIntersectionState("INT-04", makeSignal("INT-04")),
      "INT-05": makeIntersectionState("INT-05", makeSignal("INT-05")),
    },
    edge_weights: {},
    active_emergencies: [],
    active_routes: {},
    recent_v2v_messages: [],
    metrics: {
      avg_network_density: 0.2,
      avg_wait_time_sec: 19,
      active_emergency_count: 0,
      preempted_intersections: 0,
      total_v2v_alerts_sent: 0,
    },
  };

  let state: DashboardLiveState = {
    snapshot: initialSnap,
    topology: SAMPLE_TOPOLOGY,
    edgeWeights: {},
    resolvedEmergencies: [],
    routeStatusByVehicle: {},
    v2vStatus: { ...SAMPLE_V2V_STATUS, recent_messages: [], total_v2v_alerts_sent: 0 },
    timelines: {},
  };
  const seenSeq = new Set<string>();

  // 1. EMERGENCY_ALERT activation
  const rAlert = applyWsMessageToDashboard(
    state,
    {
      event: "EMERGENCY_ALERT",
      timestamp: "2026-12-11T15:00:10Z",
      seq: 1,
      payload: SAMPLE_ACTIVE_ALERT as unknown as Record<string, unknown>,
    },
    seenSeq
  );
  assert.equal(rAlert.changed, true);
  assert.equal(rAlert.nextState.snapshot?.active_emergencies.length, 1);
  state = rAlert.nextState;

  // Duplicate seq=1 suppressed cleanly
  const rDup = applyWsMessageToDashboard(
    state,
    {
      event: "EMERGENCY_ALERT",
      timestamp: "2026-12-11T15:00:10Z",
      seq: 1,
      payload: SAMPLE_ACTIVE_ALERT as unknown as Record<string, unknown>,
    },
    seenSeq
  );
  assert.equal(rDup.duplicate, true);
  assert.equal(rDup.changed, false);

  // 2. ROUTE_UPDATE + V2V_NOTIFICATION
  const rRoute = applyWsMessageToDashboard(
    state,
    {
      event: "ROUTE_UPDATE",
      timestamp: "2026-12-11T15:00:11Z",
      seq: 2,
      payload: SAMPLE_ROUTE as unknown as Record<string, unknown>,
    },
    seenSeq
  );
  state = rRoute.nextState;
  assert.equal(state.snapshot?.active_routes["AMB-101"].route_id, "RT-901");

  const rV2V = applyWsMessageToDashboard(
    state,
    {
      event: "V2V_NOTIFICATION",
      timestamp: "2026-12-11T15:00:11Z",
      seq: 3,
      payload: { alerts: [SAMPLE_V2V_MESSAGES[0], SAMPLE_V2V_MESSAGES[0]] },
    },
    seenSeq
  );
  state = rV2V.nextState;
  // Same message_id deduplicated to 1 entry!
  assert.equal(state.snapshot?.recent_v2v_messages.length, 1);

  // 3. Cancellation V2V + EMERGENCY_ALERT resolve clear active instructions & route
  const rCancelV2V = applyWsMessageToDashboard(
    state,
    {
      event: "V2V_NOTIFICATION",
      timestamp: "2026-12-11T15:02:00Z",
      seq: 4,
      payload: {
        alerts: [
          {
            ...SAMPLE_V2V_MESSAGES[2],
            message_id: "V2V-CLR-AMB",
            alert_id: "EMG-ACT01",
            emergency_id: "EMG-ACT01",
            sender_vehicle_id: "AMB-101",
          },
        ],
      },
    },
    seenSeq
  );
  state = rCancelV2V.nextState;
  assert.ok(
    state.snapshot?.recent_v2v_messages.every((m) => m.status === "cancelled")
  );

  const rResolve = applyWsMessageToDashboard(
    state,
    {
      event: "EMERGENCY_ALERT",
      timestamp: "2026-12-11T15:02:01Z",
      seq: 5,
      payload: {
        ...SAMPLE_ACTIVE_ALERT,
        status: "cleared",
        lifecycle_state: "resolved",
        timestamp: "2026-12-11T15:02:01Z",
      },
    },
    seenSeq
  );
  state = rResolve.nextState;
  assert.equal(state.snapshot?.active_emergencies.length, 0);
  assert.equal(state.snapshot?.active_routes["AMB-101"], undefined);
  assert.equal(state.resolvedEmergencies[0].alert_id, "EMG-ACT01");
});

test("EmergencyPanel renders loading, empty, unreachable route, and error states cleanly", () => {
  const loadingHtml = renderToStaticMarkup(
    <EmergencyPanel
      emergencies={[]}
      routes={{}}
      v2vMessages={[]}
      loading={true}
      backendConnected={true}
    />
  );
  assert.match(loadingHtml, /Loading Emergency &amp; Route Telemetry/);

  const errorAndUnreachableHtml = renderToStaticMarkup(
    <EmergencyPanel
      emergencies={[SAMPLE_ACTIVE_ALERT]}
      routes={{}}
      routeStatusByVehicle={{
        "AMB-101": {
          vehicle_id: "AMB-101",
          alert_id: "EMG-ACT01",
          origin_node: "INT-01",
          destination_node: "INT-05",
          has_route: false,
          reachable: false,
          reason: "unreachable_destination",
          detail: "All paths to INT-05 are blocked.",
          avoided_blocked_edges: ["EDGE_01_04", "EDGE_04_05"],
          route: null,
        },
      }}
      v2vMessages={[]}
      loading={false}
      backendConnected={false}
      error="Connection refused"
    />
  );
  assert.match(errorAndUnreachableHtml, /Emergency \/ V2V Feed Offline:/);
  assert.match(errorAndUnreachableHtml, /Route Unreachable:/);
  assert.match(errorAndUnreachableHtml, /All paths to INT-05 are blocked/);
  assert.match(errorAndUnreachableHtml, /No Matching Simulated V2V Broadcasts/);
});

test("mergeV2VMessages deduplicates repeated message IDs and preserves status upgrades", () => {
  const first = mergeV2VMessages([], [SAMPLE_V2V_MESSAGES[0]]);
  assert.equal(first.length, 1);
  const dup = mergeV2VMessages(first, [SAMPLE_V2V_MESSAGES[0]]);
  assert.equal(dup.length, 1);
  const upgraded = mergeV2VMessages(dup, [{ ...SAMPLE_V2V_MESSAGES[0], status: "cancelled" }]);
  assert.equal(upgraded.length, 1);
  assert.equal(upgraded[0].status, "cancelled");
});
