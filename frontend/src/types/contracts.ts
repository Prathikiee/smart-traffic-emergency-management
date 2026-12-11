export type Direction = "N" | "S" | "E" | "W";

export type VehicleClass =
  | "car"
  | "motorcycle"
  | "bus"
  | "truck"
  | "ambulance"
  | "fire_truck"
  | "police";

export type CongestionLevel = "low" | "moderate" | "high" | "critical";
export type SignalColor = "red" | "yellow" | "green";
export type SignalControlMode = "adaptive" | "fixed" | "preempted" | "recovery" | "manual";
export type EmergencyStatus = "detected" | "dispatched" | "en_route" | "arrived" | "cleared";
export type V2VAction =
  | "yield_right"
  | "clear_center_lane"
  | "hold_before_intersection"
  | "corridor_clearing"
  | "corridor_cleared";
export type AlertSeverity = "info" | "warning" | "critical";
export type DataSourceMode = "mock" | "cv_live" | "sumo" | "hybrid";

export type WsEventType =
  | "STATE_SNAPSHOT"
  | "DENSITY_UPDATE"
  | "SIGNAL_UPDATE"
  | "EMERGENCY_ALERT"
  | "ROUTE_UPDATE"
  | "V2V_NOTIFICATION"
  | "SIMULATION_TICK"
  | "SYSTEM_STATUS";

export interface GeoPoint {
  x: number;
  y: number;
  lat?: number | null;
  lon?: number | null;
}

export interface BoundingBox {
  x1: number;
  y1: number;
  x2: number;
  y2: number;
}

export interface VehicleDetection {
  track_id?: number | null;
  vehicle_class: VehicleClass;
  confidence: number;
  approach_id: string;
  bbox?: BoundingBox | null;
  is_emergency: boolean;
}

export interface ApproachDensity {
  approach_id: string;
  direction: Direction;
  vehicle_counts: Partial<Record<VehicleClass, number>>;
  total_vehicles: number;
  pcu_load: number;
  density_score: number;
  queue_length_m: number;
  avg_speed_mps?: number | null;
  congestion_level: CongestionLevel;
  emergency_detected: boolean;
}

export interface TrafficDensity {
  source_id: string;
  intersection_id: string;
  timestamp: string;
  frame_id: number;
  fps: number;
  approaches: ApproachDensity[];
  detections: VehicleDetection[];
  emergency_sightings: VehicleDetection[];
}

export interface PhaseTiming {
  phase_id: string;
  green_directions: Direction[];
  recommended_green_sec: number;
  baseline_green_sec: number;
  min_green_sec: number;
  max_green_sec: number;
}

export interface SignalTiming {
  intersection_id: string;
  control_mode: SignalControlMode;
  current_phase_id: string;
  phase_colors: Record<Direction, SignalColor>;
  remaining_sec: number;
  cycle_length_sec: number;
  recommended_phases: PhaseTiming[];
  preempted_for_vehicle_id?: string | null;
  reason: string;
  updated_at: string;
}

export interface EmergencyAlert {
  alert_id: string;
  vehicle_id: string;
  vehicle_type: VehicleClass;
  status: EmergencyStatus;
  position: GeoPoint;
  current_edge_id?: string | null;
  heading_deg: number;
  speed_mps: number;
  origin_node: string;
  destination_node: string;
  priority_level: number;
  detected_by: string;
  timestamp: string;
}

export interface CorridorIntersectionETA {
  intersection_id: string;
  approach_direction: Direction;
  eta_sec: number;
  distance_m: number;
  preemption_required: boolean;
}

export interface EmergencyRoute {
  vehicle_id: string;
  route_id: string;
  node_sequence: string[];
  edge_sequence: string[];
  total_distance_m: number;
  estimated_travel_time_sec: number;
  baseline_travel_time_sec: number;
  time_saved_sec: number;
  upcoming_intersections: CorridorIntersectionETA[];
  origin_node?: string | null;
  destination_node?: string | null;
  total_cost_sec?: number | null;
  avoided_blocked_edges?: string[];
  recalculation_reason?: string | null;
  recalculation_count?: number;
  computed_at: string;
}

