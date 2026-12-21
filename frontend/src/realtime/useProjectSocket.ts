import { useQueryClient } from "@tanstack/react-query";
import { useEffect, useState } from "react";

import { studioKeys } from "../api/studio";

export type SocketState = "connecting" | "open" | "closed";

const MAX_BACKOFF_MS = 30_000;

export function projectSocketUrl(projectId: number, loc: Location = window.location): string {
  const scheme = loc.protocol === "https:" ? "wss" : "ws";
  return `${scheme}://${loc.host}/ws/projects/${projectId}/`;
}

/**
 * Live project events. Messages are hints only: every message and every (re)connect simply
 * invalidates the studio queries, so missed or out-of-order events can never leave stale state.
 * A refused socket (4403: not yours / logged out) is not retried.
 */
export function useProjectSocket(projectId: number): SocketState {
  const qc = useQueryClient();
  const [state, setState] = useState<SocketState>("connecting");

  useEffect(() => {
    let socket: WebSocket | null = null;
    let timer: ReturnType<typeof setTimeout> | undefined;
    let attempt = 0;
    let stopped = false;
    const refresh = () => {
      void qc.invalidateQueries({ queryKey: studioKeys.all(projectId) });
    };

    const connect = () => {
      setState("connecting");
      socket = new WebSocket(projectSocketUrl(projectId));
      socket.onopen = () => {
        attempt = 0;
        setState("open");
        refresh(); // catch up on anything missed while disconnected
      };
      socket.onmessage = () => refresh();
      socket.onclose = (event) => {
        setState("closed");
        if (stopped || event.code === 4403) return;
        const delay = Math.min(MAX_BACKOFF_MS, 1_000 * 2 ** attempt++);
        timer = setTimeout(connect, delay);
      };
    };

    connect();
    return () => {
      stopped = true;
      clearTimeout(timer);
      socket?.close();
    };
  }, [projectId, qc]);

  return state;
}
