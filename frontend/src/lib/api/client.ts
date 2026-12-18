import { tokenStore } from "@/lib/auth/token-store";
import type { ErrorResponse } from "@/types/api";

const BASE_URL = (import.meta.env.VITE_API_BASE_URL ?? "/api/v1").replace(/\/$/, "");

/** An error returned by the API in its `{"error": {...}}` envelope (or a network failure). */
export class ApiError extends Error {
  readonly status: number;
  readonly code: string;
  readonly details: unknown;
  readonly requestId: string | null;

  constructor(status: number, code: string, message: string, details?: unknown, requestId?: string | null) {
    super(message);
    this.name = "ApiError";
    this.status = status;
    this.code = code;
    this.details = details;
    this.requestId = requestId ?? null;
  }

  /**
   * Field-level messages from a 422 `validation_error`. The backend sends
   * `details: [{location: "body.config.temperature", message, type}]`; keys here drop the
   * leading "body." so they match form field paths ("config.temperature").
   */
  fieldErrors(): Record<string, string> {
    const out: Record<string, string> = {};
    if (this.code !== "validation_error" || !Array.isArray(this.details)) return out;
    for (const item of this.details as Array<{ location?: string; message?: string }>) {
      if (!item.location || !item.message) continue;
      const field = item.location.replace(/^body\.?/, "") || "_";
      if (!(field in out)) out[field] = item.message.replace(/^Value error, /, "");
    }
    return out;
  }
}

/** Called when the API rejects the stored token; the auth provider signs the user out. */
let onUnauthorized: (() => void) | null = null;
export function setUnauthorizedHandler(handler: (() => void) | null): void {
  onUnauthorized = handler;
}

type QueryValue = string | number | boolean | null | undefined;
/** An array value is sent as a repeated parameter: `?status=a&status=b`. */
type Query = Record<string, QueryValue | readonly QueryValue[]>;

interface RequestOptions {
  query?: Query;
  body?: unknown;
  signal?: AbortSignal;
  /** Skip the Authorization header (login / register / health). */
  anonymous?: boolean;
}

function buildUrl(path: string, query?: Query): string {
  const url = `${BASE_URL}${path}`;
  if (!query) return url;
  const params = new URLSearchParams();
  for (const [key, raw] of Object.entries(query)) {
    for (const value of Array.isArray(raw) ? raw : [raw]) {
      if (value !== undefined && value !== null && value !== "") params.append(key, String(value));
    }
  }
  const qs = params.toString();
  return qs ? `${url}?${qs}` : url;
}

async function request<T>(method: string, path: string, options: RequestOptions = {}): Promise<T> {
  const headers: Record<string, string> = { Accept: "application/json" };
  if (options.body !== undefined) headers["Content-Type"] = "application/json";
  const session = options.anonymous ? null : tokenStore.get();
  if (session) headers.Authorization = `Bearer ${session.accessToken}`;

  let response: Response;
  try {
    response = await fetch(buildUrl(path, options.query), {
      method,
      headers,
      body: options.body === undefined ? undefined : JSON.stringify(options.body),
      signal: options.signal,
    });
  } catch (cause) {
    if (cause instanceof DOMException && cause.name === "AbortError") throw cause;
    throw new ApiError(0, "network_error", "Cannot reach the API. Check that the backend is running.");
  }

  if (response.status === 204) return undefined as T;

  const text = await response.text();
  let payload: unknown = undefined;
  if (text) {
    try {
      payload = JSON.parse(text);
    } catch {
      payload = undefined;
    }
  }

  if (!response.ok) {
    const body = (payload as ErrorResponse | undefined)?.error;
    const error = new ApiError(
      response.status,
      body?.code ?? `http_${response.status}`,
      body?.message ?? response.statusText ?? "Request failed.",
      body?.details,
      body?.request_id ?? response.headers.get("X-Request-ID"),
    );
    if (response.status === 401 && !options.anonymous) {
      tokenStore.clear();
      onUnauthorized?.();
    }
    throw error;
  }

  return payload as T;
}

export const api = {
  get: <T>(path: string, options?: Omit<RequestOptions, "body">) => request<T>("GET", path, options),
  post: <T>(path: string, body?: unknown, options?: RequestOptions) => request<T>("POST", path, { ...options, body }),
  patch: <T>(path: string, body: unknown, options?: RequestOptions) => request<T>("PATCH", path, { ...options, body }),
  put: <T>(path: string, body: unknown, options?: RequestOptions) => request<T>("PUT", path, { ...options, body }),
  delete: <T = void>(path: string, options?: RequestOptions) => request<T>("DELETE", path, options),
};
