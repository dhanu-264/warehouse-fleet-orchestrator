import { useEffect, useMemo, useRef, useState } from "react";
import type { AgentEvent } from "../types";

const FILTERS: { id: string; label: string; match: (e: AgentEvent) => boolean }[] = [
  { id: "all", label: "All", match: () => true },
  { id: "planner", label: "Planner", match: (e) => e.agent === "MissionPlanner" },
  { id: "bids", label: "Bidding", match: (e) => e.kind.startsWith("bid") || e.kind.startsWith("task_") || e.kind === "no_bids" },
  { id: "path", label: "Paths", match: (e) => e.agent === "PathPlanning" || e.agent === "TrafficSafety" },
  { id: "recovery", label: "Recovery", match: (e) => e.agent === "Recovery" || e.kind === "deadlock" },
];

const AGENT_CLASS: Record<string, string> = {
  MissionPlanner: "a-planner", TaskAllocation: "a-alloc", PathPlanning: "a-path",
  TrafficSafety: "a-traffic", Recovery: "a-recovery", Monitoring: "a-monitor", System: "a-system", Demo: "a-demo",
};

// bids are noisy: hide declined/placed bid lines unless the Bidding filter is chosen
const NOISE = new Set(["bid", "bid_declined", "move_vetoed", "task_announced"]);

export default function ActivityLog({ log }: { log: AgentEvent[] }) {
  const [filter, setFilter] = useState("all");
  const [pinned, setPinned] = useState(true);
  const boxRef = useRef<HTMLDivElement>(null);

  const rows = useMemo(() => {
    const f = FILTERS.find((x) => x.id === filter)!;
    return log.filter((e) => f.match(e) && (filter !== "all" || !NOISE.has(e.kind))).slice(-200);
  }, [log, filter]);

  useEffect(() => {
    const el = boxRef.current;
    if (el && pinned) el.scrollTop = el.scrollHeight;
  }, [rows, pinned]);

  return (
    <section className="panel log-panel" aria-labelledby="al-h">
      <div className="row between">
        <h2 id="al-h">Agent activity</h2>
        <label className="small muted"><input type="checkbox" checked={pinned} onChange={(e) => setPinned(e.target.checked)} /> follow</label>
      </div>
      <div className="chips">
        {FILTERS.map((f) => (
          <button key={f.id} className={`chip ${filter === f.id ? "on" : ""}`} onClick={() => setFilter(f.id)}>{f.label}</button>
        ))}
      </div>
      <div className="log" ref={boxRef} role="log" aria-live="off">
        {rows.length === 0 && <p className="muted">Waiting for agent activity…</p>}
        {rows.map((e, i) => (
          <div className="logline" key={`${e.tick}-${i}-${e.kind}`}>
            <span className="t mono">{String(e.tick).padStart(4, "0")}</span>
            <span className={`ag ${AGENT_CLASS[e.agent.split(":")[0]] ?? "a-robot"}`}>{e.agent}</span>
            <span className="msg">{e.message}</span>
          </div>
        ))}
      </div>
    </section>
  );
}