export interface V2VMessage {
  message_id: string;
  alert_id?: string | null;
  emergency_id?: string | null;
  sender_vehicle_id: string;
  target_edge_ids: string[];
  target_intersection_ids?: string[];
  target_vehicle_ids: string[];
  broadcast_center: GeoPoint;
  radius_m: number;
  action: V2VAction;
  severity: AlertSeverity;
  message_type?: string;
  status?: string;
  simulated?: boolean;
  message: string;
  eta_sec?: number | null;
  timestamp: string;
  expires_at: string;
}

export interface ApproachConfig {
  approach_id: string;
  direction: Direction;
  incoming_edge_id: string;
  lanes: number;
  sumo_lane_ids: string[];
}

export interface IntersectionConfig {
  intersection_id: string;
  name: string;
  position: GeoPoint;
  sumo_tls_id?: string | null;
  approaches: ApproachConfig[];
}

export interface RoadEdgeConfig {
  edge_id: string;
  from_intersection: string;
  to_intersection: string;
  length_m: number;
  speed_limit_mps: number;
  lanes: number;
  direction: Direction;
}

export interface CityTopology {
  city_name: string;
  intersections: IntersectionConfig[];
  edges: RoadEdgeConfig[];
}

export interface EdgeWeight {
  edge_id: string;
  from_intersection: string;
  to_intersection: string;
  density_score: number;
  congestion_level: CongestionLevel;
  effective_speed_mps: number;
  travel_time_sec: number;
  blocked: boolean;
}

export interface AdaptiveTimingRecommendation {
  intersection_id: string;
  computed_at: string;
  ns_demand_pcu: number;
  ew_demand_pcu: number;
  recommended_ns_green_sec: number;
  recommended_ew_green_sec: number;
  estimated_wait_reduction_pct: number;
  applied: boolean;
}

export interface SystemMetrics {
  avg_network_density: number;
  avg_wait_time_sec: number;
  active_emergency_count: number;
  preempted_intersections: number;
  total_v2v_alerts_sent: number;
}

export type TelemetrySourceKind = "none" | "mock" | "cv_live" | "sumo";

export interface IntersectionLiveState {
  config: IntersectionConfig;
  approaches: Partial<Record<Direction, ApproachDensity>>;
  avg_density: number;
  congestion_level: CongestionLevel;
  signal: SignalTiming;
  latest_recommendation?: AdaptiveTimingRecommendation | null;
  telemetry_source?: TelemetrySourceKind | string;
  last_source_id?: string | null;
  last_frame_id?: number | null;
  last_telemetry_at?: string | null;
  total_detected_vehicles?: number;
  latest_detections?: VehicleDetection[];
  latest_emergency_sightings?: VehicleDetection[];
}

export interface DashboardSnapshot {
  mode: DataSourceMode;
  sim_running: boolean;
  sim_step: number;
  topology: CityTopology;
  intersections: Record<string, IntersectionLiveState>;
  edge_weights: Record<string, EdgeWeight>;
  active_emergencies: EmergencyAlert[];
  active_routes: Record<string, EmergencyRoute>;
  recent_v2v_messages: V2VMessage[];
  metrics: SystemMetrics;
}

export interface HealthStatus {
  status: string;
  service: string;
  version: string;
  mode: DataSourceMode;
  sim_running: boolean;
  ws_clients: number;
  intersections_loaded: number;
  uptime_sec: number;
  timestamp: string;
}

export interface WsMessage<T = Record<string, unknown>> {
  event: WsEventType;
  timestamp: string;
  seq: number;
  payload: T;
}

export interface CameraSourceStatus {
  source_id: string;
  has_frame: boolean;
  latest_frame_id: number | null;
  last_updated: string | null;
  frame_bytes_len: number;
  active_viewers: number;
}

export interface IntersectionCameraStatus {
  intersection_id: string;
  intersection_name: string;
  has_frame: boolean;
  latest_source_id: string | null;
  latest_frame_id: number | null;
  stream_url: string;
  ingest_url: string;
  last_updated: string | null;
  frame_bytes_len: number;
  active_viewers: number;
  sources: CameraSourceStatus[];
}

export interface CameraStatusResponse {
  total_intersections: number;
  active_cameras: number;
  cameras: IntersectionCameraStatus[];
}
