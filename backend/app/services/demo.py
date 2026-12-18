"""Scripted live demo: drives missions and faults while narrating each step.

The script is keyed on simulation ticks (so it behaves identically at any speed)
and chooses its fault targets from the *live* state (a robot that is actually
mid-delivery, a cell that is actually on a planned route), so every fault has a
visible effect. Narration is published on the event bus as agent ``Demo`` and
exposed in telemetry under ``demo``.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Callable

from ..models.domain import TaskStatus
from ..simulation.types import CellType, RobotStatus

if TYPE_CHECKING:  # pragma: no cover
    from .orchestrator import FleetOrchestrator

MISSION_1 = "Transport five urgent packages to Zone C. Robot 2 has only 15% battery. The central aisle is blocked."
MISSION_2 = "Move 4 packages to zone A and zone D"
GIVE_UP_AFTER = 12     # ticks a step may wait for its precondition before being skipped


@dataclass
class Step:
    tick: int
    name: str
    text: str


STEPS = [
    Step(0, "mission1", "Operator sends: “" + MISSION_1 + "” The Mission Planner turns it into 5 urgent tasks, "
                        "blocks the central aisle and notes that R02 is nearly flat."),
    Step(6, "auction", "Robots bid for each task (distance, battery, payload, workload). The best bids win, and CBS plans "
                       "conflict-free routes — those are the dashed lines."),
    Step(14, "disable", "FAULT 1: a robot breaks down mid-delivery."),
    Step(26, "mission2", "A second mission arrives: “" + MISSION_2 + "” — more traffic in the aisles."),
    Step(34, "obstacle", "FAULT 2: an obstacle appears on a planned route."),
    Step(60, "restore", "Recovery: the technician restores the broken robot and clears the obstacle."),
]


class DemoScript:
    def __init__(self, orch: "FleetOrchestrator") -> None:
        self.orch = orch
        self.active = False
        self.finished = False
        self.idx = 0
        self.start_tick = 0
        self.message = ""
        self.victim: str | None = None
        self.obstacle: tuple[int, int] | None = None
        self._waited = 0
        self._handlers: dict[str, Callable[[], str | None]] = {
            "mission1": self._mission1, "auction": lambda: None, "disable": self._disable,
            "mission2": self._mission2, "obstacle": self._obstacle, "restore": self._restore,
        }

    # ------------------------------------------------------------ control
    def start(self) -> None:
        self.active, self.finished, self.idx, self._waited = True, False, 0, 0
        self.victim = self.obstacle = None
        self.start_tick = self.orch.engine.clock.tick
        self._say("Live demo started — watch the map, the commentary feed and the agent log.", step=-1)

    def stop(self) -> None:
        if self.active:
            self.active = False
            self._say("Demo stopped.", step=self.idx)

    def to_dict(self) -> dict:
        return {"active": self.active, "finished": self.finished, "step": self.idx, "total": len(STEPS) + 1,
                "message": self.message}

    # --------------------------------------------------------------- tick
    def before_tick(self) -> None:
        if not self.active:
            return
        elapsed = self.orch.engine.clock.tick - self.start_tick
        while self.idx < len(STEPS) and STEPS[self.idx].tick <= elapsed:
            step = STEPS[self.idx]
            note = self._handlers[step.name]()
            if note is None and step.name in ("disable", "obstacle"):
                self._waited += 1                 # precondition not met yet: retry next tick
                if self._waited <= GIVE_UP_AFTER:
                    return
                note = "(skipped: no suitable target right now)"
            self._waited = 0
            text = step.text if step.name not in ("disable", "obstacle") else f"{step.text} {note}"
            self._say(text, step=self.idx)
            self.idx += 1
        if self.idx >= len(STEPS) and self.orch.all_done():
            self._finish()

    def _finish(self) -> None:
        m = self.orch.metrics()
        self.active, self.finished = False, True
        self._say(f"Demo complete: {m['tasks_completed']}/{m['tasks_total']} tasks delivered in {m['tick']} ticks, "
                  f"{m['collision_count']} collisions, {m['deadlock_count']} deadlocks, "
                  f"avg completion {m['avg_completion_time']:.0f} ticks.", step=len(STEPS))

    def _say(self, text: str, step: int) -> None:
        self.message = text
        self.orch.bus.publish("Demo", "demo_step", text, step=step)

    # ------------------------------------------------------------ actions
    def _mission1(self) -> str | None:
        self.orch.submit_mission(MISSION_1)
        return ""

    def _mission2(self) -> str | None:
        self.orch.submit_mission(MISSION_2)
        return ""

    def _disable(self) -> str | None:
        """Fail a robot that is mid-aisle and busy (not parked on a station, which would block it)."""
        wh = self.orch.engine.warehouse
        for rid, a in sorted(self.orch.robots.items()):
            s = a.state
            if (a.queue and s.status in (RobotStatus.MOVING, RobotStatus.ASSIGNED) and s.path
                    and wh.cell(s.position) == CellType.FLOOR):
                tid = a.active_task.id if a.active_task else "its task"
                if self.orch.disable_robot(rid):
                    self.victim = rid
                    return f"{rid} stopped while on {tid}; Recovery returns the task for re-auction."
        return None

    def _obstacle(self) -> str | None:
        wh = self.orch.engine.warehouse
        occupied = set(self.orch.engine.occupied_cells())
        for rid, a in sorted(self.orch.robots.items()):
            if a.state.status == RobotStatus.FAILED:
                continue
            for cell in a.state.path[3:]:
                if wh.cell(cell) != CellType.FLOOR or cell in occupied or not wh.is_free(cell):
                    continue
                wh.dynamic_obstacles.add(cell)
                reach = wh.reachable(wh.chargers[0])
                wh.dynamic_obstacles.discard(cell)
                if not all(p in reach for p in wh.chargers + wh.pickups + wh.deliveries):
                    continue                       # never wall off a station
                if self.orch.inject_obstacle(cell):
                    self.obstacle = cell
                    return f"Blocked cell {cell} on {rid}'s route — watch it replan."
        return None

    def _restore(self) -> str | None:
        parts = []
        if self.victim and self.orch.restore_robot(self.victim):
            parts.append(f"{self.victim} restored")
        if self.obstacle and self.orch.clear_obstacle(self.obstacle):
            parts.append(f"obstacle at {self.obstacle} cleared")
        return ", ".join(parts) or ""


def pending_tasks(orch: "FleetOrchestrator") -> int:  # helper for tests/telemetry
    return sum(1 for t in orch.tasks.values() if t.status != TaskStatus.DONE)
