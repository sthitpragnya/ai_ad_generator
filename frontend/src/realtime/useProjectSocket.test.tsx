import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, renderHook } from "@testing-library/react";
import type { ReactNode } from "react";

import { projectSocketUrl, useProjectSocket } from "./useProjectSocket";

class FakeSocket {
  static instances: FakeSocket[] = [];
  onopen: (() => void) | null = null;
  onmessage: ((e: { data: string }) => void) | null = null;
  onclose: ((e: { code: number }) => void) | null = null;
  closed = false;
  constructor(public url: string) {
    FakeSocket.instances.push(this);
  }
  close() {
    this.closed = true;
  }
}

function setup() {
  FakeSocket.instances = [];
  vi.stubGlobal("WebSocket", FakeSocket);
  const qc = new QueryClient();
  const invalidate = vi.spyOn(qc, "invalidateQueries").mockResolvedValue();
  const wrapper = ({ children }: { children: ReactNode }) => (
    <QueryClientProvider client={qc}>{children}</QueryClientProvider>
  );
  const hook = renderHook(() => useProjectSocket(7), { wrapper });
  return { hook, invalidate, socket: () => FakeSocket.instances.at(-1)! };
}

afterEach(() => {
  vi.useRealTimers();
  vi.unstubAllGlobals();
});

it("builds a ws:// URL on the page's host (wss:// under https)", () => {
  expect(projectSocketUrl(7, { protocol: "http:", host: "localhost:5173" } as Location)).toBe(
    "ws://localhost:5173/ws/projects/7/",
  );
  expect(projectSocketUrl(7, { protocol: "https:", host: "app.example" } as Location)).toBe(
    "wss://app.example/ws/projects/7/",
  );
});

it("refetches studio queries when it connects and on every message", () => {
  const { hook, invalidate, socket } = setup();
  expect(hook.result.current).toBe("connecting");

  act(() => {
    socket().onopen!();
  });
  expect(hook.result.current).toBe("open");
  expect(invalidate).toHaveBeenCalledWith({ queryKey: ["studio", 7] });

  act(() => {
    socket().onmessage!({ data: JSON.stringify({ type: "job.updated", job_id: 1 }) });
  });
  expect(invalidate).toHaveBeenCalledTimes(2);
});

it("reconnects with backoff after an unexpected close and refetches on reconnect", () => {
  const { hook, invalidate, socket } = setup();
  vi.useFakeTimers(); // after mount
  act(() => {
    socket().onopen!();
  });
  invalidate.mockClear();

  act(() => {
    socket().onclose!({ code: 1006 });
  });
  expect(hook.result.current).toBe("closed");
  expect(FakeSocket.instances).toHaveLength(1);

  act(() => vi.advanceTimersByTime(1_000));
  expect(FakeSocket.instances).toHaveLength(2);
  act(() => {
    socket().onopen!();
  });
  expect(invalidate).toHaveBeenCalledTimes(1);
});

it("does not retry a refused socket (4403) and closes on unmount", () => {
  const { hook, socket } = setup();
  vi.useFakeTimers();

  act(() => {
    socket().onclose!({ code: 4403 });
  });
  act(() => vi.advanceTimersByTime(60_000));
  expect(FakeSocket.instances).toHaveLength(1);

  hook.unmount();
  expect(socket().closed).toBe(true);
});
