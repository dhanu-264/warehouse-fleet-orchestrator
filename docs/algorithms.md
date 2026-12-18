# Algorithms

## A* on the space-time graph (`planning/astar.py`)

State = `(cell, t)`. Actions = wait or move to one of 4 neighbours, each costing 1 tick. Heuristic = Manhattan distance
(admissible and consistent for unit-cost 4-connected moves). Constraints (from CBS):

* **vertex** `(cell, t)` — agent may not be in `cell` at time `t`
* **edge** `(a, b, t)` — agent may not move `a→b` between `t` and `t+1` (used for swap conflicts)

The goal is accepted only at times after the last vertex constraint on the goal cell, so an agent never "arrives" and is then
forced out. A planning timeout (`timeout_s`) raises `PlanningTimeout`; `max_t` bounds the horizon.
Before the search, an O(cells) BFS rejects unreachable goals — without it, an unreachable goal makes the space-time search
exhaust every `(cell, t)` state (this took a test run from 2 s to 105 s before the fix).

## Conflict-Based Search (`planning/cbs.py`)

Two-level search (Sharon et al.):

1. **High level** — best-first over a constraint tree; node cost = sum of costs (trailing waits excluded), ties broken by the
   number of remaining conflicts.
2. **Low level** — space-time A* per agent under its own constraints.

Conflict detection (`find_conflicts`) checks every agent pair for every timestep up to the longest path; agents that finish
are treated as **parked at their goal forever**:

* *vertex conflict* — `pos_a(t) == pos_b(t)`
* *edge-swap conflict* — `pos_a(t) == pos_b(t+1)` and `pos_b(t) == pos_a(t+1)`

The first conflict is split into two children, each adding the corresponding constraint to one agent. CBS never raises on
failure: it returns `CBSResult(success=False, reason=...)` for timeout, node limit, shared start/goal or no individual path.
When CBS fails, `PathPlanningAgent` degrades to independent A* and the Traffic Agent still validates every step.

Agents that cannot be planned jointly because they share a goal cell are *deferred*: they hold their current cell (as static
agents, so others route around them) and are retried each tick.

**Dynamic replanning.** `needs_plan` is raised by: a new task phase, 3 consecutive vetoed/blocked moves, an obstacle on the
remaining path, a failure/restore/obstacle-cleared event, or a deadlock. The planner then re-solves for the affected robots
and applies the joint solution to every robot with a goal.

## Contract Net Protocol (`agents/allocation.py`, `agents/robot.py`)

Per ready task (priority desc, then age): **announce → bid → evaluate → award**.

Robots decline (no bid) when: failed, excluded for this task, queue full (max 2), payload > capacity, goal unreachable, or
battery after `backlog + pickup + delivery + return-to-nearest-charger` would fall below 8%. The allocator re-validates every
bid (defence in depth).

```
cost = est_completion + battery_penalty + workload_penalty
est_completion   = queued_backlog + d(start, pickup) + d(pickup, dropoff) + 2
battery_penalty  = 0.5 * max(0, 40 - battery_after_%)
workload_penalty = 5 * queue_length / task_priority          # urgent tasks tolerate busier robots
```

Distances are true A* path lengths (not Manhattan). Lowest cost wins; ties break on robot id. Tasks nobody can serve stay
`PENDING` and are retried with a capped backoff (1..5 ticks). Tasks with unmet dependencies are not announced.

Priority influences *auction order* and the workload term; it does not change which robot wins on distance/battery alone.

## Baseline allocator

`GreedyAllocationAgent`: nearest (Manhattan) robot that is idle with an empty queue, ignoring battery and workload.

## Traffic & Safety (`agents/traffic.py`)

Per-tick reservation table: every robot's cell is reserved at tick start; an approved move releases the mover's old cell
(a follower processed later in the same tick may take it) and reserves the target cell and directed edge. Moves are vetoed
for reserved cells, edge swaps, non-adjacent targets, blocked targets, failed/charging robots.

**Deadlock detection:** robots with a goal that have not changed cell for 12 ticks form a wait-for graph
(robot → occupant of its next cell). Cycles are deadlocks; they are counted once and resolved by joint replanning.

## Recovery (`agents/recovery.py`)

| Trigger | Action |
|---|---|
| Robot `FAILED` with queued work | Drain queue → return tasks to pool excluding that robot → request replans; measure ticks until reassignment |
| Obstacle on a robot's remaining path | Flag replan |
| Goal unreachable for 5 consecutive ticks | Return the task to the pool |
| Battery ≤ 20% and not carrying | Return queued tasks, send robot to nearest free charger |
| Idle robot on a pickup/delivery cell (or not full on a non-charger) | Park at a free charger |
| Deadlock | Replan the involved robots jointly |
