"""A* on the (x, y, t) space-time graph with a Manhattan heuristic.

Constraints come from :class:`Constraints` and cover vertex constraints,
edge (swap) constraints, and a "goal-blocked-from" time so a robot parked on
its goal is not required to leave but others may not cross it afterwards.
"""
from __future__ import annotations

import heapq
import time
from dataclasses import dataclass, field

from ..simulation.types import DIRECTIONS_4, Position, manhattan
from ..simulation.warehouse import Warehouse

Path = list[Position]  # index = timestep


@dataclass
class Constraints:
    """Per-agent constraints used by A* (and produced by CBS)."""

    vertex: set[tuple[Position, int]] = field(default_factory=set)
    # (from, to, t): moving from->to between t and t+1 is forbidden
    edge: set[tuple[Position, Position, int]] = field(default_factory=set)

    def copy(self) -> "Constraints":
        return Constraints(set(self.vertex), set(self.edge))

    def max_time(self) -> int:
        times = [t for _, t in self.vertex] + [t for _, _, t in self.edge]
        return max(times, default=0)


class PlanningTimeout(Exception):
    pass


def astar(
    wh: Warehouse,
    start: Position,
    goal: Position,
    constraints: Constraints | None = None,
    *,
    max_t: int = 200,
    timeout_s: float | None = None,
    static_blocked: set[Position] | None = None,
) -> Path | None:
    """Return a time-indexed path ``[start, ..., goal]`` or ``None``.

    Waiting in place is a legal action. The search only accepts the goal once
    ``t`` exceeds every later vertex constraint on the goal cell, so the agent
    never "arrives" just before someone forces it out.
    """
    c = constraints or Constraints()
    blocked = static_blocked or set()
    if not wh.is_free(start) and start != goal:
        # start may be on a cell that became blocked; allow leaving it
        pass
    if goal in blocked or not wh.is_free(goal):
        return None
    # Cheap O(cells) reachability pre-check. Without it, an unreachable goal makes the
    # space-time search exhaust every (cell, t) state up to max_t. Constraints can only
    # delay an agent, never make an unreachable goal reachable, so this is exact.
    if not _spatially_reachable(wh, start, goal, blocked):
        return None
    deadline = None if timeout_s is None else time.monotonic() + timeout_s
    goal_last_block = max((t for (p, t) in c.vertex if p == goal), default=-1)

    counter = 0
    open_heap: list[tuple[int, int, int, Position]] = []
    h0 = manhattan(start, goal)
    heapq.heappush(open_heap, (h0, h0, counter, (start, 0)))  # type: ignore[arg-type]
    came: dict[tuple[Position, int], tuple[Position, int] | None] = {(start, 0): None}
    g_cost: dict[tuple[Position, int], int] = {(start, 0): 0}

    if (start, 0) in c.vertex:
        return None

    while open_heap:
        if deadline is not None and time.monotonic() > deadline:
            raise PlanningTimeout("A* exceeded time budget")
        _, _, _, node = heapq.heappop(open_heap)
        pos, t = node  # type: ignore[misc]
        if pos == goal and t > goal_last_block:
            return _reconstruct(came, (pos, t))
        if t >= max_t:
            continue
        for nxt in _successors(wh, pos, blocked):
            nt = t + 1
            if (nxt, nt) in c.vertex or (pos, nxt, t) in c.edge:
                continue
            state = (nxt, nt)
            ng = nt
            if state in g_cost and g_cost[state] <= ng:
                continue
            g_cost[state] = ng
            came[state] = (pos, t)
            counter += 1
            h = manhattan(nxt, goal)
            heapq.heappush(open_heap, (ng + h, h, counter, state))  # type: ignore[arg-type]
    return None


def _spatially_reachable(wh: Warehouse, start: Position, goal: Position, blocked: set[Position]) -> bool:
    if start == goal:
        return True
    seen = {start}
    stack = [start]
    while stack:
        cur = stack.pop()
        for dx, dy in DIRECTIONS_4:
            q = (cur[0] + dx, cur[1] + dy)
            if q in seen or q in blocked or not wh.is_free(q):
                continue
            if q == goal:
                return True
            seen.add(q)
            stack.append(q)
    return False


def _successors(wh: Warehouse, pos: Position, blocked: set[Position]):
    yield pos  # wait
    for dx, dy in DIRECTIONS_4:
        q = (pos[0] + dx, pos[1] + dy)
        if q not in blocked and wh.is_free(q):
            yield q


def _reconstruct(came, node) -> Path:
    out: Path = []
    cur = node
    while cur is not None:
        out.append(cur[0])
        cur = came[cur]
    out.reverse()
    return out


def shortest_path(wh: Warehouse, start: Position, goal: Position, **kw) -> Path | None:
    """Unconstrained single-robot A* (used for cost estimates and baselines)."""
    return astar(wh, start, goal, None, **kw)
