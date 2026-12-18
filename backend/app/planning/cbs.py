"""Conflict-Based Search (Sharon et al., 2015) for multi-agent pathfinding.

High level: a best-first search over a constraint tree. Each node holds one
constraint set per agent, the paths satisfying them, and a sum-of-costs value.
Low level: time-expanded A* (see ``astar.py``).

Finished agents are treated as *staying at their goal forever*, so conflicts
with parked agents are detected up to the end of the longest path.
"""
from __future__ import annotations

import heapq
import time
from dataclasses import dataclass, field
from typing import Literal

from ..simulation.types import Position
from ..simulation.warehouse import Warehouse
from .astar import Constraints, Path, PlanningTimeout, astar

Plan = dict[str, Path]


@dataclass(frozen=True)
class Conflict:
    kind: Literal["vertex", "edge"]
    a: str
    b: str
    t: int
    # vertex: pos_a is the shared cell.  edge: a goes pos_a->pos_b, b goes pos_b->pos_a
    pos_a: Position
    pos_b: Position | None = None


@dataclass
class CBSResult:
    paths: Plan | None
    success: bool
    reason: str = ""
    expanded: int = 0
    elapsed_s: float = 0.0


@dataclass(order=True)
class _Node:
    cost: int
    n_conflicts: int
    uid: int
    constraints: dict[str, Constraints] = field(compare=False)
    paths: Plan = field(compare=False)


def position_at(path: Path, t: int) -> Position:
    return path[t] if t < len(path) else path[-1]


def find_conflicts(paths: Plan, first_only: bool = False) -> list[Conflict]:
    """Detect vertex and edge-swap conflicts between every pair of agents."""
    ids = sorted(paths)
    horizon = max((len(p) for p in paths.values()), default=0)
    out: list[Conflict] = []
    for i, a in enumerate(ids):
        for b in ids[i + 1 :]:
            pa, pb = paths[a], paths[b]
            for t in range(horizon):
                a_t, b_t = position_at(pa, t), position_at(pb, t)
                if a_t == b_t:
                    out.append(Conflict("vertex", a, b, t, a_t))
                    if first_only:
                        return out
                    continue
                a_n, b_n = position_at(pa, t + 1), position_at(pb, t + 1)
                if a_t == b_n and b_t == a_n:
                    out.append(Conflict("edge", a, b, t, a_t, b_t))
                    if first_only:
                        return out
    return out


def sum_of_costs(paths: Plan) -> int:
    total = 0
    for p in paths.values():
        # trailing waits at the goal do not count
        end = len(p) - 1
        while end > 0 and p[end] == p[end - 1]:
            end -= 1
        total += end
    return total


def _constraints_from(conflict: Conflict) -> tuple[tuple[str, Constraints], tuple[str, Constraints]]:
    ca, cb = Constraints(), Constraints()
    if conflict.kind == "vertex":
        ca.vertex.add((conflict.pos_a, conflict.t))
        cb.vertex.add((conflict.pos_a, conflict.t))
    else:
        assert conflict.pos_b is not None
        # a: pos_a -> pos_b at t   |   b: pos_b -> pos_a at t
        ca.edge.add((conflict.pos_a, conflict.pos_b, conflict.t))
        cb.edge.add((conflict.pos_b, conflict.pos_a, conflict.t))
    return (conflict.a, ca), (conflict.b, cb)


def _merge(base: Constraints, extra: Constraints) -> Constraints:
    out = base.copy()
    out.vertex |= extra.vertex
    out.edge |= extra.edge
    return out


def cbs_plan(
    wh: Warehouse,
    starts: dict[str, Position],
    goals: dict[str, Position],
    *,
    timeout_s: float = 2.0,
    max_nodes: int = 5000,
    max_t: int = 200,
    initial_constraints: dict[str, Constraints] | None = None,
) -> CBSResult:
    """Plan collision-free paths for all agents. Never raises; failure is reported."""
    t0 = time.monotonic()
    deadline = t0 + timeout_s
    agents = sorted(starts)
    base = {a: (initial_constraints or {}).get(a, Constraints()).copy() for a in agents}

    def low_level(agent: str, cons: Constraints) -> Path | None:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise PlanningTimeout("CBS time budget exhausted")
        return astar(wh, starts[agent], goals[agent], cons, max_t=max_t, timeout_s=remaining)

    def done(res: CBSResult) -> CBSResult:
        res.elapsed_s = time.monotonic() - t0
        return res

    if len(set(starts.values())) != len(starts):
        return done(CBSResult(None, False, "agents share a start cell"))
    if len(set(goals.values())) != len(goals):
        return done(CBSResult(None, False, "agents share a goal cell"))

    try:
        root_paths: Plan = {}
        for a in agents:
            p = low_level(a, base[a])
            if p is None:
                return done(CBSResult(None, False, f"no individual path for {a}"))
            root_paths[a] = p
        uid = 0
        root = _Node(sum_of_costs(root_paths), len(find_conflicts(root_paths)), uid, base, root_paths)
        heap = [root]
        expanded = 0
        while heap:
            if expanded >= max_nodes:
                return done(CBSResult(None, False, "node limit reached", expanded))
            if time.monotonic() > deadline:
                return done(CBSResult(None, False, "timeout", expanded))
            node = heapq.heappop(heap)
            expanded += 1
            conflicts = find_conflicts(node.paths, first_only=True)
            if not conflicts:
                return done(CBSResult(node.paths, True, "ok", expanded))
            for agent, extra in _constraints_from(conflicts[0]):
                cons = dict(node.constraints)
                cons[agent] = _merge(node.constraints[agent], extra)
                new_path = low_level(agent, cons[agent])
                if new_path is None:
                    continue
                paths = dict(node.paths)
                paths[agent] = new_path
                uid += 1
                heapq.heappush(
                    heap,
                    _Node(sum_of_costs(paths), len(find_conflicts(paths)), uid, cons, paths),
                )
        return done(CBSResult(None, False, "search space exhausted", expanded))
    except PlanningTimeout:
        return done(CBSResult(None, False, "timeout"))
