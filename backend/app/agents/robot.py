"""Agent 3 - Robot Worker Agent.

Each robot owns its task queue, computes bids, executes tasks one step per
tick, and reports completion. It never moves itself directly: every step goes
through the simulation engine (physics validation) and an optional ``gate``
supplied by the Traffic & Safety Agent.
"""
from __future__ import annotations

from typing import Callable

from ..config import Settings
from ..models.domain import Bid, Task
from ..planning.astar import shortest_path
from ..services.event_bus import EventBus
from ..simulation.engine import SimulationEngine
from ..simulation.types import Position, RobotStatus, manhattan

MoveGate = Callable[[str, Position], bool]

MIN_BATTERY_RESERVE = 8.0     # % that must remain after finishing a task + reaching a charger
MAX_QUEUE = 2                 # current task + 1 queued


class RobotAgent:
    def __init__(self, robot_id: str, engine: SimulationEngine, bus: EventBus) -> None:
        self.id = robot_id
        self.engine = engine
        self.bus = bus
        self.cfg: Settings = engine.cfg
        self.queue: list[Task] = []            # queue[0] is the active task
        self.phase: str = "idle"               # idle | to_pickup | to_dropoff | to_charger
        self.charge_target: Position | None = None
        self.blocked_ticks = 0
        self.needs_plan = False
        self.completed: list[str] = []
        self.wait_ticks = 0
        self._resume_phase = "idle"

    # ------------------------------------------------------------- state
    @property
    def state(self):
        return self.engine.robots[self.id]

    @property
    def active_task(self) -> Task | None:
        return self.queue[0] if self.queue else None

    @property
    def available(self) -> bool:
        s = self.state.status
        return (
            s not in (RobotStatus.FAILED, RobotStatus.CHARGING)
            and self.phase != "to_charger"
            and len(self.queue) < MAX_QUEUE
        )

    @property
    def goal(self) -> Position | None:
        t = self.active_task
        if self.phase == "to_charger":
            return self.charge_target
        if t is None:
            return None
        if self.phase == "to_pickup":
            return t.pickup
        if self.phase == "to_dropoff":
            return t.dropoff
        return None

    # ------------------------------------------------------------ bidding
    def _start_position(self) -> Position:
        if self.queue:
            return self.queue[-1].dropoff
        return self.state.position

    def _backlog_time(self) -> int:
        """Rough remaining work for tasks already queued (Manhattan, cheap)."""
        pos = self.state.position
        total = 0
        for t in self.queue:
            if self.phase == "to_dropoff" and t is self.queue[0]:
                total += manhattan(pos, t.dropoff)
            else:
                total += manhattan(pos, t.pickup) + manhattan(t.pickup, t.dropoff)
            pos = t.dropoff
        return total

    def _distance(self, a: Position, b: Position) -> int | None:
        if a == b:
            return 0
        p = shortest_path(self.engine.warehouse, a, b, max_t=self.cfg.max_path_horizon)
        return None if p is None else len(p) - 1

    def nearest_charger_distance(self, frm: Position) -> int | None:
        best = None
        for c in self.engine.warehouse.chargers:
            d = self._distance(frm, c)
            if d is not None and (best is None or d < best):
                best = d
        return best

    def evaluate(self, task: Task) -> tuple[Bid | None, str]:
        """Return ``(bid, "")`` or ``(None, reason)`` when infeasible."""
        s = self.state
        if s.status == RobotStatus.FAILED:
            return None, "robot failed"
        if self.id in task.excluded_robots:
            return None, "excluded for this task"
        if not self.available:
            return None, "unavailable"
        if task.weight > s.payload_capacity:
            return None, "payload exceeds capacity"
        # one package is carried at a time (queued tasks are picked up after delivery),
        # so the per-task weight check above is the payload constraint.
        start = self._start_position()
        d_pick = self._distance(start, task.pickup)
        d_drop = self._distance(task.pickup, task.dropoff)
        if d_pick is None or d_drop is None:
            return None, "unreachable"
        d_home = self.nearest_charger_distance(task.dropoff)
        if d_home is None:
            return None, "no reachable charger from dropoff"
        # battery needed for already queued work + this task + return to charger
        queued_moves = self._backlog_time()
        total_moves = queued_moves + d_pick + d_drop + d_home
        needed = total_moves * self.cfg.battery_move_cost + 2 * self.cfg.battery_action_cost * (len(self.queue) + 1)
        battery_after = s.battery - needed
        if battery_after < MIN_BATTERY_RESERVE:
            return None, f"insufficient battery (would end at {battery_after:.1f}%)"
        travel = d_pick + d_drop
        est_completion = queued_moves + travel + 2
        workload = len(self.queue)
        battery_penalty = max(0.0, 40.0 - battery_after) * 0.5
        workload_penalty = 5.0 * workload / task.priority
        cost = est_completion + battery_penalty + workload_penalty
        return Bid(
            robot_id=self.id, task_id=task.id, cost=round(cost, 3), travel_distance=travel,
            estimated_completion=float(est_completion), battery_after=round(battery_after, 2),
            workload=workload,
        ), ""

    def bid(self, task: Task) -> Bid | None:
        bid, reason = self.evaluate(task)
        if bid:
            self.bus.publish(f"Robot:{self.id}", "bid", f"{self.id} bids {bid.cost} on {task.id}",
                             **bid.model_dump())
        else:
            self.bus.publish(f"Robot:{self.id}", "bid_declined", f"{self.id} declines {task.id}: {reason}",
                             robot=self.id, task=task.id, reason=reason)
        return bid

    # ------------------------------------------------------------ tasks
    def assign(self, task: Task) -> None:
        self.queue.append(task)
        if len(self.queue) == 1:
            self._begin_next()

    def _begin_next(self) -> None:
        t = self.active_task
        if t is None:
            self.phase = "idle"
            if self.state.status not in (RobotStatus.FAILED, RobotStatus.CHARGING):
                self.state.status = RobotStatus.IDLE
            self.state.current_task = None
            self.state.path = []
            return
        self.phase = "to_pickup"
        self.state.current_task = t.id
        self.state.status = RobotStatus.ASSIGNED
        self.state.path = []
        self.needs_plan = True
        self.engine.spawn_package(t.id, t.weight, t.pickup, t.dropoff, t.priority) \
            if t.id not in self.engine.packages else None

    def cancel_task(self, task_id: str) -> Task | None:
        """Remove a task (even the active one). Carried payload is dropped at the robot's feet."""
        for i, t in enumerate(self.queue):
            if t.id == task_id:
                was_active = i == 0
                self.queue.pop(i)
                if was_active:
                    pkg = self.engine.packages.get(task_id)
                    if pkg and self.state.payload:
                        self.state.payload = max(0.0, self.state.payload - pkg.weight)
                    self._begin_next()
                return t
        return None

    def drain_queue(self) -> list[Task]:
        tasks = list(self.queue)
        for t in tasks:
            pkg = self.engine.packages.get(t.id)
            if pkg and pkg.assigned_to == self.id and self.state.payload:
                self.state.payload = max(0.0, self.state.payload - pkg.weight)
        self.queue.clear()
        self.phase = "idle"
        self.state.current_task = None
        self.state.path = []
        self.needs_plan = False
        return tasks

    def go_charge(self, target: Position) -> None:
        if self.phase != "to_charger":
            self._resume_phase = self.phase
        self.phase = "to_charger"
        self.charge_target = target
        self.state.path = []
        self.needs_plan = True
        self.bus.publish(f"Robot:{self.id}", "charge_dispatch", f"{self.id} heading to charger {target}",
                         robot=self.id, target=list(target), battery=round(self.state.battery, 1))

    # ------------------------------------------------------------- step
    def step(self, gate: MoveGate | None = None) -> None:
        """Advance this robot by one tick of behaviour."""
        s = self.state
        if s.status == RobotStatus.FAILED or s.status == RobotStatus.CHARGING:
            return
        goal = self.goal
        if goal is None:
            return
        if s.position == goal:
            self._arrive()
            return
        if not s.path:
            self.needs_plan = True
            return
        nxt = s.path[0]
        if nxt == s.position:            # planned wait
            s.path.pop(0)
            self.wait_ticks += 1
            return
        if gate is not None and not gate(self.id, nxt):
            self.blocked_ticks += 1
            self.wait_ticks += 1
            if self.blocked_ticks >= 3:
                self.needs_plan = True
            return
        res = self.engine.move_robot(self.id, nxt)
        if res.ok:
            s.path.pop(0)
            self.blocked_ticks = 0
        else:
            self.blocked_ticks += 1
            self.needs_plan = True
            self.bus.publish(f"Robot:{self.id}", "move_rejected", f"{self.id} move to {nxt} rejected: {res.reason}",
                             robot=self.id, target=list(nxt), reason=res.reason)

    def _arrive(self) -> None:
        s = self.state
        t = self.active_task
        if self.phase == "to_charger":
            if self.engine.start_charging(self.id).ok:
                # resume the interrupted task (if any) once charging completes
                self.phase = self._resume_phase if self.queue else "idle"
                if self.phase in ("idle", "to_charger"):
                    self.phase = "to_pickup" if self.queue else "idle"
                self.charge_target = None
                self.state.path = []
                self.needs_plan = bool(self.queue)
            return
        if t is None:
            return
        if self.phase == "to_pickup":
            res = self.engine.pick_up(self.id, t.id)
            if res.ok:
                self.phase = "to_dropoff"
                s.path = []
                self.needs_plan = True
                self.bus.publish(f"Robot:{self.id}", "picked_up", f"{self.id} picked up {t.id}", robot=self.id, task=t.id)
            else:
                self.bus.publish(f"Robot:{self.id}", "pickup_failed", f"{self.id} pickup failed: {res.reason}",
                                 robot=self.id, task=t.id, reason=res.reason)
        elif self.phase == "to_dropoff":
            res = self.engine.deliver(self.id, t.id)
            if res.ok:
                self.queue.pop(0)
                self.completed.append(t.id)
                self.bus.publish(f"Robot:{self.id}", "task_completed", f"{self.id} delivered {t.id}",
                                 robot=self.id, task=t.id, tick=self.engine.clock.tick)
                self._begin_next()
