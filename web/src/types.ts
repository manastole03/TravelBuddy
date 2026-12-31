export interface Place {
  id: string;
  kind: "see" | "eat" | "do" | "stay";
  name: string;
  about: string;
  lat: number;
  lon: number;
  photo: string | null;
  url: string | null;
  price: string | null;
  source: string;
}

export interface Item {
  id: string;
  time: string;
  kind: "see" | "do" | "eat" | "travel" | "rest";
  duration_min: number;
  title: string;
  detail: string;
  cost: number;
  place: Place | null;
}

export interface DayWeather {
  date: string;
  hi: number;
  lo: number;
  rain_mm: number;
}

export interface Day {
  day: number;
  date: string;
  stop: number;
  theme: string;
  weather: DayWeather | null;
  items: Item[];
}

export interface Stop {
  stop: number;
  city: string;
  country: string;
  lat: number;
  lon: number;
  days: number;
  start_date: string;
}

export interface Stay {
  id: string;
  stop: number;
  name: string;
  type: string;
  stars: number | null;
  lat: number;
  lon: number;
  url: string | null;
  km_to_centre: number;
  reason: string;
  booking_url: string;
}

interface Airport {
  iata: string;
  name: string;
  city: string;
}

export type Flights =
  | { mode: "ground"; km: number; from: string; to: string }
  | {
      mode: "air";
      from: Airport;
      to: Airport;
      return_from: Airport;
      km: number;
      hours: number;
      likely_connection: boolean;
      fare_low: number | null;
      fare_high: number | null;
      airlines: string[];
      search_url: string;
    };

export interface Plan {
  title: string;
  overview: string;
  brief: {
    days: number;
    travelers: number;
    start_date: string;
    currency: string;
    budget_total: number | null;
    assumptions: string[];
  };
  stops: Stop[];
  days: Day[];
  stays: Stay[];
  flights: Flights | null;
  weather: { stop: number; kind: "forecast" | "typical"; wet_day_percent: number | null }[];
  budget: {
    currency: string;
    total: number;
    per_person: number;
    limit: number | null;
    lines: { key: string; label: string; amount: number; basis: string }[];
  };
  packing: string[];
  tips: string[];
  links: { title: string; url: string }[];
  gaps: string[];
  checks: { name: string; ok: boolean; detail: string }[];
}

export interface Message {
  role: "user" | "assistant";
  text: string;
}

export interface Snapshot {
  plan: Plan | null;
  messages: Message[];
  resumable: boolean;
}

export interface Trip extends Snapshot {
  id: string;
  title: string;
  share_token: string | null;
  running?: boolean;
}

export interface TripSummary {
  id: string;
  title: string;
  updated_at: string;
  shared: boolean;
  start_date: string | null;
  days: number | null;
}

export interface Config {
  ready: boolean;
  key_source: "session" | "server" | null;
  models: { chat: string; planner: string };
  web_search: boolean;
  airline_lookup: boolean;
  saves_trips: boolean;
  max_message_chars: number;
}

export interface Step {
  id: string;
  label: string;
  status: "running" | "done" | "failed";
  detail: string;
  ms: number;
}

export type RunEvent =
  | { type: "started"; trip_id: string }
  | ({ type: "step" } & Step)
  | { type: "token"; text: string }
  | { type: "trip"; snapshot: Snapshot }
  | { type: "error"; message: string; code: string; retryable: boolean }
  | { type: "done"; seconds: number; tokens: number };
