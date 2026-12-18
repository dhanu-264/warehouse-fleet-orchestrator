
import type { WarehouseMap } from "../types";

// Dev: Vite on :5173 talks to FastAPI on :8000 (CORS enabled). Prod: same origin.
const BASE: string =
  (import.meta.env.VITE_API_URL as string | undefined) ??
  (import.meta.env.DEV ? "http://localhost:8000" : "");

export const wsUrl = (): string => {
  if (BASE) return BASE.replace(/^http/, "ws") + "/ws/telemetry";
  const proto = window.location.protocol === "https:" ? "wss" : "ws";
  return `${proto}://${window.location.host}/ws/telemetry`;
};

export class ApiError extends Error {
  constructor(public status: number, message: string) {
    super(message);
  }
}

async function request<T>(path: string, method = "GET", body?: unknown): Promise<T> {
  const res = await fetch(BASE + path, {
    method,
    headers: body !== undefined ? { "Content-Type": "application/json" } : undefined,
    body: body !== undefined ? JSON.stringify(body) : undefined,
  });

  if (!res.ok) {
    let detail = res.statusText;
    try {
      const j = await res.json();
      detail = typeof j.detail === "string" ? j.detail : JSON.stringify(j.detail);
    } catch { /* non-JSON error body */ }
    throw new ApiError(res.status, detail);
  }

  return (await res.json()) as T;
}

export const api = {
  map: () => request<WarehouseMap>("/warehouse/map"),
  submitMission: (command: string) => request<unknown>("/missions", "POST", { command }),
  demoStart: (speed = 4) => request<unknown>("/demo/start", "POST", { speed }),
  demoStop: () => request<unknown>("/demo/stop", "POST"),
  start: (speed?: number) => request<unknown>("/simulation/start", "POST", speed ? { speed } : {}),
  stop: () => request<unknown>("/simulation/stop", "POST"),
  step: (ticks = 1) => request<unknown>("/simulation/step", "POST", { ticks }),
  reset: (mode?: "proposed" | "baseline", seed?: number) =>
    request<unknown>("/simulation/reset", "POST", { mode, seed }),
  obstacle: (x: number, y: number, action: "add" | "remove" = "add") =>
    request<unknown>("/simulation/obstacle", "POST", { x, y, action }),

  // Dynamically register a robot. Leave ID undefined to auto-generate one.
  addRobot: (id?: string) =>
    request<{ robot: unknown }>("/robots", "POST", { robot_id: id?.trim() || null }),

  disableRobot: (id: string) => request<unknown>(`/robots/${id}/disable`, "POST"),
  restoreRobot: (id: string) => request<unknown>(`/robots/${id}/restore`, "POST"),
};
