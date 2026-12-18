import { useEffect, useRef, useState } from "react";
import { wsUrl } from "../services/api";
import type { AgentEvent, Telemetry } from "../types";

const MAX_LOG = 400;

export interface TelemetryState {
  frame: Telemetry | null;
  log: AgentEvent[];
  connected: boolean;
}

/** Subscribes to /ws/telemetry with automatic reconnect. */
export function useTelemetry(): TelemetryState {
  const [frame, setFrame] = useState<Telemetry | null>(null);
  const [log, setLog] = useState<AgentEvent[]>([]);
  const [connected, setConnected] = useState(false);
  const lastTick = useRef(-1);
  const firstFrame = useRef(true);

  useEffect(() => {
    let ws: WebSocket | null = null;
    let retry: number | undefined;
    let closed = false;

    const connect = () => {
      ws = new WebSocket(wsUrl());
      ws.onopen = () => {
        setConnected(true);
        firstFrame.current = true; // first frame after (re)connect carries history
      };
      ws.onmessage = (msg) => {
        let f: Telemetry;
        try {
          f = JSON.parse(msg.data as string) as Telemetry;
        } catch {
          return;
        }
        if (f.type !== "telemetry") return;
        const reset = f.tick < lastTick.current;
        lastTick.current = f.tick;
        setFrame(f);
        setLog((prev) => {
          if (firstFrame.current || reset) return f.events.slice(-MAX_LOG);
          return f.events.length ? [...prev, ...f.events].slice(-MAX_LOG) : prev;
        });
        firstFrame.current = false;
      };
      ws.onclose = () => {
        setConnected(false);
        if (!closed) retry = window.setTimeout(connect, 1500);
      };
      ws.onerror = () => ws?.close();
    };

    connect();
    return () => {
      closed = true;
      window.clearTimeout(retry);
      ws?.close();
    };
  }, []);

  return { frame, log, connected };
}
