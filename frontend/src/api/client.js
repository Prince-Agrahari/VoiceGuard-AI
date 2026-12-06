/**
 * Centralized HTTP client for the VoiceGuard AI backend.
 * Reads VITE_API_BASE_URL (existing repo config) or VITE_API_URL.
 */

const configuredBaseUrl =
  import.meta.env.VITE_API_BASE_URL ||
  import.meta.env.VITE_API_URL ||
  "http://localhost:8000";

export const API_BASE_URL = configuredBaseUrl.replace(/\/+$/, "");

export class ApiError extends Error {
  constructor(message, { status = 0, payload = null } = {}) {
    super(message);
    this.name = "ApiError";
    this.status = status;
    this.payload = payload;
  }
}

function buildQuery(params = {}) {
  const search = new URLSearchParams();
  Object.entries(params).forEach(([key, value]) => {
    if (value !== undefined && value !== null && value !== "") {
      search.set(key, String(value));
    }
  });
  const encoded = search.toString();
  return encoded ? `?${encoded}` : "";
}

async function request(path, { method = "GET", body, signal } = {}) {
  const url = `${API_BASE_URL}${path}`;
  const headers = { Accept: "application/json" };
  const init = { method, headers, signal };

  if (body !== undefined) {
    headers["Content-Type"] = "application/json";
    init.body = JSON.stringify(body);
  }

  let response;
  try {
    response = await fetch(url, init);
  } catch (err) {
    if (err && err.name === "AbortError") {
      throw err;
    }
    throw new ApiError(
      `Unable to reach VoiceGuard API at ${API_BASE_URL}. Ensure the backend server is running.`,
      { status: 0 }
    );
  }

  const contentType = response.headers.get("content-type") || "";
  const isJson = contentType.includes("application/json");
  let payload = null;
  if (isJson) {
    try {
      payload = await response.json();
    } catch {
      payload = null;
    }
  } else {
    const text = await response.text();
    payload = text ? { detail: text } : null;
  }

  if (!response.ok) {
    const detail =
      (payload && typeof payload.detail === "string" && payload.detail) ||
      (payload && Array.isArray(payload.detail) && payload.detail[0]?.msg) ||
      `Request failed with HTTP ${response.status}`;
    throw new ApiError(detail, { status: response.status, payload });
  }

  return payload;
}

export const apiClient = {
  getHealth: (signal) => request("/health", { signal }),
  getDatabaseHealth: (signal) => request("/health/db", { signal }),

  getAnalyticsOverview: (signal) =>
    request("/api/v1/analytics/overview", { signal }),

  listCalls: (params = {}, signal) =>
    request(`/api/v1/calls${buildQuery(params)}`, { signal }),

  getCall: (callId, signal) =>
    request(`/api/v1/calls/${encodeURIComponent(callId)}`, { signal }),

  createCall: (payload, signal) =>
    request("/api/v1/calls", { method: "POST", body: payload, signal }),

  auditCall: (callId, signal) =>
    request(`/api/v1/calls/${encodeURIComponent(callId)}/audit`, {
      method: "POST",
      signal,
    }),

  listViolations: (params = {}, signal) =>
    request(`/api/v1/violations${buildQuery(params)}`, { signal }),

  getViolation: (violationId, signal) =>
    request(`/api/v1/violations/${encodeURIComponent(violationId)}`, { signal }),

  listPolicies: (params = {}, signal) =>
    request(`/api/v1/policies${buildQuery(params)}`, { signal }),
};
