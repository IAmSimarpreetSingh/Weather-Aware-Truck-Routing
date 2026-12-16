export type RiskLevel = 0 | 1 | 2 | 3 | 4;

export type RiskLabel =
  | "Low"
  | "Moderate"
  | "High"
  | "Severe"
  | "No Travel"
  | "unknown";

export interface PlaceInput {
  label: string;
  lat?: number;
  lon?: number;
}

export interface GeocodeCandidate {
  label: string;
  lat: number;
  lon: number;
  country: string;
}

export interface GeocodeResponse {
  results: GeocodeCandidate[];
}

export interface AnalyzeRequest {
  origin: PlaceInput | string;
  destination: PlaceInput | string;
  departure_time: string;
  load_lb: number;
}

export interface CheckpointInfo {
  index: number;
  lat: number;
  lon: number;
  mile: number;
  cell_miles: number;
  eta_utc: string;
  eta_local: string;
  eta_destination_local?: string;
  wind_mph: number | null;
  wind_speed_mph: number | null;
  wind_gusts_mph: number | null;
  rain_in_hr: number | null;
  snow_in_hr: number | null;
  risk_level: RiskLevel | null;
  risk_label: RiskLabel;
  drivers: string[];
  load_escalated: boolean;
}

export interface RouteGeometry {
  type: "LineString";
  coordinates: Array<[number, number]>; // [lon, lat]
}

export interface RouteOption {
  route_id: string;
  summary: string;
  distance_miles: number;
  duration_seconds: number;
  has_no_travel: boolean;
  no_travel_miles: number;
  severe_miles: number;
  high_miles: number;
  moderate_miles: number;
  low_miles: number;
  unknown_miles: number;
  unknown_count: number;
  avg_risk: number;
  max_risk: RiskLevel | null;
  max_risk_label: RiskLabel;
  warnings: string[];
  geometry: RouteGeometry;
  checkpoints: CheckpointInfo[];
}

export interface AnalyzeResponse {
  analysis_id: string;
  routing_provider?: string;
  origin: { label: string; lat: number; lon: number };
  destination: { label: string; lat: number; lon: number };
  origin_timezone: string;
  destination_timezone?: string;
  departure_local: string;
  departure_utc: string;
  forecast_horizon_utc: string;
  load_lb: number;
  wind_basis: "gust_max" | "sustained";
  recommended_route_id: string | null;
  no_safe_route: boolean;
  weather_unavailable?: boolean;
  recommendation_reason: string;
  warnings: string[];
  meta: {
    raw_vertices: number;
    simplified_vertices: number;
    heatmap_points: number;
  };
  routes: RouteOption[];
}

export type HeatmapPoint = [number, number, Array<RiskLevel | null>];

export interface HeatmapResponse {
  analysis_id: string;
  start_time: string;
  step_hours: number;
  points: HeatmapPoint[];
}

export type UsageWindow = "1h" | "24h" | "7d";

export interface EndpointUsageRow {
  endpoint: "directions" | "geocode";
  actual_requests: number;
  successful_requests: number;
  failed_requests: number;
  upstream_429_count?: number;
  locally_rejected_count?: number;
  rate_limited_count: number;
  retry_count: number;
  cache_hits: number;
  cache_hit_ratio: number;
  avg_response_ms: number;
  app_rpm_limit: number;
  provider_rpm_limit: number;
  provider_quota_limit: number;
}

export interface LastRateLimitError {
  timestamp_utc: string;
  request_id: string;
  endpoint: string;
  variant: string;
  error_category: string;
  rate_limit_source: string;
  status_code: number | null;
  reached_heigit: boolean;
  retry_after_seconds: number | null;
}

export interface ObservedQuotaSnapshot {
  limit: number | null;
  remaining: number | null;
  reset_epoch: number | null;
  observed_at_utc: string;
}

export interface UsageTimelineBucket {
  bucket_utc: string;
  directions: number;
  geocode: number;
  cache_hits: number;
  rate_limited: number;
  locally_rejected?: number;
}

export interface UsageReport {
  window: UsageWindow;
  window_minutes: number;
  generated_at_utc: string;
  rate_limiter: {
    redis_configured: boolean;
    redis_healthy: boolean | null;
    global_rate_limit_enforced: boolean;
    mode: "redis_global" | "process_local_not_global";
    redis_cooldown_status?: "active" | "inactive" | "unavailable";
    current_minute_directions_count: number;
    current_minute_geocode_count: number;
  };
  limits: {
    directions: { app_rpm: number; provider_rpm: number; provider_quota: number };
    geocode: { app_rpm: number; provider_rpm: number; provider_quota: number };
  };
  summary: {
    total_actual_ors_requests: number;
    logical_requests?: number;
    directions_requests: number;
    geocode_requests: number;
    successful_requests: number;
    failed_requests: number;
    http_429_count: number;
    locally_rejected_count?: number;
    app_throttled_count: number;
    app_rate_limit_count?: number;
    redis_rate_limit_count?: number;
    redis_cooldown_rejections?: number;
    retry_count: number;
    avg_response_ms: number;
    cache_hits: number;
    cache_misses: number;
    cache_hit_ratio: number;
    latest_observed_remaining_quota: number | null;
    requests_per_minute: number;
  };
  last_rate_limit_error?: LastRateLimitError | null;
  provider_observed_quota: {
    directions: ObservedQuotaSnapshot | null;
    geocode: ObservedQuotaSnapshot | null;
  };
  by_endpoint: EndpointUsageRow[];
  timeline: UsageTimelineBucket[];
}
