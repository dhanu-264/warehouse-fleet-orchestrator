import { useState } from "react";
import { api } from "../services/api";
import type { Robot } from "../types";

interface Props {
  robots: Robot[];
  placing: boolean;
  setPlacing: (v: boolean) => void;
  notify: (msg: string, kind?: "ok" | "err") => void;
}

export default function FaultInjection({ robots, placing, setPlacing, notify }: Props) {
  const [robot, setRobot] = useState("R01");
  const [x, setX] = useState(9);
  const [y, setY] = useState(9);

  const run = async (label: string, fn: () => Promise<unknown>) => {
    try {
      await fn();
      notify(label);
    } catch (e) {
      notify((e as Error).message, "err");
    }
  };
  const failed = robots.find((r) => r.id === robot)?.status === "FAILED";

  return (
    <section className="panel" aria-labelledby="fi-h">
      <h2 id="fi-h">Fault injection</h2>
      <div className="fault-grid">
        <label className="small muted">X<input type="number" min={0} max={19} value={x} onChange={(e) => setX(+e.target.value)} /></label>
        <label className="small muted">Y<input type="number" min={0} max={19} value={y} onChange={(e) => setY(+e.target.value)} /></label>
        <button className="btn warn" onClick={() => run(`Obstacle at (${x}, ${y})`, () => api.obstacle(x, y, "add"))}>Add obstacle</button>
        <button className="btn" onClick={() => run(`Cleared (${x}, ${y})`, () => api.obstacle(x, y, "remove"))}>Clear</button>
      </div>
      <button className={`btn wide ${placing ? "primary" : ""}`} onClick={() => setPlacing(!placing)}>
        {placing ? "Click a cell on the map… (tap to cancel)" : "Place obstacle on map"}
      </button>
      <hr />
      <div className="fault-grid robots-row">
        <select value={robot} onChange={(e) => setRobot(e.target.value)} aria-label="Robot">
          {robots.map((r) => <option key={r.id} value={r.id}>{r.id} — {r.status}</option>)}
        </select>
        <button className="btn danger" disabled={failed} onClick={() => run(`${robot} disabled`, () => api.disableRobot(robot))}>Disable</button>
        <button className="btn ok" disabled={!failed} onClick={() => run(`${robot} restored`, () => api.restoreRobot(robot))}>Restore</button>
      </div>
    </section>
  );
}
