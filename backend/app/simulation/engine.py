"""Authoritative simulation state and physics.

The engine is the single place where robot state mutates. Every movement is
validated here (bounds, static/dynamic obstacles, adjacency, occupancy), so no
upstream component - planner, LLM, or agent - can teleport or collide a robot.
"""
from __future__ import annotations

import random
from dataclasses import dataclass, field

from ..config import Settings, settings as default_settings
from .clock import SimulationClock
from .types import CellType, Position, RobotStatus, manhattan
from .warehouse import CHARGER_POSITIONS, Warehouse


@dataclass
class Package:
    task_id: str
    weight: float
    pickup: Position
    dropoff: Position
    priority: int = 1          # 1 (low) .. 5 (urgent)
    created_tick: int = 0
    completed_tick: int | None = None
    assigned_to: str | None = None


@dataclass
class RobotState:
    robot_id: str
    position: Position
    battery: float = 100.0
    payload_capacity: float = 10.0
    payload: float = 0.0
    status: RobotStatus = RobotStatus.IDLE
    current_task: str | None = None
    path: list[Position] = field(default_factory=list)
    history: list[Position] = field(default_factory=list)
    busy_ticks: int = 0
    idle_ticks: int = 0
    distance_travelled: int = 0

    def to_dict(self) -> dict:
        return {
            "id": self.robot_id,
            "position": list(self.position),
            "battery": round(self.battery, 2),
            "payload_capacity": self.payload_capacity,
            "payload": self.payload,
            "payload_utilization": round(self.payload / self.payload_capacity, 3)
            if self.payload_capacity
            else 0.0,
            "status": self.status.value,
            "current_task": self.current_task,
            "path": [list(p) for p in self.path],
        }


class ActionResult:
    """Outcome of a validated engine action."""

    __slots__ = ("ok", "reason")

    def __init__(self, ok: bool, reason: str = "") -> None:
        self.ok = ok
        self.reason = reason

    def __bool__(self) -> bool:
        return self.ok

    def __repr__(self) -> str:  # pragma: no cover
        return f"ActionResult(ok={self.ok}, reason={self.reason!r})"


