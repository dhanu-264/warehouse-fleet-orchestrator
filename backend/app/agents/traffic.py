
"""Agent 5 - Traffic & Safety Agent.

Independent of the planners: it never trusts a path just because CBS produced
it. For every movement it validates against live state and keeps a
reservation table for the current tick so two robots cannot enter the same
cell or swap cells, even if their plans were stale.
"""
from __future__ import annotations

from collections import deque

from ..services.event_bus import EventBus
from ..simulation.engine import SimulationEngine
from ..simulation.types import Position, RobotStatus, manhattan
from .robot import RobotAgent

NAME = "TrafficSafety"


class TrafficSafetyAgent:
    def __init__(
        self,
        engine: SimulationEngine,
        robots: dict[str, RobotAgent],
        bus: EventBus,
        deadlock_window: int = 12,
    ) -> None:
        self.engine = engine
        self.robots = robots
        self.bus = bus
        self.deadlock_window = deadlock_window
        self.deadlock_count = 0
        self.vetoed_moves = 0
        self.approved_moves = 0

        self._reserved_cells: dict[Position, str] = {}
        self._reserved_edges: dict[tuple[Position, Position], str] = {}
        self._intent_tick = -1
        self._progress: dict[str, deque[Position]] = {
            rid: deque(maxlen=deadlock_window) for rid in robots
        }
        self._deadlocked: set[str] = set()

    # ------------------------------------------------------------ tick
    def begin_tick(self) -> None:
        self._reserved_cells.clear()
        self._reserved_edges.clear()

        for rid, robot in self.engine.robots.items():
            self._reserved_cells[robot.position] = rid

    # ------------------------------------------------------- validation
    def validate_move(
        self, robot_id: str, target: Position
    ) -> tuple[bool, str]:
        robot = self.engine.robot(robot_id)
        warehouse = self.engine.warehouse

        if robot.status in (RobotStatus.FAILED, RobotStatus.CHARGING):
            return False, f"robot {robot.status.value}"

        if manhattan(robot.position, target) != 1:
            return False, "non-adjacent move"

        if not warehouse.is_free(target):
            return False, "target blocked"

        owner = self._reserved_cells.get(target)
        if owner and owner != robot_id:
            return False, f"cell reserved by {owner}"

        other = self._reserved_edges.get((target, robot.position))
        if other:
            return False, f"edge swap with {other}"

        return True, ""

    def gate(self, robot_id: str, target: Position) -> bool:
        """MoveGate used by RobotAgent.step; also reserves on approval."""
        ok, reason = self.validate_move(robot_id, target)

        if not ok:
            self.vetoed_moves += 1
            self.bus.publish(
                NAME,
                "move_vetoed",
                f"{robot_id} -> {target} vetoed: {reason}",
                robot=robot_id,
                target=list(target),
                reason=reason,
            )
            return False

        current = self.engine.robot(robot_id).position

        if self._reserved_cells.get(current) == robot_id:
            del self._reserved_cells[current]

        self._reserved_cells[target] = robot_id
        self._reserved_edges[(current, target)] = robot_id
        self.approved_moves += 1
        return True

    # -------------------------------------------------------- deadlocks
    def record_positions(self) -> None:
        for rid, robot in self.engine.robots.items():
            history = self._progress.get(rid)
            if history is not None:
                history.append(robot.position)

    def detect_deadlocks(self) -> list[list[str]]:
        """Detect robots that remain stuck while blocking each other."""
        stuck = []

        for rid, agent in self.robots.items():
            history = self._progress.get(rid)

            if history is None:
                continue

            if (
                len(history) == history.maxlen
                and len(set(history)) == 1
                and agent.goal is not None
                and agent.state.position != agent.goal
                and agent.state.status
                not in (RobotStatus.FAILED, RobotStatus.CHARGING)
            ):
                stuck.append(rid)

        if not stuck:
            self._deadlocked.clear()
            return []

        edges: dict[str, str] = {}

        for rid in stuck:
            path = self.robots[rid].state.path
            if not path:
                continue

            occupant = self.engine.occupied_cells(exclude=rid).get(path[0])
            if occupant:
                edges[rid] = occupant

        cycles = _find_cycles(edges)
        new_cycles = [
            cycle for cycle in cycles
            if not set(cycle) <= self._deadlocked
        ]

        for cycle in new_cycles:
            self.deadlock_count += 1
            self._deadlocked |= set(cycle)
            self.bus.publish(
                NAME,
                "deadlock",
                f"Deadlock detected among {cycle}",
                robots=cycle,
            )

        return new_cycles

    def clear_history(self, robot_ids: list[str]) -> None:
        for rid in robot_ids:
            history = self._progress.get(rid)
            if history is not None:
                history.clear()

        self._deadlocked -= set(robot_ids)

    # ----------------------------------------------------- dynamic robots
    def register_robot(self, robot_id: str) -> None:
        """Register a newly added robot for deadlock tracking."""
        self._progress[robot_id] = deque(maxlen=self.deadlock_window)


def _find_cycles(edges: dict[str, str]) -> list[list[str]]:
    seen: set[str] = set()
    cycles: list[list[str]] = []

    for start in edges:
        if start in seen:
            continue

        path: list[str] = []
        current: str | None = start
        indexes: dict[str, int] = {}

        while (
            current is not None
            and current not in seen
            and current not in indexes
        ):
            indexes[current] = len(path)
            path.append(current)
            current = edges.get(current)

        if current is not None and current in indexes:
            cycles.append(sorted(path[indexes[current]:]))

        seen.update(path)

    return cycles
