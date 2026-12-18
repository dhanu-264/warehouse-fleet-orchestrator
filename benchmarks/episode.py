"""One benchmark episode: identical seeded scenario for either system.

Everything random (tasks, arrivals, batteries, faults) is drawn from a single
``random.Random(seed)`` *before* the system runs, so baseline and proposed face
exactly the same world. Nothing here depends on which system is being tested.
"""
from __future__ import annotations

import random
import statistics
import sys
from dataclasses import dataclass, field
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))

from app.config import Settings  # noqa: E402
from app.models.domain import TaskStatus  # noqa: E402
from app.services.orchestrator import FleetOrchestrator  # noqa: E402
from app.simulation.types import CellType  # noqa: E402

NUM_TASKS = 18
MAX_TICKS = 700


@dataclass
class Scenario:
    name: str
    random_battery: bool
    obstacles: bool
    robot_failure: bool
    description: str


SCENARIOS = {
    "nominal": Scenario("nominal", False, False, False,
                        "Full batteries, no obstacles, no failures: pure coordination efficiency."),
    "stress": Scenario("stress", True, True, True,
                       "Initial battery ~U(20,100)%, 0-3 obstacles injected mid-run, 50% chance one robot "
                       "fails permanently mid-run."),
}


@dataclass
class Plan:
    task_specs: list[tuple[int, dict]] = field(default_factory=list)   # (arrival tick, spec)
    batteries: dict[str, float] = field(default_factory=dict)
    obstacle_events: list[tuple[int, tuple[int, int]]] = field(default_factory=list)
    failure: tuple[int, str] | None = None


def build_plan(seed: int, sc: Scenario, orch_probe: FleetOrchestrator) -> Plan:
    rng = random.Random(seed)
    plan = Plan()
    for i in range(NUM_TASKS):
        arrival = 0 if i < 8 else rng.randint(1, 80)
        plan.task_specs.append((arrival, {
            "zone": rng.choice("ABCD"),
            "weight": round(rng.uniform(1.0, 6.0), 1),
            "priority": rng.randint(1, 5),
        }))
    plan.task_specs.sort(key=lambda x: x[0])
    for rid in orch_probe.engine.robots:
        plan.batteries[rid] = round(rng.uniform(20.0, 100.0), 1) if sc.random_battery else 100.0
    wh = orch_probe.engine.warehouse
    if sc.obstacles:
        floor = [p for p, c in wh.cells.items() if c == CellType.FLOOR and 2 <= p[1] <= 17]
        floor.sort()
        for _ in range(rng.randint(0, 3)):
            cell = rng.choice(floor)
            wh.dynamic_obstacles.add(cell)
            ok = _stations_connected(wh)
            wh.dynamic_obstacles.discard(cell)
            if ok:      # never generate an obstacle that walls off a station
                plan.obstacle_events.append((rng.randint(10, 120), cell))
    if sc.robot_failure and rng.random() < 0.5:
        plan.failure = (rng.randint(20, 150), f"R{rng.randint(1, 6):02d}")
    return plan


def _stations_connected(wh) -> bool:
    reach = wh.reachable(wh.chargers[0])
    return all(p in reach for p in wh.chargers + wh.pickups + wh.deliveries)


def run_episode(seed: int, mode: str, sc: Scenario, components: dict | None = None, label: str | None = None) -> dict:
    cfg = Settings(seed=seed)
    orch = FleetOrchestrator(cfg, mode=mode, seed=seed, components=components)
    plan = build_plan(seed, sc, FleetOrchestrator(cfg, mode=mode, seed=seed))
    for rid, b in plan.batteries.items():
        orch.engine.robots[rid].battery = b

    pending_specs = list(plan.task_specs)
    pending_obs = sorted(plan.obstacle_events)
    failure = plan.failure
    failed_robot_tasks: set[str] = set()

    ticks = 0
    for _ in range(MAX_TICKS):
        t = orch.engine.clock.tick
        while pending_specs and pending_specs[0][0] <= t:
            orch.create_task(**pending_specs.pop(0)[1])
        while pending_obs and pending_obs[0][0] <= t:
            orch.inject_obstacle(pending_obs.pop(0)[1])
        if failure and failure[0] <= t:
            rid = failure[1]
            failed_robot_tasks = {x.id for x in orch.robots[rid].queue}
            orch.disable_robot(rid)
            failure = None
        orch.tick()
        ticks += 1
        if not pending_specs and orch.all_done():
            break

    tasks = list(orch.tasks.values())
    done = [x for x in tasks if x.status == TaskStatus.DONE]
    durations = [x.completed_tick - x.created_tick for x in done]
    m = orch.metrics()
    n_robots = len(orch.engine.robots)
    prio_hi = [x.completed_tick - x.created_tick for x in done if x.priority >= 4]
    return {
        "seed": seed, "mode": label or mode, "scenario": sc.name,
        "tasks_total": len(tasks),
        "tasks_completed": len(done),
        "completion_rate": len(done) / max(1, len(tasks)),
        "avg_completion_time": statistics.fmean(durations) if durations else None,
        "avg_completion_time_high_priority": statistics.fmean(prio_hi) if prio_hi else None,
        "makespan": ticks,
        "throughput_per_100_ticks": 100.0 * len(done) / max(1, ticks),
        "collision_count": m["collision_count"],
        "deadlock_count": m["deadlock_count"],
        "blocked_move_attempts": m["blocked_move_attempts"],
        "fleet_utilization": m["fleet_utilization"],
        "idle_fraction": sum(r.idle_ticks for r in orch.engine.robots.values()) / (n_robots * max(1, ticks)),
        "replanning_latency_ms": m["replanning_latency_ms"] if m["replans"] else None,
        "replans": m["replans"],
        "failure_injected": plan.failure is not None,
        "orphaned_tasks_completed": (
            sum(1 for tid in failed_robot_tasks if orch.tasks[tid].status == TaskStatus.DONE) /
            len(failed_robot_tasks)) if failed_robot_tasks else None,
        "failure_recovery_time": (statistics.fmean(orch.recovery.recovery_times)
                                  if orch.recovery.recovery_times else None),
        "battery_stranded_robots": sum(
            1 for r in orch.engine.robots.values()
            if r.battery < orch.cfg.battery_move_cost and r.status.value != "CHARGING"),
    }
