
import { useCallback, useEffect, useRef, useState } from "react";
import ActivityLog from "../components/ActivityLog";
import Commentary from "../components/Commentary";
import DemoBanner from "../components/DemoBanner";
import FaultInjection from "../components/FaultInjection";
import MetricsPanel from "../components/MetricsPanel";
import MissionControl from "../components/MissionControl";
import RobotPanel from "../components/RobotPanel";
import SimControls from "../components/SimControls";
import WarehouseMapView, { STATUS_COLOR } from "../components/WarehouseMap";
import { useTelemetry } from "../hooks/useTelemetry";
import { api } from "../services/api";
import type { Cell, WarehouseMap } from "../types";

export default function Dashboard() {
  const { frame, log, connected } = useTelemetry();

  const [map, setMap] = useState<WarehouseMap | null>(null);
  const [selected, setSelected] = useState<string | null>(null);
  const [placing, setPlacing] = useState(false);
  const [toast, setToast] = useState<{
    msg: string;
    kind: "ok" | "err";
  } | null>(null);

  const timer = useRef<number>();
  const autoDemo = useRef(
    new URLSearchParams(window.location.search).has("demo")
  );
  const lastEvents = useRef<unknown>(null);

  const notify = useCallback(
    (msg: string, kind: "ok" | "err" = "ok") => {
      setToast({ msg, kind });
      window.clearTimeout(timer.current);
      timer.current = window.setTimeout(() => setToast(null), 3200);
    },
    []
  );

  // Static map is fetched once per (re)connect.
  useEffect(() => {
    if (!connected) return;

    api
      .map()
      .then(setMap)
      .catch(() => notify("Could not load warehouse map", "err"));
  }, [connected, notify]);

  // ?demo=1 starts the narrated demo as soon as the backend is reachable.
  useEffect(() => {
    if (connected && autoDemo.current) {
      autoDemo.current = false;
      api.demoStart().catch(() => notify("Could not start the demo", "err"));
    }
  }, [connected, notify]);

  // Pop a toast for important events.
  useEffect(() => {
    if (!frame || frame.events === lastEvents.current) return;

    const first = lastEvents.current === null;
    lastEvents.current = frame.events;

    if (first) return;

    for (const e of frame.events) {
      const d = e.data as Record<string, unknown>;

      if (e.kind === "fault_robot") {
        notify(
          `${d.robot} failed — Recovery is re-auctioning its tasks`,
          "err"
        );
      } else if (e.kind === "deadlock") {
        notify("Deadlock detected — replanning", "err");
      } else if (e.kind === "mission_completed") {
        notify(`Mission ${d.mission} completed ✔`);
      } else if (e.kind === "robot_restored") {
        notify(`${d.robot} restored`);
      }
    }
  }, [frame, notify]);

  const placeObstacle = async (c: Cell) => {
    try {
      await api.obstacle(c[0], c[1], "add");
      notify(`Obstacle at (${c[0]}, ${c[1]})`);
    } catch (e) {
      notify((e as Error).message, "err");
    }
  };

  const robots = frame?.robots ?? [];

  return (
    <div className="app">
      <SimControls
        frame={frame}
        connected={connected}
        notify={notify}
      />

      {!connected && (
        <div className="banner">
          Backend not reachable — start it with{" "}
          <code>uvicorn app.main:app</code> (retrying…)
        </div>
      )}

      <main className="grid">
        <div className="col-map">
          <DemoBanner demo={frame?.demo} />

          <section
            className="panel map-panel"
            aria-label="Warehouse map"
          >
            <div className="row between">
              <h2>Warehouse floor</h2>

              <div className="legend small muted">
                {(
                  [
                    "MOVING",
                    "PICKING",
                    "DELIVERING",
                    "CHARGING",
                    "FAILED",
                  ] as const
                ).map((s) => (
                  <span key={s}>
                    <i style={{ background: STATUS_COLOR[s] }} />
                    {s.toLowerCase()}
                  </span>
                ))}
              </div>
            </div>

            <WarehouseMapView
              map={map}
              frame={frame}
              selected={selected}
              onSelectRobot={setSelected}
              placing={placing}
              onPlaceObstacle={placeObstacle}
            />
          </section>

          <MetricsPanel m={frame?.metrics ?? null} />
        </div>

        <div className="col-side">
          <MissionControl
            missions={frame?.missions ?? []}
            tasks={frame?.tasks ?? []}
            notify={notify}
          />

          {/* Updated: notify enables Add Robot success/error messages. */}
          <RobotPanel
            robots={robots}
            selected={selected}
            onSelect={setSelected}
            notify={notify}
          />

          <FaultInjection
            robots={robots}
            placing={placing}
            setPlacing={setPlacing}
            notify={notify}
          />
        </div>

        <div className="col-log">
          <Commentary log={log} />
          <ActivityLog log={log} />
        </div>
      </main>

      {toast && (
        <div className={`toast ${toast.kind}`} role="status">
          {toast.msg}
        </div>
      )}
    </div>
  );
}
