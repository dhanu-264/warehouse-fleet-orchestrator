"""Fleet Orchestrator: wires the seven agents together and owns the tick loop.

Two modes share every component except the policies that differ:

  proposed : Contract Net + battery-aware bids + CBS + traffic reservations +
             dynamic replanning + recovery agent
  baseline : greedy nearest robot + independent A* + basic obstacle handling
             (no reservations, no recovery, no battery awareness)

The engine's physics validation is active in BOTH modes, so a robot can never
teleport or share a cell; the modes differ in how well they avoid *needing*
those rejections.
"""
from __future__ import annotations
from ..simulation.engine import RobotState, SimulationEngine

import asyncio
from typing import Callable

from ..agents.allocation import GreedyAllocationAgent, TaskAllocationAgent
from ..agents.mission_planner import LLMCallable, MissionPlannerAgent
from ..agents.monitoring import MonitoringAgent
from ..agents.path_planning import PathPlanningAgent
from ..agents.recovery import RecoveryAgent
from ..agents.robot import RobotAgent
from ..agents.traffic import TrafficSafetyAgent
from ..config import Settings, settings as default_settings
from ..models.domain import Mission, MissionPlan, Task, TaskStatus
from ..simulation.engine import SimulationEngine
from ..simulation.types import Position, RobotStatus
from .demo import DemoScript
from .event_bus import AgentEvent, EventBus

PROPOSED, BASELINE = "proposed", "baseline"


