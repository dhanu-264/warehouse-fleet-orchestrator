import type { Metrics } from "../types";

function Tile({ label, value, unit, tone }: { label: string; value: string | number; unit?: string; tone?: "bad" | "good" }) {
  return (
    <div className={`tile ${tone ?? ""}`}>
      <span className="tl">{label}</span>
      <span className="tv mono">{value}<small>{unit}</small></span>
    </div>
  );
}

export default function MetricsPanel({ m }: { m: Metrics | null }) {
  if (!m) return <section className="panel"><h2>Performance</h2><p className="muted">No data yet.</p></section>;
  const util = Object.entries(m.robot_utilization);
  return (
    <section className="panel" aria-labelledby="pm-h">
      <div className="row between">
        <h2 id="pm-h">Performance</h2>
        <span className="pill mode">{m.mode}</span>
      </div>
      <div className="tiles">
        <Tile label="Completed" value={m.tasks_completed} tone={m.tasks_completed ? "good" : undefined} />
        <Tile label="Pending" value={m.tasks_pending} />
        <Tile label="Avg completion" value={m.avg_completion_time.toFixed(1)} unit=" ticks" />
        <Tile label="Fleet utilization" value={(m.fleet_utilization * 100).toFixed(0)} unit="%" />
        <Tile label="Collisions" value={m.collision_count} tone={m.collision_count ? "bad" : "good"} />
        <Tile label="Deadlocks" value={m.deadlock_count} tone={m.deadlock_count ? "bad" : undefined} />
        <Tile label="Replan latency" value={m.replanning_latency_ms.toFixed(1)} unit=" ms" />
        <Tile label="Recovery time" value={m.failure_recovery_time.toFixed(1)} unit=" ticks" />
      </div>
      <div className="util">
        <span className="tl">Utilization by robot</span>
        {util.map(([id, u]) => (
          <div className="urow" key={id}>
            <span className="mono small">{id}</span>
            <div className="bar thin"><span style={{ width: `${Math.round(u * 100)}%` }} /></div>
            <span className="mono small muted">{Math.round(u * 100)}%</span>
          </div>
        ))}
      </div>
      <p className="muted small">
        Throughput {m.throughput_per_100_ticks.toFixed(2)} tasks/100 ticks · {m.blocked_move_attempts} blocked moves ·
        {" "}{m.auctions} auctions ({m.reauctions} re-auctions)
      </p>
    </section>
  );
}
