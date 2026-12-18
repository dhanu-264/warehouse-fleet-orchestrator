# Architecture

## Principle: LLM reasons, algorithms move

```
 operator text ──► Mission Planner (LangGraph, optional LLM, rule-based fallback)
                         │  validated JSON plan (tasks, priorities, constraints)
                         ▼
                  Task Allocation (Contract Net)  ◄── bids ──  Robot Worker Agents ×6
                         │ assignments                              │ one step / tick
                         ▼                                          ▼
                  Path Planning (A*, CBS) ──► Traffic & Safety ──► Simulation Engine (physics)
                         ▲                          │ vetoes              │ authoritative state
                         │ replan requests          ▼                     ▼
                     Recovery Agent  ◄── failures, blockages, low battery, deadlocks
                                                                          │
                              Monitoring Agent ◄── event bus (all agents) ┘
                                      │ telemetry
                                      ▼
                         FastAPI  ──REST/WebSocket──►  React dashboard
                                      │
                                   SQLite (history)
```

The LLM never sees coordinates of robots and never issues motion. Its only output is a `MissionPlan`
(Pydantic model); anything that fails schema or physical validation is discarded and replaced by the
deterministic planner. Robot motion is produced by A*/CBS and **re-validated at every step**
by the Traffic Agent and again by the simulation engine.

## Layers of safety (defence in depth)

| Layer | Component | What it checks |
|---|---|---|
| 1 | CBS | Plans are conflict-free (vertex + edge swap) at plan time |
| 2 | Traffic & Safety Agent | Per-step reservations: cell not reserved, no edge swap, robot not failed/charging |
| 3 | Simulation engine | Adjacent, in bounds, no shelf/wall/obstacle/dead robot, cell not occupied, battery sufficient |
| 4 | Collision safety net | Counts any shared cell per tick (`collision_count`); should always be 0 |

## Runtime model

* One `FleetOrchestrator` owns the engine, the event bus and all seven agents; `tick()` is synchronous and deterministic.
* Tick order: traffic reservations reset → recovery (failures, blocked routes, battery, parking) → allocation round →
  (re)planning for robots flagged `needs_plan` → robots step in id order → engine physics (charging, idle drain) →
  deadlock detection → monitoring / mission bookkeeping → hooks (DB recorder).
* `asyncio` drives the real-time loop (`_loop`) at `speed` ticks/second and broadcasts telemetry to WebSocket clients.
  Benchmarks call `tick()` directly and run as fast as the CPU allows.
* Agents communicate through a synchronous in-process `EventBus` (publish/subscribe). The Monitoring Agent subscribes to `*`.
* Live state is in memory; history is written to SQLite in batches (`Recorder`, every 10 ticks and on stop/reset).

## Determinism

All randomness comes from seeds (`WFO_SEED`, benchmark seeds). Allocation ties break on robot id, robots step in id order,
and CBS is deterministic, so the same seed yields identical runs (covered by tests).

## Module map

```
backend/app/
  simulation/  types, warehouse (grid), clock, engine (state + physics)
  planning/    astar.py, cbs.py
  agents/      mission_planner, allocation, robot, path_planning, traffic, recovery, monitoring
  services/    event_bus, orchestrator
  models/      domain.py (Task, Bid, Mission, MissionPlan), api.py (request schemas)
  database/    models, session, recorder
  api/         routes, state       main.py (app factory)   utils/scenario_runner.py
```

## Live demo

`services/demo.py` is a tick-keyed script (mission → auction → robot failure → second mission → obstacle → restore). Fault targets are chosen
from live state (a robot that is actually mid-aisle and busy; a cell actually on a planned route that does not wall off any station), so every
fault is visible and recoverable. Narration goes on the event bus as agent `Demo` and in telemetry as `demo`. The script is deterministic and tested.

## Known simplifications

* Four-directional unit-time moves; one package carried at a time; each task is pickup → dropoff.
* A robot that fails keeps occupying its cell (impassable) until restored — including a pickup station.
  Tasks needing that station wait; the Recovery Agent does not re-route to another station.
* When a robot fails while carrying a package, the package is treated as re-stageable at its pickup (re-shipment).
* An operator-reported battery level in a mission command ("Robot 2 has only 15% battery") is applied to the simulated robot
  as a sensor override.
