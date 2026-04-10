/** Base URL for the FastAPI backend (no trailing slash). */
const fromEnv = process.env.NEXT_PUBLIC_API_URL?.trim();
const API_URL =
  fromEnv && fromEnv.length > 0 ? fromEnv : "http://localhost:8000";
const API_BASE = API_URL.replace(/\/$/, "");

export type LangfuseMetrics = {
  configured: boolean;
  total_traces: number | null;
  traces_last_7_days: number | null;
  total_cost_usd: number | null;
  avg_generation_latency_ms: number | null;
  error: string | null;
  usage_metrics_error: string | null;
};

export type DayCount = { day: string; count: number };
export type ErrorTypeCount = { name: string; count: number };

export type Metrics = {
  total_incidents: number;
  feedback_up: number;
  feedback_down: number;
  incidents_last_7_days: number;
  log_files_indexed: number;
  incidents_per_day: DayCount[];
  error_types: ErrorTypeCount[];
  severity_counts: Record<string, number>;
  severity_over_time: Array<{ day: string; P0: number; P1: number; P2: number }>;
  langfuse: LangfuseMetrics;
};

export type AnalyzeResponse = {
  incident_id: string;
  timestamp?: string;
  triage?: {
    severity?: string;
    rationale?: string;
    customer_impact?: string;
  };
  root_cause: { summary?: string; hypothesis?: string };
  fix_steps: {
    immediate?: string[];
    short_term?: string[];
    long_term?: string[];
  };
  postmortem: {
    summary?: string;
    impact?: string;
    detection_gaps?: string[];
    prevention_actions?: string[];
  };
  rag_matches: Array<{
    source_path: string;
    score: number;
    text_preview: string;
    chunk_index: number;
    start_line: number;
    end_line: number;
  }>;
  evidence: Array<Record<string, unknown>>;
  usage?: {
    model?: string;
    input_tokens?: number;
    output_tokens?: number;
    total_tokens?: number;
    estimated_cost_usd?: number;
    estimated?: boolean;
  };
  analysis_time_s?: number;
};

export type IncidentRecord = {
  id: string;
  timestamp?: string | null;
  query_preview?: string | null;
  analysis?: Record<string, unknown> | null;
};

export type IncidentDetail = {
  id: string;
  timestamp?: string | null;
  query: string;
  analysis?: Record<string, unknown> | null;
};

async function fetchJson<T>(path: string, init?: RequestInit): Promise<T> {
  const res = await fetch(`${API_BASE}${path}`, {
    cache: "no-store",
    ...init,
    headers: {
      "Content-Type": "application/json",
      ...init?.headers,
    },
  });
  if (!res.ok) {
    const text = await res.text();
    throw new Error(text || res.statusText);
  }
  return res.json() as Promise<T>;
}

export async function getMetrics(): Promise<Metrics> {
  return fetchJson<Metrics>("/metrics");
}

export async function getIncidents(): Promise<IncidentRecord[]> {
  return fetchJson<IncidentRecord[]>("/incidents");
}

export async function getIncident(incidentId: string): Promise<IncidentDetail> {
  return fetchJson<IncidentDetail>(`/incidents/${encodeURIComponent(incidentId)}`);
}

export async function analyzeLog(logText: string): Promise<AnalyzeResponse> {
  return fetchJson<AnalyzeResponse>("/analyze", {
    method: "POST",
    body: JSON.stringify({ log_text: logText }),
  });
}

export async function getHealth(): Promise<{ status: string }> {
  return fetchJson<{ status: string }>("/health");
}

export { API_BASE, API_URL };
