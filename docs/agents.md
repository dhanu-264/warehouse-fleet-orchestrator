# The seven agents

All agents live in `backend/app/agents/` and talk only through the event bus and each other's public methods.

| # | Agent | File | Owns | Inputs → outputs |
|---|---|---|---|---|
| 1 | Mission Planner | `mission_planner.py` | Natural language → structured plan | command text → `MissionPlan` |
| 2 | Task Allocation | `allocation.py` | Contract Net auctions, task pool | tasks, bids → assignments |
| 3 | Robot Workers ×6 | `robot.py` | Bidding, queue, task state machine | task → bid / one step per tick |
| 4 | Path Planning | `path_planning.py` | A* and CBS, planning latency | robots needing plans → paths |
| 5 | Traffic & Safety | `traffic.py` | Reservations, per-step veto, deadlocks | move requests → approve/veto |
| 6 | Recovery | `recovery.py` | Failures, blockages, battery, fault injection | world state → corrective actions |
| 7 | Monitoring | `monitoring.py` | Event log, metrics, telemetry | all bus events → metrics, log |

## 1. Mission Planner

LangGraph graph: `parse → (validate | fallback) → finalize`.

* **parse** calls the LLM only when `WFO_LLM_PROVIDER=anthropic` and an API key are set (Messages API over `httpx`, JSON-only prompt).
  Any exception (network, auth, rate limit) routes to the fallback.
* **validate** parses the JSON into `MissionPlan` and checks it against the warehouse: zones exist, dependencies point backwards,
  blocked cells are free floor cells, robot ids exist, battery 0-100. Invalid → fallback.
* **fallback** is a deterministic rule-based parser: task count (digits or words), `Zone A-D`, urgency words (priority 5) /
  "no rush" (priority 1), `N kg`, sequencing words (`then`, `after that`, …) → dependencies, `Robot N … P% battery`,
  `avoid robot N`, `central aisle … blocked` (blocks `(8..10, 9)`), explicit `blocked (x, y)`. Missing information produces a
  warning in the plan, not a guess hidden from the operator. Counts are clamped to 50.

The real-LLM path has been exercised only with injected fake LLM callables (valid JSON, fenced JSON, garbage, schema
violations, exceptions). It has **not** been run against the live API in this repository's test environment.

## 2. Task Allocation

Contract Net as described in `algorithms.md`. Also supports `submit`, dependency gating, `return_to_pool` (Recovery),
`cancel`, capped retry backoff, auction / re-auction counters.

## 3. Robot Worker Agents

Each `RobotAgent` wraps one `RobotState` (id, position, battery, payload capacity/current, task, status, path, history).
States: `IDLE, BIDDING, ASSIGNED, MOVING, PICKING, DELIVERING, CHARGING, FAILED`.
Phases: `to_pickup → to_dropoff → (next task | idle)`, or `to_charger` (resumes the interrupted phase afterwards).
Robots evaluate bids, accept tasks, execute one step per tick through the traffic gate and the engine, update battery
(move 0.5%, pick/deliver 0.2%, idle 0.01%/tick, charge +3%/tick), and announce `picked_up` / `task_completed` on the bus.
They are coordinated by the orchestrator's tick; `asyncio` is used for the real-time loop and WebSocket fan-out.

## 4. Path Planning · 5. Traffic & Safety · 6. Recovery

See `algorithms.md`. Fault-injection controls (`inject_obstacle`, `remove_obstacle`, `disable_robot`, `restore_robot`) live on the
Recovery Agent and are exposed through the REST API and dashboard.

## 7. Monitoring

Keeps a 500-entry activity log (streamed to the dashboard), and computes metrics from raw counters:
tasks completed/pending, mean completion time, throughput, fleet and per-robot utilization, idle ticks, collisions, deadlocks,
vetoed/blocked moves, replans and latency (mean, p95), plan failures, recovery actions and recovery time, auctions/re-auctions,
per-mission progress.

## Baseline vs proposed

`FleetOrchestrator(mode="baseline")` = greedy allocation + independent A* (treating other robots' cells as obstacles) +
no traffic reservations + no recovery agent (only idle parking). `components={...}` switches each piece independently
(used by `benchmarks/run_ablation.py`).