class SimulationEngine:
    def __init__(self, cfg: Settings | None = None, seed: int | None = None) -> None:
        self.cfg = cfg or default_settings
        self.seed = self.cfg.seed if seed is None else seed
        self.rng = random.Random(self.seed)
        self.clock = SimulationClock(self.cfg.tick_seconds, self.cfg.sim_speed)
        self.warehouse = Warehouse.default(self.cfg.grid_width, self.cfg.grid_height)
        self.robots: dict[str, RobotState] = {}
        self.packages: dict[str, Package] = {}
        self.collision_count = 0
        self.events: list[dict] = []
        self.initialize_robots()

    # ----------------------------------------------------------- lifecycle
    def initialize_robots(self) -> None:
        self.robots.clear()
        for i in range(self.cfg.num_robots):
            rid = f"R{i + 1:02d}"
            pos = CHARGER_POSITIONS[i % len(CHARGER_POSITIONS)]
            self.robots[rid] = RobotState(
                robot_id=rid,
                position=pos,
                battery=100.0,
                payload_capacity=self.cfg.robot_payload_capacity,
                history=[pos],
            )

    def reset(self, seed: int | None = None) -> None:
        if seed is not None:
            self.seed = seed
        self.rng = random.Random(self.seed)
        self.clock.reset()
        self.warehouse = Warehouse.default(self.cfg.grid_width, self.cfg.grid_height)
        self.packages.clear()
        self.collision_count = 0
        self.events.clear()
        self.initialize_robots()

    def log(self, kind: str, **data) -> None:
        self.events.append({"tick": self.clock.tick, "kind": kind, **data})

    # ------------------------------------------------------------- queries
    def occupied_cells(self, *, exclude: str | None = None) -> dict[Position, str]:
        return {r.position: rid for rid, r in self.robots.items() if rid != exclude}

    def robot(self, robot_id: str) -> RobotState:
        try:
            return self.robots[robot_id]
        except KeyError as exc:
            raise KeyError(f"unknown robot {robot_id}") from exc

    # ------------------------------------------------------------ movement
    def move_robot(self, robot_id: str, target: Position) -> ActionResult:
        """Move one step to an adjacent cell. All safety checks live here."""
        r = self.robot(robot_id)
        if r.status == RobotStatus.FAILED:
            return ActionResult(False, "robot failed")
        if r.status == RobotStatus.CHARGING:
            return ActionResult(False, "robot charging")
        if manhattan(r.position, target) != 1:
            return ActionResult(False, "target not adjacent")
        if not self.warehouse.in_bounds(target):
            return ActionResult(False, "out of bounds")
        if not self.warehouse.is_static_free(target):
            return ActionResult(False, "blocked by static obstacle")
        if target in self.warehouse.dynamic_obstacles:
            return ActionResult(False, "blocked by dynamic obstacle")
        occupant = self.occupied_cells(exclude=robot_id).get(target)
        if occupant:
            return ActionResult(False, f"cell occupied by {occupant}")
        if r.battery < self.cfg.battery_move_cost:
            return ActionResult(False, "insufficient battery")
        r.position = target
        r.battery = max(0.0, r.battery - self.cfg.battery_move_cost)
        r.history.append(target)
        r.distance_travelled += 1
        r.busy_ticks += 1
        r.status = RobotStatus.MOVING
        return ActionResult(True)

    # ------------------------------------------------------ pick / deliver
    def pick_up(self, robot_id: str, task_id: str) -> ActionResult:
        r = self.robot(robot_id)
        pkg = self.packages.get(task_id)
        if pkg is None:
            return ActionResult(False, "unknown task")
        if r.status == RobotStatus.FAILED:
            return ActionResult(False, "robot failed")
        if r.position != pkg.pickup:
            return ActionResult(False, "not at pickup location")
        if r.payload + pkg.weight > r.payload_capacity:
            return ActionResult(False, "payload capacity exceeded")
        if r.battery < self.cfg.battery_action_cost:
            return ActionResult(False, "insufficient battery")
        r.payload += pkg.weight
        r.battery -= self.cfg.battery_action_cost
        r.busy_ticks += 1
        r.status = RobotStatus.PICKING
        r.current_task = task_id
        pkg.assigned_to = robot_id
        self.log("pickup", robot=robot_id, task=task_id)
        return ActionResult(True)

    def deliver(self, robot_id: str, task_id: str) -> ActionResult:
        r = self.robot(robot_id)
        pkg = self.packages.get(task_id)
        if pkg is None:
            return ActionResult(False, "unknown task")
        if r.position != pkg.dropoff:
            return ActionResult(False, "not at delivery location")
        if pkg.assigned_to != robot_id or r.payload < pkg.weight:
            return ActionResult(False, "robot is not carrying this package")
        r.payload = max(0.0, r.payload - pkg.weight)
        r.battery = max(0.0, r.battery - self.cfg.battery_action_cost)
        r.busy_ticks += 1
        r.status = RobotStatus.DELIVERING
        pkg.completed_tick = self.clock.tick
        r.current_task = None
        r.path = []
        self.log("delivered", robot=robot_id, task=task_id)
        return ActionResult(True)

    # ------------------------------------------------------------ charging
    def start_charging(self, robot_id: str) -> ActionResult:
        r = self.robot(robot_id)
        if self.warehouse.cell(r.position) != CellType.CHARGER:
            return ActionResult(False, "not on a charging station")
        if r.status == RobotStatus.FAILED:
            return ActionResult(False, "robot failed")
        r.status = RobotStatus.CHARGING
        self.log("charging_started", robot=robot_id, battery=round(r.battery, 1))
        return ActionResult(True)

    def stop_charging(self, robot_id: str) -> None:
        r = self.robot(robot_id)
        if r.status == RobotStatus.CHARGING:
            r.status = RobotStatus.IDLE

    # --------------------------------------------------------- fault inject
    def add_obstacle(self, p: Position) -> ActionResult:
        if p in self.occupied_cells():
            return ActionResult(False, "robot present at cell")
        if not self.warehouse.add_obstacle(p):
            return ActionResult(False, "cell cannot hold an obstacle")
        self.log("obstacle_added", position=list(p))
        return ActionResult(True)

    def remove_obstacle(self, p: Position) -> ActionResult:
        if not self.warehouse.remove_obstacle(p):
            return ActionResult(False, "no obstacle at cell")
        self.log("obstacle_removed", position=list(p))
        return ActionResult(True)

    def fail_robot(self, robot_id: str) -> ActionResult:
        r = self.robot(robot_id)
        if r.status == RobotStatus.FAILED:
            return ActionResult(False, "already failed")
        r.status = RobotStatus.FAILED
        self.warehouse.dead_robot_cells.add(r.position)
        self.log("robot_failed", robot=robot_id, task=r.current_task)
        return ActionResult(True)

    def restore_robot(self, robot_id: str) -> ActionResult:
        r = self.robot(robot_id)
        if r.status != RobotStatus.FAILED:
            return ActionResult(False, "robot is not failed")
        r.status = RobotStatus.IDLE
        self.warehouse.dead_robot_cells.discard(r.position)
        r.path = []
        self.log("robot_restored", robot=robot_id)
        return ActionResult(True)

    # --------------------------------------------------------------- tick
    def tick(self) -> int:
        """Advance physics one tick: charging, idle drain and utilisation counters."""
        t = self.clock.advance()
        for r in self.robots.values():
            if r.status == RobotStatus.FAILED:
                continue
            if r.status == RobotStatus.CHARGING:
                r.battery = min(100.0, r.battery + self.cfg.battery_charge_rate)
                if r.battery >= self.cfg.battery_resume_threshold:
                    r.status = RobotStatus.IDLE
                    self.log("charging_done", robot=r.robot_id, battery=round(r.battery, 1))
                continue
            if r.status == RobotStatus.IDLE:
                r.battery = max(0.0, r.battery - self.cfg.battery_idle_cost)
                r.idle_ticks += 1
        self._detect_collisions()
        return t

    def _detect_collisions(self) -> None:
        """Safety net: two robots on one cell is always a bug upstream."""
        seen: dict[Position, str] = {}
        for rid, r in self.robots.items():
            if r.position in seen:
                self.collision_count += 1
                self.log("collision", robots=[seen[r.position], rid], position=list(r.position))
            seen[r.position] = rid

    # ----------------------------------------------------------- packages
    def spawn_package(
        self,
        task_id: str,
        weight: float,
        pickup: Position,
        dropoff: Position,
        priority: int = 1,
    ) -> Package:
        pkg = Package(task_id, weight, pickup, dropoff, priority, self.clock.tick)
        self.packages[task_id] = pkg
        return pkg

    def random_package(self, task_id: str) -> Package:
        """Seeded random package (used by benchmarks / demos)."""
        pickup = self.rng.choice(self.warehouse.pickups)
        dropoff = self.rng.choice(self.warehouse.deliveries)
        weight = round(self.rng.uniform(1.0, 6.0), 1)
        return self.spawn_package(task_id, weight, pickup, dropoff, self.rng.randint(1, 5))

    # ----------------------------------------------------------- snapshots
    def snapshot(self) -> dict:
        return {
            "tick": self.clock.tick,
            "sim_time": self.clock.sim_time,
            "robots": [r.to_dict() for r in self.robots.values()],
            "obstacles": sorted(self.warehouse.dynamic_obstacles),
            "collisions": self.collision_count,
        }
