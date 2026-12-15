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
