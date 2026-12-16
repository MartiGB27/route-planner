// API client: every call goes to /api (proxied to the FastAPI service).
// Handles the bearer token, refreshes it once on a 401 and turns error
// responses ({"error": {...}}) into ApiError.

export interface Tokens {
  access_token: string;
  refresh_token: string;
  role: "user" | "admin";
  user_id: string;
  expires_in: number;
}

export class ApiError extends Error {
  constructor(
    public status: number,
    public code: string,
    message: string,
    public details: unknown = null,
    public requestId: string | null = null,
  ) {
    super(message);
  }
}

const BASE = "/api";
const STORAGE_KEY = "route-planner.tokens";

// The refresh token is kept in localStorage so a reload keeps the session.
// Trade-off: any script on this origin could read it; the API limits the damage
// with short access tokens, rotation and reuse detection.
let tokens: Tokens | null = readStoredTokens();
let sessionEnded: () => void = () => {};
let refreshing: Promise<boolean> | null = null;

function readStoredTokens(): Tokens | null {
  try {
    const raw = localStorage.getItem(STORAGE_KEY);
    return raw ? (JSON.parse(raw) as Tokens) : null;
  } catch {
    return null;
  }
}

export function getTokens(): Tokens | null {
  return tokens;
}

export function setTokens(next: Tokens | null): void {
  tokens = next;
  try {
    if (next) localStorage.setItem(STORAGE_KEY, JSON.stringify(next));
    else localStorage.removeItem(STORAGE_KEY);
  } catch {
    // storage unavailable: the session lasts until the page is closed
  }
}

export function onSessionEnded(callback: () => void): void {
  sessionEnded = callback;
}

async function parseError(response: Response): Promise<ApiError> {
  const requestId = response.headers.get("X-Request-ID");
  try {
    const body = await response.json();
    const e = body?.error;
    if (e) return new ApiError(response.status, e.code, e.message, e.details, e.request_id ?? requestId);
  } catch {
    // not JSON
  }
  return new ApiError(response.status, "http_error", `HTTP ${response.status}`, null, requestId);
}

async function refreshTokens(): Promise<boolean> {
  if (!tokens?.refresh_token) return false;
  refreshing ??= (async () => {
    try {
      const response = await fetch(`${BASE}/auth/refresh`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ refresh_token: tokens?.refresh_token }),
      });
      if (!response.ok) return false;
      setTokens((await response.json()) as Tokens);
      return true;
    } catch {
      return false;
    } finally {
      setTimeout(() => (refreshing = null), 0);
    }
  })();
  return refreshing;
}

interface Options {
  auth?: boolean;
  retry?: boolean;
}

async function request<T>(method: string, path: string, body?: unknown, options: Options = {}): Promise<T> {
  const { auth = true, retry = true } = options;
  const headers: Record<string, string> = {};
  if (body !== undefined) headers["Content-Type"] = "application/json";
  if (auth && tokens) headers.Authorization = `Bearer ${tokens.access_token}`;

  let response: Response;
  try {
    response = await fetch(`${BASE}${path}`, {
      method,
      headers,
      body: body === undefined ? undefined : JSON.stringify(body),
    });
  } catch {
    throw new ApiError(0, "network_error", "The API cannot be reached");
  }

  if (response.status === 401 && auth && retry && tokens) {
    if (await refreshTokens()) return request<T>(method, path, body, { auth, retry: false });
    setTokens(null);
    sessionEnded();
  }
  if (!response.ok) throw await parseError(response);
  if (response.status === 204) return undefined as T;
  return (await response.json()) as T;
}

export const api = {
  get: <T>(path: string) => request<T>("GET", path),
  post: <T>(path: string, body?: unknown, options?: Options) => request<T>("POST", path, body, options),
  put: <T>(path: string, body?: unknown) => request<T>("PUT", path, body),
  del: (path: string) => request<void>("DELETE", path),
};

/** Query string from an object, skipping empty values. */
export function query(params: Record<string, string | number | undefined | null>): string {
  const entries = Object.entries(params).filter(([, v]) => v !== undefined && v !== null && v !== "");
  return entries.length ? `?${new URLSearchParams(entries.map(([k, v]) => [k, String(v)]))}` : "";
}
