const API_BASE = import.meta.env.VITE_API_URL || "http://localhost:8000/api/v1";
export const SESSION_EXPIRED_EVENT = "hrms:session-expired";

/** Readable text from a FastAPI error body: a string detail, or a list of validation errors. */
export function errorMessage(body) {
  if (typeof body?.detail === "string") return body.detail;
  if (Array.isArray(body?.detail) && body.detail.length) {
    return body.detail.map(item => {
      const field = (item.loc || []).filter(part => part !== "body" && part !== "query").join(".");
      const text = String(item.msg || "Invalid value").replace(/^Value error, /, "");
      return field ? `${field}: ${text}` : text;
    }).join("; ");
  }
  return "The request could not be completed.";
}

export class ApiError extends Error {
  constructor(message, status) {
    super(message);
    this.status = status;
  }
}

export async function apiRequest(path, options = {}) {
  const token = sessionStorage.getItem("hrms_access_token");
  const headers = new Headers(options.headers || {});
  if (token) headers.set("Authorization", `Bearer ${token}`);
  const isFormData = typeof FormData !== "undefined" && options.body instanceof FormData;
  if (options.body !== undefined && !isFormData) headers.set("Content-Type", "application/json");
  let response;
  try {
    response = await fetch(`${API_BASE}${path}`, {
      ...options,
      headers,
      body: options.body === undefined ? undefined : isFormData ? options.body : JSON.stringify(options.body)
    });
  } catch {
    throw new ApiError("Could not reach the HRMS API. Check that the backend is running.", 0);
  }
  if (!response.ok) {
    const body = await response.json().catch(() => ({}));
    if (response.status === 401 && token && !path.startsWith("/auth/")) {
      // The session ended (token expired or account disabled): sign out everywhere instead of failing page by page.
      clearAccessToken();
      window.dispatchEvent(new CustomEvent(SESSION_EXPIRED_EVENT));
    }
    throw new ApiError(errorMessage(body), response.status);
  }
  if (options.responseType === "blob") return response.blob();
  if (response.status === 204) return null;
  return response.json();
}

export function getAccessToken() {
  return sessionStorage.getItem("hrms_access_token");
}

/** ws:// or wss:// URL for an API path. Works with an absolute API URL or a same-origin one such as "/api/v1". */
export function websocketUrl(path) {
  const base = new URL(API_BASE, window.location.href);
  base.protocol = base.protocol === "https:" ? "wss:" : "ws:";
  return `${base.toString().replace(/\/$/, "")}${path}`;
}

export function saveAccessToken(token) {
  sessionStorage.setItem("hrms_access_token", token);
}

export function clearAccessToken() {
  sessionStorage.removeItem("hrms_access_token");
}
