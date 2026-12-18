import { useState } from "react";
import { api } from "../services/api";
import type { Telemetry } from "../types";

interface Props {
  frame: Telemetry | null;
  connected: boolean;
  notify: (msg: string, kind?: "ok" | "err") => void;
}

const SPEEDS = [1, 2, 5, 10, 25];

export default function SimControls({ frame, connected, notify }: Props) {
  const [speed, setSpeed] = useState(5);
  const running = !!frame?.running;
  const demoActive = !!frame?.demo?.active;

  const act = async (fn: () => Promise<unknown>) => {
    try { await fn(); } catch (e) { notify((e as Error).message, "err"); }
  };

  return (
    <header className="topbar">
      <div className="brand">
        <span className="logo" aria-hidden>◈</span>
        <div>
          <h1>Fleet Orchestrator</h1>
          <span className="muted small">Autonomous multi-robot warehouse control</span>
        </div>
      </div>

      <div className="controls">
        <span className={`conn ${connected ? "up" : "down"}`}>{connected ? "live" : "offline"}</span>
        <span className="mono tick">t = {frame?.tick ?? 0}</span>

        {demoActive
          ? <button className="btn danger" onClick={() => act(api.demoStop)}>■ Stop demo</button>
          : <button className="btn demo" disabled={!connected} onClick={() => act(() => api.demoStart(Math.min(speed, 10)))}
                    title="Resets the simulation and runs a narrated scenario: mission, robot failure, obstacle, recovery">🎬 Live demo</button>}

        {running
          ? <button className="btn danger" onClick={() => act(api.stop)}>■ Stop</button>
          : <button className="btn primary" disabled={!connected} onClick={() => act(() => api.start(speed))}>▶ Start</button>}
        <button className="btn" disabled={running || !connected} onClick={() => act(() => api.step(1))}>Step</button>
        <button className="btn" disabled={running || !connected} onClick={() => act(() => api.step(25))}>+25</button>

        <label className="small muted">Speed
          <select value={speed} onChange={(e) => { const v = +e.target.value; setSpeed(v); if (running) void act(() => api.start(v)); }}>
            {SPEEDS.map((s) => <option key={s} value={s}>{s}×</option>)}
          </select>
        </label>

        <label className="small muted">System
          <select value={frame?.mode ?? "proposed"} disabled={!connected}
                  onChange={(e) => act(() => api.reset(e.target.value as "proposed" | "baseline"))}
                  title="Switching resets the simulation">
            <option value="proposed">Proposed (CNP + CBS)</option>
            <option value="baseline">Baseline (greedy + A*)</option>
          </select>
        </label>

        <button className="btn" disabled={!connected} onClick={() => act(() => api.reset())}>Reset</button>
      </div>
    </header>
  );
}
