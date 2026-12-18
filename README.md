# Autonomous Multi-Robot Warehouse Fleet Orchestrator

A multi-agent simulation of six autonomous mobile robots (AMRs) that take natural-language warehouse instructions, auction tasks
among themselves, plan collision-free routes, survive obstacles and robot failures, and stream everything to a live control
dashboard. It runs on a laptop: no GPU, no hardware, and the LLM is optional.

**Design rule:** the LLM may *plan missions*; it never controls motion. Deterministic algorithms (A\*, CBS) plan paths and every
single step is re-validated by a Traffic & Safety agent and the physics engine.

![Live demo: robots moving, a robot failure and an obstacle, with narration and commentary](docs/demo.gif)

## Features

- **Seven agents** — Mission Planner (LangGraph + optional LLM, rule-based fallback), Task Allocation (Contract Net),
  six Robot Workers, Path Planning (A\*, CBS), Traffic & Safety, Recovery, Monitoring
- **Contract Net bidding** on distance, battery, payload, workload, priority and estimated completion; infeasible bids rejected
- **CBS multi-agent pathfinding** with vertex + edge-swap conflicts, time-expanded A\*, planning timeout and safe failure
- **Dynamic replanning** for obstacles, failures, blocked routes and deadlocks; **fault injection** from API and UI
- **Deterministic simulation** (seeded) on a 20×20 grid: shelves, walls, pickups, 4 delivery zones, 6 chargers, battery model
- **One-click live demo** with on-screen narration, plain-English live commentary, robot trails and delivery/failure effects on the map
- **FastAPI** REST + WebSocket telemetry, **SQLAlchemy/SQLite** history, **React + TypeScript** canvas dashboard
- **Benchmark and ablation harness** with paired bootstrap statistics and Matplotlib charts; **110 pytest tests**

## Architecture

```mermaid
flowchart LR
  U[Operator text] --> MP[Mission Planner<br/>LangGraph + optional LLM]
  MP -->|validated plan| TA[Task Allocation<br/>Contract Net]
  TA <-->|announce / bids| R[Robot Workers x6]
  R --> PP[Path Planning<br/>A* + CBS]
  PP --> TS[Traffic & Safety]
  TS -->|approved step| SIM[Simulation engine<br/>physics validation]
  RC[Recovery] -.failures, blockages,<br/>low battery.-> TA
  RC -.replan.-> PP
  SIM --> MON[Monitoring]
  MON -->|telemetry| API[FastAPI<br/>REST + WebSocket]
  API --> UI[React dashboard]
  API --> DB[(SQLite)]
```

More detail: [architecture](docs/architecture.md) · [algorithms](docs/algorithms.md) · [agents](docs/agents.md).

## Technology stack

Python 3.11+ · FastAPI · Pydantic v2 · asyncio · SQLAlchemy 2 + SQLite · LangGraph · NumPy · Matplotlib · pytest ·
React 18 · TypeScript · Vite · Canvas 2D · Docker

## Quick start

One command (macOS/Linux) — creates the virtualenv, installs dependencies, builds the dashboard, picks a free port and opens the live demo:

```bash
./run.sh
```

Or manually:

```bash
pip install -r requirements.txt
cd frontend && npm install && npm run build && cd ../backend
uvicorn app.main:app --port 8000          # dashboard + API at http://localhost:8000
```

Development mode, Docker and configuration: [setup guide](docs/setup_guide.md).
Optional LLM planning: set `WFO_LLM_PROVIDER=anthropic` and `WFO_ANTHROPIC_API_KEY` — otherwise the deterministic planner is used.

```bash
cd backend && python -m pytest -q          # 110 tests
```

## Demo

Press **🎬 Live demo** (or open `/?demo=1`). It resets the simulation and runs a narrated scenario: a 5-task urgent mission with a low-battery
robot and a blocked aisle, then **a robot breaking down mid-delivery** (its task is re-auctioned), a second mission, **an obstacle dropped on a
planned route** (the robot replans), and finally the robot being restored. A banner explains each step, the *Live commentary* panel narrates
every auction, pickup and delivery, and the map shows fading trails, task labels and delivery/failure pulses. The demo is deterministic and
ends with a summary line computed from the real metrics.

To drive it yourself instead, submit `Transport five urgent packages to Zone C. Robot 2 has only 15% battery. The central aisle is blocked.` and press Start.
The planner extracts 5 priority-5 tasks for Zone C, blocks the central aisle, and marks R02 at 15%; the auction skips R02,
CBS routes around the blockage and each other, and the log shows every decision. Then disable a robot mid-delivery or drop
obstacles on its route and watch re-auction and replanning. Scripted versions live in [`scenarios/`](scenarios/).

