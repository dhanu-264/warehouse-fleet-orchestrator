"""Execute a scripted scenario (JSON) against the orchestrator and report outcomes.

Event types: mission, obstacle, clear_obstacle, disable_robot, restore_robot.
"""
from __future__ import annotations

import json
from pathlib import Path

from ..config import Settings
from ..models.domain import TaskStatus
from ..services.orchestrator import FleetOrchestrator

SCENARIO_DIR = Path(__file__).resolve().parents[3] / "scenarios"


def load(name_or_path: str | Path) -> dict:
    p = Path(name_or_path)
    if not p.suffix:
        p = SCENARIO_DIR / f"{name_or_path}.json"
    return json.loads(p.read_text())


def run_scenario(spec: dict, mode: str = "proposed") -> dict:
    orch = FleetOrchestrator(Settings(seed=spec.get("seed", 42)), mode=mode, seed=spec.get("seed", 42))
    events = sorted(spec["events"], key=lambda e: e["tick"])
    applied: list[dict] = []
    for _ in range(spec.get("max_ticks", 600)):
        t = orch.engine.clock.tick
        while events and events[0]["tick"] <= t:
            ev = events.pop(0)
            kind = ev["type"]
            if kind == "mission":
                ok = bool(orch.submit_mission(ev["command"]))
            elif kind == "obstacle":
                ok = orch.inject_obstacle((ev["x"], ev["y"]))
            elif kind == "clear_obstacle":
                ok = orch.clear_obstacle((ev["x"], ev["y"]))
            elif kind == "disable_robot":
                ok = orch.disable_robot(ev["robot"])
            elif kind == "restore_robot":
                ok = orch.restore_robot(ev["robot"])
            else:
                raise ValueError(f"unknown event type {kind!r}")
            applied.append({"tick": t, "type": kind, "ok": ok})
        orch.tick()
        if not events and orch.all_done():
            break
    tasks = list(orch.tasks.values())
    done = sum(1 for x in tasks if x.status == TaskStatus.DONE)
    m = orch.metrics()
    return {
        "name": spec["name"], "mode": mode, "ticks": orch.engine.clock.tick,
        "tasks_total": len(tasks), "tasks_completed": done,
        "completion_rate": done / len(tasks) if tasks else 0.0,
        "collisions": m["collision_count"], "deadlocks": m["deadlock_count"],
        "avg_completion_time": m["avg_completion_time"], "events_applied": applied,
        "passed": _check(spec.get("expect", {}), done / len(tasks) if tasks else 0.0, m["collision_count"]),
    }


def _check(expect: dict, rate: float, collisions: int) -> bool:
    return rate >= expect.get("completion_rate", 0.0) and collisions <= expect.get("collisions", 10**9)


if __name__ == "__main__":      # python -m app.utils.scenario_runner scenarios/rush_hour.json [baseline]
    import sys

    res = run_scenario(load(sys.argv[1]), sys.argv[2] if len(sys.argv) > 2 else "proposed")
    print(json.dumps({k: v for k, v in res.items() if k != "events_applied"}, indent=2))
    sys.exit(0 if res["passed"] else 1)
