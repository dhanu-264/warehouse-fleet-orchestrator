
import { useState } from "react";
import type { Robot } from "../types";
import { STATUS_COLOR } from "./WarehouseMap";
import { api } from "../services/api";

interface Props {
  robots: Robot[];
  selected: string | null;
  onSelect: (id: string | null) => void;
  notify?: (message: string, kind?: "ok" | "err") => void;
}

export default function RobotPanel({
  robots,
  selected,
  onSelect,
  notify,
}: Props) {
  const [robotId, setRobotId] = useState("");
  const [adding, setAdding] = useState(false);

  async function handleAddRobot(e: React.FormEvent<HTMLFormElement>) {
    e.preventDefault();
    if (adding) return;

    setAdding(true);
    try {
      const result = await api.addRobot(robotId.trim() || undefined);
      const newRobot = result.robot as Robot;

      setRobotId("");
      onSelect(newRobot.id);
      notify?.(`Robot ${newRobot.id} added successfully`, "ok");
    } catch (error) {
      notify?.(
        error instanceof Error ? error.message : "Could not add robot",
        "err"
      );
    } finally {
      setAdding(false);
    }
  }

  return (
    <section className="panel" aria-labelledby="rp-h">
      <div className="row between">
        <h2 id="rp-h">Robot monitoring</h2>
        <span className="small muted">{robots.length} robots</span>
      </div>

      <form className="row" onSubmit={handleAddRobot}>
        <input
          type="text"
          value={robotId}
          onChange={(e) => setRobotId(e.target.value)}
          placeholder="Robot ID (optional)"
          maxLength={12}
          aria-label="New robot ID"
          disabled={adding}
        />
        <button type="submit" disabled={adding}>
          {adding ? "Adding..." : "+ Add Robot"}
        </button>
      </form>

      <div className="robots">
        {robots.map((r) => {
          const color = STATUS_COLOR[r.status];
          const low = r.battery < 20;

          return (
            <button
              key={r.id}
              className={`robot ${selected === r.id ? "sel" : ""}`}
              onClick={() => onSelect(selected === r.id ? null : r.id)}
              style={{ ["--c" as string]: color }}
            >
              <div className="row between">
                <strong className="mono">{r.id}</strong>
                <span className="status" style={{ color }}>
                  {r.status}
                </span>
              </div>

              <div className="row between small mono muted">
                <span>
                  ({r.position[0]}, {r.position[1]})
                </span>
                <span>
                  {r.current_task ?? "—"}
                  {r.queue.length > 1 ? ` +${r.queue.length - 1}` : ""}
                </span>
              </div>

              <div className="meter" title={`Battery ${r.battery.toFixed(1)}%`}>
                <span
                  className={low ? "low" : r.battery < 50 ? "mid" : ""}
                  style={{ width: `${r.battery}%` }}
                />
                <em>{r.battery.toFixed(0)}%</em>
              </div>

              <div
                className="meter payload"
                title={`Payload ${r.payload}/${r.payload_capacity} kg`}
              >
                <span
                  style={{
                    width: `${Math.round(r.payload_utilization * 100)}%`,
                  }}
                />
                <em>
                  {r.payload.toFixed(1)}/{r.payload_capacity} kg
                </em>
              </div>
            </button>
          );
        })}
      </div>
    </section>
  );
}
