# Setup guide

Requirements: Python 3.11+ (developed and tested on 3.13), Node 18+ (tested on 22). No GPU, no robot hardware.

## Fastest way (macOS / Linux)

```bash
./run.sh              # sets everything up, picks a free port, opens the narrated live demo
NODEMO=1 ./run.sh     # open the plain dashboard instead
PORT=9000 ./run.sh    # preferred port (the next free one is used if it is busy)
```

Requires Python 3.11+ and Node 18+ on the PATH.

## Backend

```bash
cd warehouse-fleet-orchestrator
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
cd backend
uvicorn app.main:app --reload --port 8000        # API + WebSocket on :8000, docs at /docs
```

## Frontend (development)

```bash
cd frontend
npm install
npm run dev                                      # http://localhost:5173 (talks to :8000, CORS enabled)
```

Set `VITE_API_URL` to point the dashboard at another backend.

## Frontend (production build served by the API)

```bash
cd frontend && npm install && npm run build      # creates frontend/dist
cd ../backend && uvicorn app.main:app --port 8000   # dashboard now served at http://localhost:8000
```

## Docker

```bash
docker compose up --build                        # http://localhost:8000
```

The Dockerfile and compose file were written but **could not be built in the sandbox this project was developed in
(no Docker daemon)**; the same two steps (frontend build, then uvicorn serving `frontend/dist`) were verified without Docker.

## Configuration

Environment variables (prefix `WFO_`) or `.env` — see `.env.example` and `backend/app/config.py`:
`SEED`, `SIM_SPEED`, `PLANNING_TIMEOUT_S`, `CBS_MAX_NODES`, battery constants, `DATABASE_URL`,
`LLM_PROVIDER` (`none` | `anthropic`), `LLM_MODEL`, `ANTHROPIC_API_KEY`.

Without an API key (default) the deterministic fallback planner is used; nothing else changes.

## Tests

```bash
cd backend && python -m pytest -q                # 110 tests, ~11 s
```

Run a scripted scenario: `cd backend && python -m app.utils.scenario_runner ../scenarios/rush_hour.json [baseline]`.

## Benchmarks

```bash
python benchmarks/run_benchmark.py --episodes 100      # ~70 s on 2 cores → results.csv, summary.json, charts, docs/experiments.md
python benchmarks/run_ablation.py --episodes 60        # ~3 min → docs/ablation.md
```

Both are seeded and reproducible; the generated docs contain no hand-written numbers.

## Using the dashboard

0. Press **🎬 Live demo** for a narrated walkthrough (mission → robot failure → re-auction → obstacle → replan → restore).
1. Or do it yourself: press **Submit mission** (an example is prefilled) then **▶ Start**.
2. Click a robot (map or card) to highlight its planned path.
3. **Fault injection:** add/clear an obstacle by coordinates or click **Place obstacle on map**, then click a cell;
   **Disable**/**Restore** a robot.
4. Switch **System** to *Baseline* to watch the greedy + A* system under the same commands (this resets the simulation).