| Idle | Faults injected |
|---|---|
| ![idle](docs/screenshots/01-idle.png) | ![faults](docs/screenshots/03-faults.png) |

## Benchmark results

100 seeded episodes per scenario per system, identical scenarios for both systems, 18 tasks per episode.
Baseline = greedy nearest robot + independent A\* + basic obstacle handling. Proposed = Contract Net + CBS + traffic
reservations + replanning + recovery. Values are means; full tables with 95% bootstrap CIs and paired differences are in
[docs/experiments.md](docs/experiments.md), per-component effects in [docs/ablation.md](docs/ablation.md).

| Metric | Nominal: Baseline → Proposed | Stress: Baseline → Proposed |
|---|---|---|
| Task completion rate | 0.995 → 1.000 | 0.975 → 0.997 |
| Avg task completion time (ticks) | 86.0 → 49.2 | 101.8 → 72.2 |
| Makespan (ticks) | 258 → 126 | 393 → 212 |
| Throughput (tasks / 100 ticks) | 8.0 → 14.4 | 5.7 → 9.4 |
| Blocked / vetoed moves | 133 → 3.3 | 259 → 3.7 |
| Robots stranded with empty battery (per episode) | 0.30 → 0.00 | 0.65 → 0.00 |
| Mean replanning latency (ms) | 0.28 → 7.8 | 0.28 → 5.1 |
| Deadlocks (per episode) | 0.00 → 0.00 | 0.00 → 0.02 |
| Collisions | 0 → 0 | 0 → 0 |

![Stress comparison](benchmarks/results/charts/comparison_stress.png)

**How to read this (please):**

- These are results from *this simulator, this layout and these scenario distributions* — not evidence about real warehouses.
  The stress scenario (random 20–100% starting battery, 0–3 obstacles, 50% chance of one permanent robot failure) was designed by
  us and is deliberately hostile to a battery-blind baseline.
- **Collisions are 0 for both systems by construction**: both run on the same physics engine that rejects illegal moves. The informative
  safety number is *blocked move attempts*.
- The baseline's incomplete episodes are mostly robots **running out of battery**, not deadlocks.
- The gain comes from several components at once. The ablation shows Contract Net (which also enables a 2-deep task queue) mainly
  cuts completion time, CBS + traffic mainly removes blocked moves and strandings, they are complementary, and Recovery matters
  only under faults. In the stress scenario, CBS + traffic *without* recovery completed fewer tasks than the baseline.
- The proposed system's replanning is roughly 18–28× slower per call (about 5–8 ms vs 0.3 ms) — still tiny next to a 1 s tick.
- The proposed system hit a deadlock in 2 of 100 stress episodes (seeds 1058 and 1095; none in nominal). Both episodes still completed every task after the joint replan.
- *Robot utilization* counts status, not productive work, and is therefore omitted from the table above.

## API

REST: `POST /missions`, `GET /missions`, `GET /robots`, `GET /robots/{id}`, `POST /robots/{id}/disable|restore`,
`POST /simulation/start|stop|step|reset|obstacle`, `POST /demo/start|stop`, `GET /warehouse/map`, `GET /metrics`, `GET /events`, `GET /health`.
WebSocket: `/ws/telemetry` (robots, battery, status, tasks, paths, missions, obstacles, agent logs, metrics).
Full reference: [docs/api_documentation.md](docs/api_documentation.md); Swagger UI at `/docs`.

## Project layout

```
backend/app/   simulation/ planning/ agents/ services/ models/ database/ api/ utils/
backend/tests/ 110 tests: simulation, A*, CBS, allocation, agents, recovery, API, scenarios
frontend/src/  components/ pages/ hooks/ services/ types/
benchmarks/    episode.py run_benchmark.py run_ablation.py results/
scenarios/     scripted JSON scenarios (run by tests)      docs/   architecture, algorithms, agents, API, setup, experiments
```

## Known limitations

- Unit-time 4-connected moves; one package at a time; single pickup→dropoff tasks.
- A failed robot blocks its cell (even a pickup station) until restored; tasks needing that station wait. No alternate-station rerouting.
- The live-LLM path is tested only with injected fake LLM callables, not against the real API.
- The Docker image was not built in the development sandbox (no Docker daemon); the equivalent non-Docker steps were run.
- The frontend has been verified by a TypeScript build and a scripted headless-browser run, not by a component test suite.
- No authentication; the app keeps a single global simulation.

## Future improvements

Rolling-horizon / windowed CBS and ECBS for larger fleets · multi-package carrying and pickup-delivery chaining ·
alternate-station rerouting · human-in-the-loop approvals for LLM plans · 8-connected and kinodynamic motion ·
persistent multi-simulation sessions with auth · frontend component and visual-regression tests · React Three Fiber 3D view.

## License

MIT (add a LICENSE file before publishing).
