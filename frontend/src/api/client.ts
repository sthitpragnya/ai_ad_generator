export const API_BASE = "/api/v1";
const UNSAFE = new Set(["POST", "PUT", "PATCH", "DELETE"]);

export class ApiError extends Error {
  constructor(
    public status: number,
    message: string,
  ) {
    super(message);
    this.name = "ApiError";
  }
}

function readCookie(name: string): string | null {
  const match = document.cookie.split("; ").find((c) => c.startsWith(`${name}=`));
  const value = match?.slice(name.length + 1);
  return value ? decodeURIComponent(value) : null;
}

async function csrfToken(): Promise<string> {
  let token = readCookie("csrftoken");
  if (!token) {
    await fetch(`${API_BASE}/auth/csrf`, { credentials: "include" });
    token = readCookie("csrftoken");
  }
  return token ?? "";
}

async function errorMessage(resp: Response): Promise<string> {
  try {
    const body = await resp.json();
    if (typeof body?.detail === "string") return body.detail;
    if (Array.isArray(body?.detail)) {
      return body.detail.map((d: { msg?: string }) => d.msg ?? "Invalid value").join("; ");
    }
  } catch {
    /* non-JSON error body */
  }
  return resp.statusText || `Request failed (${resp.status})`;
}

export interface FetchOptions {
  method?: string;
  body?: unknown;
}

/** JSON fetch against the Django API with session cookies and CSRF handled. */
export async function apiFetch<T = unknown>(path: string, options: FetchOptions = {}): Promise<T> {
  const method = (options.method ?? "GET").toUpperCase();
  const headers = new Headers({ Accept: "application/json" });
  if (options.body !== undefined) headers.set("Content-Type", "application/json");
  if (UNSAFE.has(method)) headers.set("X-CSRFToken", await csrfToken());

  const resp = await fetch(`${API_BASE}${path}`, {
    method,
    headers,
    credentials: "include",
    body: options.body === undefined ? undefined : JSON.stringify(options.body),
  });
  if (!resp.ok) throw new ApiError(resp.status, await errorMessage(resp));
  if (resp.status === 204) return undefined as T;
  return (await resp.json()) as T;
}
