import { useMemo } from "react";
import type { AgentEvent } from "../types";

interface Line { key: string; tick: number; icon: string; text: string; tone: "info" | "good" | "warn" | "bad" }

const num = (v: unknown, d = 0) => (typeof v === "number" ? v.toFixed(d) : String(v ?? ""));

/** Turns raw agent events into short plain-English commentary; returns null for noise. */
export function narrate(e: AgentEvent): Omit<Line, "key" | "tick"> | null {
  const d = e.data as Record<string, unknown>;
  switch (e.kind) {
    case "mission_planned":
      return { icon: "🧠", tone: "info", text: `Planner created ${d.n_tasks} task(s) from your command (${d.source === "llm" ? "LLM" : "rule-based"}).` };
    case "constraint_applied":
      return { icon: "🔋", tone: "warn", text: `${d.robot} reported at ${d.battery}% battery.` };
    case "fault_obstacle":
      return { icon: "🚧", tone: "warn", text: `Obstacle placed at (${(d.position as number[]).join(", ")}).` };
    case "task_assigned":
      return { icon: "🤝", tone: "info", text: `${d.robot} won ${d.task}${d.n_bids ? ` — ${d.n_bids} bids, cost ${num(d.cost, 0)}` : " (nearest robot)"}.` };
    case "picked_up":
      return { icon: "📦", tone: "info", text: `${d.robot} picked up ${d.task}.` };
    case "task_completed":
      return { icon: "✅", tone: "good", text: `${d.robot} delivered ${d.task}.` };
    case "route_blocked":
      return { icon: "🔀", tone: "warn", text: `${d.robot}'s route is blocked — replanning.` };
    case "fault_robot":
      return { icon: "⚠️", tone: "bad", text: `${d.robot} has failed.` };
    case "robot_failure_handled":
      return { icon: "♻️", tone: "warn", text: `Recovery returned ${(d.tasks as string[]).join(", ") || "no tasks"} to the pool for re-auction.` };
    case "robot_restored":
      return { icon: "🛠️", tone: "good", text: `${d.robot} is back in service.` };
    case "obstacle_cleared":
      return { icon: "🧹", tone: "good", text: `Obstacle at (${(d.position as number[]).join(", ")}) cleared.` };
    case "low_battery":
      return { icon: "🔌", tone: "warn", text: `${d.robot} is low (${num(d.battery, 0)}%) — sent to charge.` };
    case "deadlock":
      return { icon: "🚦", tone: "bad", text: `Deadlock among ${(d.robots as string[]).join(", ")} — replanning together.` };
    case "no_bids":
      return { icon: "⏳", tone: "warn", text: `No robot can take ${d.task} right now; retrying.` };
    case "mission_completed":
      return { icon: "🏁", tone: "good", text: `Mission ${d.mission} completed.` };
    case "demo_step":
      return { icon: "🎬", tone: "info", text: e.message };
    default:
      return null;
  }
}

export default function Commentary({ log }: { log: AgentEvent[] }) {
  const lines = useMemo(() => {
    const out: Line[] = [];
    log.forEach((e, i) => {
      const n = narrate(e);
      if (n) out.push({ key: `${e.tick}-${i}-${e.kind}`, tick: e.tick, ...n });
    });
    return out.slice(-14).reverse();
  }, [log]);

  return (
    <section className="panel" aria-labelledby="cm-h">
      <h2 id="cm-h">Live commentary</h2>
      {lines.length === 0 && <p className="muted small">Press “Live demo” (or submit a mission and start) to see what the fleet is doing.</p>}
      <ul className="commentary" aria-live="polite">
        {lines.map((l, i) => (
          <li key={l.key} className={`c-${l.tone} ${i === 0 ? "fresh" : ""}`}>
            <span className="ci" aria-hidden>{l.icon}</span>
            <span className="ct mono">{String(l.tick).padStart(3, "0")}</span>
            <span>{l.text}</span>
          </li>
        ))}
      </ul>
    </section>
  );
}
