import { ApiError, apiFetch } from "./client";

function jsonResponse(status: number, body?: unknown): Response {
  return new Response(body === undefined ? null : JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

describe("apiFetch", () => {
  beforeEach(() => {
    document.cookie = "csrftoken=; expires=Thu, 01 Jan 1970 00:00:00 GMT; path=/";
  });

  it("sends JSON with the CSRF cookie echoed in X-CSRFToken on unsafe methods", async () => {
    document.cookie = "csrftoken=tok123; path=/";
    const fetchMock = vi.spyOn(globalThis, "fetch").mockResolvedValue(jsonResponse(201, { id: 1 }));

    const result = await apiFetch("/projects", { method: "POST", body: { name: "P1" } });

    expect(result).toEqual({ id: 1 });
    const [url, init] = fetchMock.mock.calls[0];
    expect(url).toBe("/api/v1/projects");
    expect(init?.credentials).toBe("include");
    expect(new Headers(init?.headers).get("X-CSRFToken")).toBe("tok123");
    expect(new Headers(init?.headers).get("Content-Type")).toBe("application/json");
    expect(init?.body).toBe(JSON.stringify({ name: "P1" }));
  });

  it("fetches a CSRF cookie first when none is present", async () => {
    const fetchMock = vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
      if (String(input).endsWith("/auth/csrf")) {
        document.cookie = "csrftoken=fresh; path=/";
        return new Response(null, { status: 204 });
      }
      return jsonResponse(200, { ok: true });
    });

    await apiFetch("/auth/login", { method: "POST", body: {} });

    expect(fetchMock.mock.calls.map((c) => String(c[0]))).toEqual([
      "/api/v1/auth/csrf",
      "/api/v1/auth/login",
    ]);
    expect(new Headers(fetchMock.mock.calls[1][1]?.headers).get("X-CSRFToken")).toBe("fresh");
  });

  it("does not send a CSRF header on GET", async () => {
    const fetchMock = vi.spyOn(globalThis, "fetch").mockResolvedValue(jsonResponse(200, []));

    await apiFetch("/projects");

    expect(fetchMock).toHaveBeenCalledTimes(1);
    expect(new Headers(fetchMock.mock.calls[0][1]?.headers).has("X-CSRFToken")).toBe(false);
  });

  it("throws ApiError carrying status and the API's detail message", async () => {
    vi.spyOn(globalThis, "fetch").mockResolvedValue(jsonResponse(400, { detail: "Nope." }));

    const error = (await apiFetch("/projects").catch((e: unknown) => e)) as ApiError;

    expect(error).toBeInstanceOf(ApiError);
    expect(error.status).toBe(400);
    expect(error.message).toBe("Nope.");
  });

  it("returns undefined for 204 No Content", async () => {
    document.cookie = "csrftoken=t; path=/";
    vi.spyOn(globalThis, "fetch").mockResolvedValue(new Response(null, { status: 204 }));

    await expect(apiFetch("/auth/logout", { method: "POST" })).resolves.toBeUndefined();
  });
});
