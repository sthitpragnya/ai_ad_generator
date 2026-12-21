import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render } from "@testing-library/react";
import type { ReactElement } from "react";

type Route = [method: string, path: string, body: unknown, status?: number];

/** fetch mock: routes match on method + exact path (query string ignored). Records calls. */
export function mockApi(routes: Route[]) {
  document.cookie = "csrftoken=t; path=/";
  return vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
    const url = new URL(String(input), "http://localhost");
    const method = (init?.method ?? "GET").toUpperCase();
    const path = url.pathname.replace(/^\/api\/v1/, "");
    const hit = routes.find(([m, p]) => m === method && p === path);
    if (!hit) return new Response(JSON.stringify({ detail: `no mock for ${method} ${path}` }), { status: 404 });
    const [, , body, status = 200] = hit;
    return new Response(JSON.stringify(body), { status });
  });
}

export function renderWithQuery(ui: ReactElement) {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(<QueryClientProvider client={qc}>{ui}</QueryClientProvider>);
}

export function sentBody(fetchMock: ReturnType<typeof mockApi>, method: string, path: string) {
  const call = fetchMock.mock.calls.find(
    ([input, init]) => (init?.method ?? "GET") === method && String(input).endsWith(path),
  );
  return call ? JSON.parse(String(call[1]?.body ?? "null")) : undefined;
}
