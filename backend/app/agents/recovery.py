"""Agent 6 - Recovery Agent.

Detects robot failures, blocked routes, low batteries and deadlocks, and
repairs the system through the other agents' public interfaces (return tasks
to the allocation pool, trigger replanning, dispatch robots to chargers).
"""
from __future__ import annotations

from ..config import Settings
from ..models.domain import TaskStatus
from ..services.event_bus import AgentEvent, EventBus
from ..simulation.engine import SimulationEngine
from ..simulation.types import CellType, Position, RobotStatus
from .allocation import TaskAllocationAgent
from .robot import RobotAgent

NAME = "Recovery"


class RecoveryAgent:
    def __init__(self, engine: SimulationEngine, robots: dict[str, RobotAgent],
                 alloc: TaskAllocationAgent, bus: EventBus, cfg: Settings) -> None:
        self.engine = engine
        self.robots = robots
        self.alloc = alloc
        self.bus = bus
        self.cfg = cfg
        self.failure_ticks: dict[str, int] = {}          # robot -> tick failure handled
        self.orphaned_at: dict[str, int] = {}            # task -> tick it was returned to pool
        self.recovery_times: list[int] = []              # ticks from orphaned -> re-assigned
        self.actions = 0
        self._unreachable_counts: dict[str, int] = {}
        bus.subscribe("task_assigned", self._on_assigned)

    def _on_assigned(self, ev: AgentEvent) -> None:
        tid = ev.data.get("task")
        if tid in self.orphaned_at:
            self.recovery_times.append(ev.tick - self.orphaned_at.pop(tid))

    # ----------------------------------------------------------- main
    def tick(self) -> None:
        self._handle_failed_robots()
        self._handle_blocked_routes()
        self._handle_battery()
        self._handle_parking()

    # -------------------------------------------------------- failures
    def _handle_failed_robots(self) -> None:
        for rid, agent in self.robots.items():
            if agent.state.status != RobotStatus.FAILED or not agent.queue:
                continue
            tasks = agent.drain_queue()
            self.failure_ticks[rid] = self.engine.clock.tick
            for t in tasks:
                self.alloc.return_to_pool(t, rid, exclude=True)
                self.orphaned_at[t.id] = self.engine.clock.tick
            self.actions += 1
            self.bus.publish(NAME, "robot_failure_handled",
                             f"{rid} failed: returned {[t.id for t in tasks]} to allocation pool",
                             robot=rid, tasks=[t.id for t in tasks])
            self._request_replan_all(f"{rid} failed")

    def _request_replan_all(self, why: str) -> None:
        for a in self.robots.values():
            if a.goal is not None and a.state.status != RobotStatus.FAILED:
                a.needs_plan = True
        self.bus.publish(NAME, "replan_requested", f"Route replanning requested ({why})", reason=why)

    # --------------------------------------------------- blocked aisles
    def _handle_blocked_routes(self) -> None:
        obstacles = self.engine.warehouse.dynamic_obstacles | self.engine.warehouse.dead_robot_cells
        if not obstacles:
            return
        for rid, agent in self.robots.items():
            if agent.state.path and any(p in obstacles for p in agent.state.path) and not agent.needs_plan:
                agent.needs_plan = True
                self.actions += 1
                self.bus.publish(NAME, "route_blocked", f"{rid}'s route crosses a blocked cell; replanning",
                                 robot=rid)
            # goal itself blocked/unreachable -> give the task back after repeated failures
            if agent.goal is not None and agent.active_task is not None:
                if agent.goal in obstacles or (agent.needs_plan and not agent.state.path):
                    n = self._unreachable_counts.get(rid, 0) + 1
                    self._unreachable_counts[rid] = n
                    if n >= 5 and not self._reachable(agent):
                        t = agent.active_task
                        agent.cancel_task(t.id)
                        self.alloc.return_to_pool(t, rid, exclude=False)
                        self.orphaned_at[t.id] = self.engine.clock.tick
                        self._unreachable_counts[rid] = 0
                        self.actions += 1
                        self.bus.publish(NAME, "task_unreachable",
                                         f"{t.id} unreachable for {rid}; returned to pool", robot=rid, task=t.id)
                else:
                    self._unreachable_counts[rid] = 0

    def _reachable(self, agent: RobotAgent) -> bool:
        return agent.goal in self.engine.warehouse.reachable(agent.state.position)

    # ---------------------------------------------------------- battery
    def _handle_battery(self) -> None:
        for rid, agent in self.robots.items():
            s = agent.state
            if s.status in (RobotStatus.FAILED, RobotStatus.CHARGING) or agent.phase == "to_charger":
                continue
            if s.battery > self.cfg.battery_low_threshold:
                continue
            carrying = agent.phase == "to_dropoff"
            if carrying:
                continue          # finish the delivery; the bid reserved energy for it
            tasks = agent.drain_queue()
            for t in tasks:
                self.alloc.return_to_pool(t, rid, exclude=False)
                self.orphaned_at[t.id] = self.engine.clock.tick
            charger = self.pick_charger(rid)
            if charger is None:
                continue
            agent.go_charge(charger)
            self.actions += 1
            self.bus.publish(NAME, "low_battery", f"{rid} at {s.battery:.1f}% -> charging at {charger}",
                             robot=rid, battery=round(s.battery, 1), returned=[t.id for t in tasks])

    def pick_charger(self, rid: str) -> Position | None:
        agent = self.robots[rid]
        taken = {a.charge_target for r, a in self.robots.items() if r != rid and a.charge_target}
        occupied = self.engine.occupied_cells(exclude=rid)
        best, best_d = None, None
        for c in self.engine.warehouse.chargers:
            if c in taken or (c in occupied):
                continue
            d = abs(c[0] - agent.state.position[0]) + abs(c[1] - agent.state.position[1])
            if best_d is None or d < best_d:
                best, best_d = c, d
        if best is None and self.engine.warehouse.cell(agent.state.position) == CellType.CHARGER:
            return agent.state.position
        return best

    # ----------------------------------------------------------- parking
    def _handle_parking(self) -> None:
        """Idle robots standing on pickup/delivery cells would block stations: park them."""
        wh = self.engine.warehouse
        for rid, agent in self.robots.items():
            s = agent.state
            if s.status != RobotStatus.IDLE or agent.queue or agent.phase != "idle":
                continue
            if wh.cell(s.position) in (CellType.PICKUP, CellType.DELIVERY) or (
                wh.cell(s.position) != CellType.CHARGER and s.battery < 100.0
            ):
                charger = self.pick_charger(rid)
                if charger:
                    agent.go_charge(charger)

    # --------------------------------------------------------- deadlock
    def resolve_deadlock(self, robot_ids: list[str]) -> None:
        for rid in robot_ids:
            self.robots[rid].needs_plan = True
            self.robots[rid].blocked_ticks = 0
        self.actions += 1
        self.bus.publish(NAME, "deadlock_resolution", f"Replanning jointly for deadlocked robots {robot_ids}",
                         robots=robot_ids)

    # ---------------------------------------------------- fault injection
    def inject_obstacle(self, p: Position) -> bool:
        ok = self.engine.add_obstacle(p).ok
        if ok:
            self.bus.publish(NAME, "fault_obstacle", f"Obstacle injected at {p}", position=list(p))
        return ok

    def remove_obstacle(self, p: Position) -> bool:
        ok = self.engine.remove_obstacle(p).ok
        if ok:
            self.bus.publish(NAME, "obstacle_cleared", f"Obstacle cleared at {p}", position=list(p))
            self._request_replan_all("obstacle cleared")
        return ok

    def disable_robot(self, rid: str) -> bool:
        ok = self.engine.fail_robot(rid).ok
        if ok:
            self.bus.publish(NAME, "fault_robot", f"{rid} disabled (fault injection)", robot=rid)
        return ok

    def restore_robot(self, rid: str) -> bool:
        ok = self.engine.restore_robot(rid).ok
        if ok:
            agent = self.robots[rid]
            agent.queue.clear()
            agent.phase = "idle"
            self.bus.publish(NAME, "robot_restored", f"{rid} restored", robot=rid)
        return ok