class FleetOrchestrator:
    def __init__(self, cfg: Settings | None = None, *, mode: str = PROPOSED, seed: int | None = None,
                 llm: LLMCallable | None = None, components: dict | None = None) -> None:
        """``components`` overrides individual policies for ablation studies, e.g.
        ``{"alloc": "cnp", "planner": "astar", "traffic": False, "recovery": False}``.
        Unspecified keys follow ``mode``."""
        if mode not in (PROPOSED, BASELINE):
            raise ValueError("mode must be 'proposed' or 'baseline'")
        self.components = self._resolve_components(mode, components)
        self.cfg = cfg or default_settings
        self.mode = mode
        self.llm = llm
        self.seed = self.cfg.seed if seed is None else seed
        self._running_task: asyncio.Task | None = None
        self.listeners: list = []     # async callables receiving telemetry dicts
        self.tick_hooks: list[Callable[[], None]] = []   # e.g. DB recorder; survive reset()
        self._build()

    @staticmethod
    def _resolve_components(mode: str, overrides: dict | None) -> dict:
        full = mode == PROPOSED
        comp = {"alloc": "cnp" if full else "greedy", "planner": "cbs" if full else "astar",
                "traffic": full, "recovery": full} | (overrides or {})
        if comp["alloc"] not in ("cnp", "greedy") or comp["planner"] not in ("cbs", "astar"):
            raise ValueError("components: alloc in {cnp, greedy}, planner in {cbs, astar}")
        return comp

    def set_mode(self, mode: str) -> None:
        """Switch system variant; takes effect on the next reset()/_build()."""
        if mode not in (PROPOSED, BASELINE):
            raise ValueError("mode must be 'proposed' or 'baseline'")
        self.mode = mode
        self.components = self._resolve_components(mode, None)

    # ------------------------------------------------------------ wiring
    def _build(self) -> None:
        self.bus = EventBus()
        self.engine = SimulationEngine(self.cfg, seed=self.seed)
        self.robots = {rid: RobotAgent(rid, self.engine, self.bus) for rid in self.engine.robots}
        alloc_cls = TaskAllocationAgent if self.components["alloc"] == "cnp" else GreedyAllocationAgent
        self.alloc = alloc_cls(self.robots, self.bus, self.cfg)
        self.planner = PathPlanningAgent(self.engine, self.robots, self.bus, self.cfg,
                                         mode=self.components["planner"])
        self.traffic = TrafficSafetyAgent(self.engine, self.robots, self.bus)
        self.recovery = RecoveryAgent(self.engine, self.robots, self.alloc, self.bus, self.cfg)
        self.monitor = MonitoringAgent(self.engine, self.bus)
        self.mission_planner = MissionPlannerAgent(self.cfg, self.engine.warehouse, llm=self.llm)
        self.missions: dict[str, Mission] = {}
        self.demo = DemoScript(self)
        self._task_seq = 0
        self._mission_seq = 0
        self._slot_counter: dict[str, int] = {}
        self._pickup_counter = 0
        self.bus.subscribe("picked_up", lambda e: self.alloc.mark_started(e.data["task"], e.tick))
        self.bus.subscribe("task_completed", lambda e: self.alloc.mark_completed(e.data["task"], e.tick))

    def reset(self, seed: int | None = None) -> None:
        if seed is not None:
            self.seed = seed
        self.engine.clock.stop()
        self._build()
        self.bus.publish("System", "reset", "Simulation reset", seed=self.seed)

    @property
    def tasks(self) -> dict[str, Task]:
        return self.alloc.tasks

    # ---------------------------------------------------------- missions
    def create_task(self, *, zone: str | None, pickup: Position | None = None, weight: float = 2.0,
                    priority: int = 3, depends_on: list[str] | None = None, mission_id: str = "M000",
                    excluded: list[str] | None = None, dropoff: Position | None = None) -> Task:
        wh = self.engine.warehouse
        if pickup is None:
            pickups = wh.pickups
            pickup = pickups[self._pickup_counter % len(pickups)]
            self._pickup_counter += 1
        if dropoff is None:
            assert zone is not None
            slots = wh.delivery_zones[zone]
            n = self._slot_counter.get(zone, 0)
            dropoff = slots[n % len(slots)]
            self._slot_counter[zone] = n + 1
        self._task_seq += 1
        task = Task(id=f"T{self._task_seq:03d}", mission_id=mission_id, pickup=pickup, dropoff=dropoff,
                    zone=zone or wh.zone_of(dropoff), weight=weight, priority=priority,
                    depends_on=depends_on or [], created_tick=self.engine.clock.tick,
                    excluded_robots=list(excluded or []))
        self.alloc.submit(task)
        return task

    def submit_mission(self, command: str, plan: MissionPlan | None = None) -> Mission:
        """Natural language -> validated plan -> tasks. Applies reported constraints."""
        plan = plan or self.mission_planner.plan(command)
        self._mission_seq += 1
        mid = f"M{self._mission_seq:03d}"
        self.bus.publish("MissionPlanner", "mission_planned",
                         f"{mid}: {plan.summary} [{plan.source}]", mission=mid, source=plan.source,
                         n_tasks=len(plan.tasks), warnings=plan.warnings)
        for w in plan.warnings:
            self.bus.publish("MissionPlanner", "planner_warning", w, mission=mid)
        # constraints reported by the operator
        for cell in plan.blocked_cells:
            self.recovery.inject_obstacle(cell)
        for rid, pct in plan.low_battery_robots.items():
            if rid in self.engine.robots:
                r = self.engine.robots[rid]
                r.battery = min(r.battery, pct)
                self.bus.publish("MissionPlanner", "constraint_applied",
                                 f"{rid} battery reported at {pct}%", robot=rid, battery=pct)
        task_ids: list[str] = []
        for spec in plan.tasks:
            dep = [task_ids[i] for i in spec.depends_on_index if 0 <= i < len(task_ids)]
            t = self.create_task(zone=spec.zone, pickup=spec.pickup, weight=spec.weight,
                                 priority=spec.priority, depends_on=dep, mission_id=mid,
                                 excluded=plan.avoid_robots)
            task_ids.append(t.id)
        m = Mission(id=mid, command=command, task_ids=task_ids, plan=plan, created_tick=self.engine.clock.tick)
        self.missions[mid] = m
        return m

    # -------------------------------------------------------- tick loop
    def tick(self) -> int:
        eng = self.engine
        self.bus.tick = eng.clock.tick + 1
        self.demo.before_tick()
        use_traffic, use_recovery = self.components["traffic"], self.components["recovery"]
        self.traffic.begin_tick()

        if use_recovery:
            self.recovery.tick()
        else:
            self.recovery._handle_parking()      # baseline only gets housekeeping (leave station cells)

        self.alloc.run_round()
        self.planner.replan()

        for rid in sorted(self.robots):
            agent = self.robots[rid]
            agent.step(self.traffic.gate if use_traffic else None)

        eng.tick()
        self.traffic.record_positions()
        cycles = self.traffic.detect_deadlocks()
        for c in cycles:
            if use_recovery:
                self.recovery.resolve_deadlock(c)
                self.traffic.clear_history(c)
        self.monitor.observe_tick()
        self.monitor.update_missions(self.tasks, self.missions)
        for hook in self.tick_hooks:
            try:
                hook()
            except Exception:
                import logging
                logging.getLogger(__name__).exception("tick hook failed")
        return eng.clock.tick

    def run(self, ticks: int) -> None:
        for _ in range(ticks):
            self.tick()

    def run_until_done(self, max_ticks: int = 2000) -> bool:
        for _ in range(max_ticks):
            self.tick()
            if self.all_done():
                return True
        return False

    def all_done(self) -> bool:
        return bool(self.tasks) and all(t.status in (TaskStatus.DONE, TaskStatus.CANCELLED, TaskStatus.FAILED)
                                        for t in self.tasks.values())

    # ------------------------------------------------- fault injection API
    def inject_obstacle(self, p: Position) -> bool:
        return self.recovery.inject_obstacle(p)

    def clear_obstacle(self, p: Position) -> bool:
        return self.recovery.remove_obstacle(p)

    def disable_robot(self, rid: str) -> bool:
        return self.recovery.disable_robot(rid)

    def restore_robot(self, rid: str) -> bool:
        return self.recovery.restore_robot(rid)

    # --------------------------------------------------------- telemetry
    def metrics(self) -> dict:
        m = self.monitor.metrics(self.tasks, self.missions, traffic=self.traffic, planner=self.planner,
                                 recovery=self.recovery, alloc=self.alloc)
        m["mode"] = self.mode
        m["blocked_move_attempts"] = self.traffic.vetoed_moves + self.event_count("move_rejected")
        return m

    def event_count(self, kind: str) -> int:
        return self.monitor.event_counts.get(kind, 0)

    def telemetry(self, history: bool = False) -> dict:
        """Telemetry frame. ``history=True`` returns recent log lines without draining the stream."""
        snap = self.engine.snapshot()
        robots = snap["robots"]
        for r in robots:
            agent = self.robots[r["id"]]
            r["queue"] = [t.id for t in agent.queue]
            r["phase"] = agent.phase
        return {
            "type": "telemetry",
            "tick": snap["tick"],
            "running": self.engine.clock.running,
            "speed": self.engine.clock.speed,
            "mode": self.mode,
            "demo": self.demo.to_dict(),
            "robots": robots,
            "obstacles": snap["obstacles"],
            "tasks": [t.model_dump(mode="json") for t in self.tasks.values()],
            "missions": [m.model_dump(mode="json", exclude={"plan"}) | {
                "summary": m.plan.summary if m.plan else "", "source": m.plan.source if m.plan else ""}
                for m in self.missions.values()],
            "events": list(self.monitor.log)[-100:] if history else self.monitor.drain_events(),
            "metrics": self.metrics(),
        }

    # ----------------------------------------------------- async runtime
    async def run_async(self, on_tick: Callable[[dict], object] | None = None) -> None:
        async def _tick(_):
            self.tick()
            if on_tick:
                res = on_tick(self.telemetry())
                if asyncio.iscoroutine(res):
                    await res
        await self.engine.clock.run(_tick)

    def start(self) -> None:
        if self.engine.clock.running:
            return
        self._running_task = asyncio.create_task(self._loop())
        self.engine.clock._running = True

    async def _loop(self) -> None:
        try:
            while self.engine.clock._running:
                self.tick()
                tel = self.telemetry()
                for l in list(self.listeners):
                    try:
                        await l(tel)
                    except Exception:
                        self.listeners.remove(l)
                await asyncio.sleep(1.0 / self.engine.clock.speed)
        finally:
            self.engine.clock._running = False

    def stop(self) -> None:
        self.engine.clock.stop()

    def add_robot(self, robot_id: str | None = None) -> dict:
        """Register a new robot at an available warehouse floor cell."""
        if robot_id is None or not robot_id.strip():
            number = 1
            while f"R{number:02d}" in self.robots:
                number += 1
            robot_id = f"R{number:02d}"
        else:
            robot_id = robot_id.strip().upper()

        if not robot_id or len(robot_id) > 12:
            raise ValueError("Robot ID must contain 1–12 characters")

        if robot_id in self.robots:
            raise ValueError(f"Robot {robot_id} already exists")

        wh = self.engine.warehouse
        occupied = set(self.engine.occupied_cells())
        special = (
            set(wh.chargers)
            | set(wh.pickups)
            | {p for cells in wh.delivery_zones.values() for p in cells}
        )

        position = None
        for y in range(self.cfg.grid_height):
            for x in range(self.cfg.grid_width):
                candidate = (x, y)
                if (
                    candidate not in occupied
                    and candidate not in special
                    and wh.is_free(candidate)
                ):
                    position = candidate
                    break
            if position is not None:
                break

        if position is None:
            raise ValueError("No available floor cell for another robot")

        self.engine.robots[robot_id] = RobotState(
            robot_id=robot_id,
            position=position,
            battery=100.0,
            payload_capacity=self.cfg.robot_payload_capacity,
            history=[position],
        )
        self.robots[robot_id] = RobotAgent(robot_id, self.engine, self.bus)
        self.traffic.register_robot(robot_id)
        self.monitor.register_robot(robot_id)

        self.bus.publish(
            "System",
            "robot_added",
            f"Robot {robot_id} added at {position}",
            robot=robot_id,
            position=list(position),
        )
        return self.engine.robots[robot_id].to_dict()