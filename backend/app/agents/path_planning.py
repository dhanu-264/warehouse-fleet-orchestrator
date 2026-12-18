"""Agent 4 - Path Planning Agent.

Wraps the classical planners behind one interface:
  * mode="cbs":   joint conflict-free plans for every robot that needs one
  * mode="astar": independent A* per robot (the baseline)

Robots that are standing still (no goal / already at goal) are included as
fixed obstacles-in-time (start == goal) so CBS never routes through them.
"""
from __future__ import annotations

import time

from ..config import Settings
from ..planning.astar import PlanningTimeout, astar
from ..planning.cbs import cbs_plan
from ..services.event_bus import EventBus
from ..simulation.engine import SimulationEngine
from ..simulation.types import RobotStatus
from .robot import RobotAgent

NAME = "PathPlanning"


class PathPlanningAgent:
    def __init__(self, engine: SimulationEngine, robots: dict[str, RobotAgent], bus: EventBus,
                 cfg: Settings, mode: str = "cbs") -> None:
        if mode not in ("cbs", "astar"):
            raise ValueError("mode must be 'cbs' or 'astar'")
        self.engine = engine
        self.robots = robots
        self.bus = bus
        self.cfg = cfg
        self.mode = mode
        self.plans_made = 0
        self.plan_failures = 0
        self.latencies_ms: list[float] = []
        self._last_deferred = 0

    def replan(self, only: list[str] | None = None) -> bool:
        """Plan for every robot with ``needs_plan``. Returns True if all succeeded."""
        want = [rid for rid, a in self.robots.items()
                if a.needs_plan and a.goal is not None
                and a.state.status != RobotStatus.FAILED
                and (only is None or rid in only)]
        if not want:
            return True
        t0 = time.perf_counter()
        failures_before = self.plan_failures
        self._last_deferred = 0
        ok = self._plan_cbs(want) if self.mode == "cbs" else self._plan_astar(want)
        latency = (time.perf_counter() - t0) * 1000.0
        self.latencies_ms.append(latency)
        failed = self.plan_failures > failures_before
        if failed:
            status = "FAILED"
        elif self._last_deferred:      # not an error: waiting for a station occupied by another robot
            status = f"ok ({self._last_deferred} waiting for a shared goal)"
        else:
            status = "ok"
        self.bus.publish(NAME, "plan_result",
                         f"{self.mode.upper()} planned {len(want)} robot(s) in {latency:.1f}ms: {status}",
                         robots=want, latency_ms=round(latency, 2), success=not failed,
                         deferred=self._last_deferred, mode=self.mode)
        return ok

    # ------------------------------------------------------------ A*
    def _plan_astar(self, want: list[str]) -> bool:
        all_ok = True
        for rid in want:
            a = self.robots[rid]
            others = set(self.engine.occupied_cells(exclude=rid)) - {a.goal}
            p = None
            try:
                # basic obstacle handling: treat other robots' current cells as obstacles ...
                p = astar(self.engine.warehouse, a.state.position, a.goal, max_t=self.cfg.max_path_horizon,
                          timeout_s=self.cfg.planning_timeout_s, static_blocked=others)
                if p is None:   # ... and fall back to ignoring them (wait for them to move)
                    p = astar(self.engine.warehouse, a.state.position, a.goal, max_t=self.cfg.max_path_horizon,
                              timeout_s=self.cfg.planning_timeout_s)
            except PlanningTimeout:
                p = None
            if p is None:
                a.state.path = []
                self.plan_failures += 1
                all_ok = False
                continue
            a.state.path = p[1:]
            a.needs_plan = False
            self.plans_made += 1
        return all_ok

    # ----------------------------------------------------------- CBS
    def _plan_cbs(self, want: list[str]) -> bool:
        starts, goals = {}, {}
        for rid, a in self.robots.items():
            if a.state.status == RobotStatus.FAILED:
                continue          # dead robots are impassable cells in the warehouse model
            elif rid in want:
                starts[rid], goals[rid] = a.state.position, a.goal
            else:
                # follow existing plan to its end if one exists, else hold position
                end = a.state.path[-1] if a.state.path else a.state.position
                starts[rid], goals[rid] = a.state.position, end
        # two agents parked on the same goal cannot both be planned jointly; drop one by deferring
        deferred = self._resolve_shared_goals(want, goals)
        self._last_deferred = len(deferred)
        # deferred robots hold their current cell so the others route around them
        for r in deferred:
            goals[r] = starts[r]
        plan_ids = list(starts)
        res = cbs_plan(self.engine.warehouse, {r: starts[r] for r in plan_ids}, {r: goals[r] for r in plan_ids},
                       timeout_s=self.cfg.planning_timeout_s, max_nodes=self.cfg.cbs_max_nodes,
                       max_t=self.cfg.max_path_horizon)
        if not res.success or res.paths is None:
            self.plan_failures += 1
            self.bus.publish(NAME, "plan_failed", f"CBS failed: {res.reason}; falling back to A* for {want}",
                             reason=res.reason, expanded=res.expanded)
            # safe degradation: independent A*; traffic agent still validates every step
            return self._plan_astar(want)
        for rid, p in res.paths.items():
            a = self.robots[rid]
            if a.state.status == RobotStatus.FAILED or rid in deferred:
                continue
            # apply the joint solution to every planned robot so paths stay mutually consistent
            a.state.path = p[1:] if (rid in want or a.goal is not None) else []
            if rid in want:
                a.needs_plan = False
                self.plans_made += 1
        for rid in deferred:
            self.robots[rid].needs_plan = True      # try again next tick
        return not deferred

    def _resolve_shared_goals(self, want: list[str], goals: dict) -> set[str]:
        seen: dict = {}
        deferred: set[str] = set()
        for rid in sorted(goals):
            g = goals[rid]
            if g in seen:
                loser = rid if rid in want else seen[g]
                deferred.add(loser)
                if loser == seen[g]:
                    seen[g] = rid
            else:
                seen[g] = rid
        return deferred

    @property
    def mean_latency_ms(self) -> float:
        return sum(self.latencies_ms) / len(self.latencies_ms) if self.latencies_ms else 0.0
