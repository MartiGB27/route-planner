// Shapes of the API responses the UI uses (see /docs on the API for all fields).

export type Level = "unknown" | "ok" | "caution" | "severe";

export interface User {
  id: string;
  email: string;
  name: string;
  role: "user" | "admin";
  created_at: string;
  updated_at: string;
}

export interface Page<T> {
  items: T[];
  page: number;
  limit: number;
  total: number;
}

export interface Risk {
  level: Level;
  reasons: string[];
  basis: string | null;
}

export interface QualityItem {
  source: string;
  about: string;
  time: string;
  age_minutes: number;
  stale: boolean;
}

export interface DataQuality {
  complete: boolean;
  stale: boolean;
  items: QualityItem[];
  missing: string[];
}

export interface AirportBrief {
  iata: string;
  icao: string | null;
  name: string;
  city: string | null;
  size: string | null;
}

export interface RouteInfo {
  distance_km: number;
  flight_time_min: number;
  co2_kg_per_passenger: number | null;
  source: "airportmiles" | "estimated";
}

export interface Briefing {
  origin: AirportBrief;
  destination: AirportBrief;
  route: RouteInfo;
  departure_at: string;
  arrival_at: string;
  forecast_until: string | null;
  origin_at_departure: {
    risk: Risk;
    source: "observation" | "forecast";
    raw_metar: string | null;
    raw_taf: string | null;
    flight_category: string | null;
  };
  destination_at_arrival: { risk: Risk; raw_taf: string | null };
  en_route: { risk: Risk; sigmets: number };
  overall_level: Level;
  decision: string;
  decision_text: string;
  data_quality: DataQuality;
}

export interface Alternatives {
  alternatives: {
    airport: AirportBrief;
    distance_to_destination_km: number;
    route_from_origin: RouteInfo;
    arrival_at: string;
    risk: Risk;
  }[];
  rejected: { iata: string; level: Level }[];
  max_distance_km: number;
  data_quality: DataQuality;
}

export interface AirportList {
  country_code: string;
  total: number;
  with_weather: number;
  items: (AirportBrief & { country_code: string; passengers: number | null; weather: boolean })[];
}

export interface Overview {
  country_code: string;
  airports_stored: number;
  airports_with_fresh_weather: number;
  ifr_or_worse_share: number | null;
  by_size: Record<string, Record<string, number>>;
  airports: { iata: string; size: string | null; flight_category: string | null; risk_level: Level; observed_at: string; fresh: boolean }[];
  data_quality: DataQuality;
}

export interface Ranking {
  correlation_passengers_bad_weather: number | null;
  items: {
    iata: string;
    name: string;
    size: string | null;
    passengers: number | null;
    observations: number;
    bad_weather_share: number;
    avg_wind_kt: number;
    max_gust_kt: number;
  }[];
  total: number;
  data_quality: DataQuality;
}

export interface Trend {
  airport: AirportBrief;
  observations: number;
  summary: {
    wind_speed_kt: Stats | null;
    wind_gust_kt: Stats | null;
    temperature_c: Stats | null;
    flight_categories: Record<string, number>;
  };
  points: {
    time: string;
    wind_speed_kt: number | null;
    wind_gust_kt: number | null;
    temperature_c: number | null;
    flight_category: string | null;
  }[];
  gaps: { from: string; to: string }[];
  data_quality: DataQuality;
}

export interface Stats {
  min: number;
  max: number;
  avg: number;
}

export interface SigmetList {
  items: {
    fir_id: string;
    series_id: string;
    hazard: string;
    qualifier: string | null;
    valid_from: string;
    valid_to: string;
    base_ft: number | null;
    top_ft: number | null;
    movement: string | null;
    airports_under: string[];
    raw: string;
  }[];
  total: number;
  firs: string[];
}

export interface EtlRun {
  run_id: string;
  source: string;
  status: "queued" | "running" | "success" | "partial" | "failed";
  triggered_by: string;
  created_at: string;
  started_at: string | null;
  finished_at: string | null;
  fetched: number;
  stored: number;
  errors: string[];
}

export interface Health {
  status: "ok" | "degraded" | "down";
  time: string;
  database: { status: string };
  sources: Record<string, {
    status: string;
    last_success_at?: string | null;
    data_age_minutes?: number | null;
    last_error_at?: string | null;
    last_error?: string | null;
  }>;
  providers?: Record<string, { circuit: string; consecutive_failures: number; retry_in_seconds: number | null; last_error: string | null }>;
}

export interface Usage {
  since: string;
  total: UsageCounts;
  by_status: Record<string, number>;
  by_endpoint: (UsageCounts & { endpoint: string })[];
  by_user: (UsageCounts & { user_id: string })[];
}

export interface UsageCounts {
  requests: number;
  errors: number;
  error_rate: number;
  avg_ms: number;
}
