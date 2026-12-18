# API documentation

Base URL: `http://localhost:8000` · Interactive docs (Swagger UI): `/docs` · OpenAPI: `/openapi.json`.
Errors are JSON `{"detail": "..."}`: `404` unknown robot, `409` state conflict, `422` validation failure.

## REST

| Method & path | Body | Response / notes |
|---|---|---|
| `POST /missions` | `{"command": str (1-1000 chars)}` | `201` `{mission, plan, tasks}`. `plan.source` is `llm` or `fallback`; `plan.warnings` lists anything assumed or rejected. Applies reported constraints (blocked cells, low battery). |
| `GET /missions` | — | Missions with summary, source, warnings and their tasks |
| `GET /tasks` | — | All tasks (status, priority, assignment, ticks) |
| `GET /robots` | — | The six robots (position, battery, payload, status, task, path, queue) |
| `GET /robots/{id}` | — | One robot + last 200 positions + completed task ids. Ids are case-insensitive. |
| `POST /robots/{id}/disable` | — | Fault injection; `409` if already failed |
| `POST /robots/{id}/restore` | — | Returns the robot to service; `409` if not failed |
| `POST /simulation/start` | `{"speed": 0-100 ticks/s}` (optional) | Starts the async loop |
| `POST /simulation/stop` | — | Stops the loop and flushes history to SQLite |
| `POST /simulation/step` | `{"ticks": 1-1000}` | Manual stepping; `409` while running |
| `POST /simulation/reset` | `{"seed": int?, "mode": "proposed"\|"baseline"?}` | New world; switching `mode` swaps the agents |
| `POST /simulation/obstacle` | `{"x","y","action": "add"\|"remove"}` | `409` for shelf/wall/station/robot/duplicate; `422` outside the grid |
| `POST /demo/start` | `{"speed": 0-50 ticks/s}` (optional, default 4) | Resets to a fresh proposed-mode world (seed 42) and runs the narrated scenario live. Progress is in the telemetry `demo` field. |
| `POST /demo/stop` | — | Stops the demo and the simulation loop |
| `GET /warehouse/map` | — | Grid size, shelves, walls, pickups, delivery zones, chargers, obstacles |
| `GET /metrics` | — | Live performance metrics (see below) |
| `GET /events?limit=&kind=` | — | Event history from SQLite for the current run |
| `GET /experiments` | — | Benchmark rows stored in the database |
| `GET /health` | — | `{"status": "ok"}` |

### Example

```bash
curl -X POST localhost:8000/missions -H 'content-type: application/json' \
  -d '{"command": "Transport five urgent packages to Zone C. Robot 2 has only 15% battery. The central aisle is blocked."}'
curl -X POST localhost:8000/simulation/start -H 'content-type: application/json' -d '{"speed": 10}'
curl localhost:8000/metrics
```

### Metrics fields

`tick, tasks_total, tasks_completed, tasks_pending, avg_completion_time, throughput_per_100_ticks, fleet_utilization,
robot_utilization{}, idle_ticks{}, collision_count, deadlock_count, vetoed_moves, blocked_move_attempts, replans,
replanning_latency_ms, replanning_latency_p95_ms, plan_failures, recovery_actions, failure_recovery_time, auctions,
reauctions, missions{}, mode`.

## WebSocket `WS /ws/telemetry`

On connect the server sends one frame whose `events` holds the last 100 log lines; afterwards a frame is sent every tick while
the simulation runs and after every state-changing REST call. Later frames carry only *new* events.

```jsonc
{
  "type": "telemetry", "tick": 87, "running": true, "speed": 10.0, "mode": "proposed",
  "demo": {"active": true, "finished": false, "step": 2, "total": 7, "message": "FAULT 1: a robot breaks down ..."},
  "robots": [{"id": "R01", "position": [11, 0], "battery": 90.2, "payload": 0.0, "payload_capacity": 10.0,
              "payload_utilization": 0.0, "status": "IDLE", "current_task": null,
              "path": [[11, 1]], "queue": [], "phase": "idle"}],
  "obstacles": [[8, 9], [9, 9]],
  "tasks": [{"id": "T001", "status": "DONE", "priority": 5, "assigned_to": "R01", "...": "..."}],
  "missions": [{"id": "M001", "status": "COMPLETED", "task_ids": ["T001"], "summary": "...", "source": "fallback"}],
  "events": [{"tick": 52, "agent": "TaskAllocation", "kind": "task_assigned", "message": "...", "data": {}}],
  "metrics": { "...": "same as GET /metrics" }
}
```

## Database (SQLite via SQLAlchemy)

`robots`, `missions`, `tasks`, `task_assignments` (winning robot, cost, all bids), `warehouse_events`, `experiment_results`.
Rows are keyed by a per-run id; history is flushed every 10 ticks and on stop/reset. Benchmarks write `experiment_results`
to `benchmarks/results/experiments.db`.
