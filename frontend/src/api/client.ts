import type {
  AnalyzeRequest,
  AnalyzeResponse,
  GeocodeCandidate,
  GeocodeResponse,
  HeatmapResponse,
  UsageReport,
  UsageWindow,
} from "./types";

const API_BASE = (import.meta.env.VITE_API_BASE_URL ?? "").replace(/\/$/, "");

export class ApiRequestError extends Error {
  status: number;
  detail: string;

  constructor(status: number, detail: string) {
    super(detail);
    this.name = "ApiRequestError";
    this.status = status;
    this.detail = detail;
  }
}

async function parseErrorDetail(response: Response): Promise<string> {
  try {
    const body = (await response.json()) as { detail?: string; errors?: unknown };
    if (body?.detail) {
      return body.detail;
    }
  } catch {
    // ignore JSON parse failures
  }
  return `Request failed with status ${response.status}`;
}

export async function geocodeLocations(
  query: string,
  signal?: AbortSignal
): Promise<GeocodeCandidate[]> {
  const url = `${API_BASE}/api/geocode/?q=${encodeURIComponent(query)}`;
  const res = await fetch(url, { signal });
  if (!res.ok) {
    throw new ApiRequestError(res.status, await parseErrorDetail(res));
  }
  const data = (await res.json()) as GeocodeResponse;
  return data.results ?? [];
}

export async function analyzeTrip(
  payload: AnalyzeRequest,
  signal?: AbortSignal
): Promise<AnalyzeResponse> {
  const res = await fetch(`${API_BASE}/api/analyze/`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
    signal,
  });
  if (!res.ok) {
    throw new ApiRequestError(res.status, await parseErrorDetail(res));
  }
  return (await res.json()) as AnalyzeResponse;
}

export async function fetchHeatmap(
  analysisId: string,
  signal?: AbortSignal
): Promise<HeatmapResponse> {
  const res = await fetch(
    `${API_BASE}/api/heatmap/${encodeURIComponent(analysisId)}/`,
    { signal }
  );
  if (!res.ok) {
    throw new ApiRequestError(res.status, await parseErrorDetail(res));
  }
  return (await res.json()) as HeatmapResponse;
}

export async function fetchUsageReport(
  windowRange: UsageWindow = "24h",
  signal?: AbortSignal
): Promise<UsageReport> {
  const res = await fetch(
    `${API_BASE}/api/usage/?window=${encodeURIComponent(windowRange)}`,
    { signal }
  );
  if (!res.ok) {
    throw new ApiRequestError(res.status, await parseErrorDetail(res));
  }
  return (await res.json()) as UsageReport;
}
