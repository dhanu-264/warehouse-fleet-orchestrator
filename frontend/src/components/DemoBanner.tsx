import type { DemoState } from "../types";

/** Narration strip: tells the viewer what the scripted demo is doing right now. */
export default function DemoBanner({ demo }: { demo: DemoState | undefined }) {
  if (!demo || (!demo.active && !demo.finished) || !demo.message) return null;
  const total = demo.total;
  const done = demo.finished ? total : Math.max(0, demo.step + 1);
  return (
    <div className={`demo-banner ${demo.finished ? "done" : ""}`} role="status" aria-live="polite">
      <div className="demo-dots" aria-hidden>
        {Array.from({ length: total }, (_, i) => <i key={i} className={i < done ? "on" : ""} />)}
      </div>
      <div>
        <strong>{demo.finished ? "Demo complete" : "Live demo"}</strong>
        <p>{demo.message}</p>
      </div>
    </div>
  );
}
