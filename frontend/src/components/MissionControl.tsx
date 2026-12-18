import { useState } from "react";
import { api } from "../services/api";
import type { Mission, Task } from "../types";

const EXAMPLES = [
  "Transport five urgent packages to Zone C. Robot 2 has only 15% battery. The central aisle is blocked.",
  "Move 4 packages to Zone A, then 3 packages to Zone D",
  "Send two 6 kg packages to Zone B, no rush",
];

interface Props {
  missions: Mission[];
  tasks: Task[];
  notify: (msg: string, kind?: "ok" | "err") => void;
}

export default function MissionControl({ missions, tasks, notify }: Props) {
  const [text, setText] = useState(EXAMPLES[0]);
  const [busy, setBusy] = useState(false);
  const byId = new Map(tasks.map((t) => [t.id, t]));

  const submit = async () => {
    if (!text.trim() || busy) return;
    setBusy(true);
    try {
      await api.submitMission(text.trim());
      notify("Mission submitted");
    } catch (e) {
      notify((e as Error).message, "err");
    } finally {
      setBusy(false);
    }
  };

  return (
    <section className="panel" aria-labelledby="mc-h">
      <h2 id="mc-h">Mission control</h2>
      <textarea
        value={text}
        onChange={(e) => setText(e.target.value)}
        rows={3}
        maxLength={1000}
        placeholder="Describe the mission in plain language…"
        aria-label="Mission command"
        onKeyDown={(e) => { if ((e.metaKey || e.ctrlKey) && e.key === "Enter") void submit(); }}
      />
      <div className="chips">
        {EXAMPLES.map((ex, i) => (
          <button key={i} className="chip" onClick={() => setText(ex)} title={ex}>Example {i + 1}</button>
        ))}
      </div>
      <button className="btn primary wide" onClick={submit} disabled={busy || !text.trim()}>
        {busy ? "Planning…" : "Submit mission"}
      </button>

      <div className="missions">
        {missions.length === 0 && <p className="muted">No missions yet.</p>}
        {[...missions].reverse().map((m) => {
          const ts = m.task_ids.map((id) => byId.get(id)).filter((t): t is Task => !!t);
          const done = ts.filter((t) => t.status === "DONE").length;
          const pct = ts.length ? Math.round((100 * done) / ts.length) : 0;
          return (
            <div className="mission" key={m.id}>
              <div className="row between">
                <strong>{m.id}</strong>
                <span className={`pill ${m.status.toLowerCase()}`}>{m.status}</span>
              </div>
              <p className="muted small">{m.summary}{m.source === "llm" ? " · LLM" : " · rule-based"}</p>
              <div className="bar" role="progressbar" aria-valuenow={pct} aria-valuemin={0} aria-valuemax={100}>
                <span style={{ width: `${pct}%` }} />
              </div>
              <div className="row between small muted"><span>{done}/{ts.length} tasks</span><span>{pct}%</span></div>
              <div className="tasks">
                {ts.map((t) => (
                  <span key={t.id} className={`task s-${t.status.toLowerCase()}`}
                        title={`${t.id} → zone ${t.zone ?? "?"} · ${t.weight} kg · ${t.status}${t.assigned_to ? " · " + t.assigned_to : ""}`}>
                    <i className={`prio p${t.priority}`}>P{t.priority}</i>{t.id.slice(1)}
                  </span>
                ))}
              </div>
            </div>
          );
        })}
      </div>
    </section>
  );
}
