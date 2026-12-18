
from __future__ import annotations

from pydantic import BaseModel, Field
from fastapi import APIRouter, HTTPException, Query, Request, WebSocket, WebSocketDisconnect
from sqlalchemy import select

from ..database.models import ExperimentResultRow, WarehouseEventRow
from ..models.api import (
    DemoRequest,
    MissionRequest,
    ObstacleRequest,
    ResetRequest,
    StartRequest,
    StepRequest,
)
from .state import AppState

router = APIRouter()


# ------------------------------------------------------------------ request models
class RobotCreateRequest(BaseModel):
    robot_id: str | None = Field(default=None, max_length=12)


def S(request: Request) -> AppState:
    return request.app.state.wfo


def _robot_or_404(st: AppState, rid: str) -> str:
    rid = rid.upper()
    if rid not in st.orch.robots:
        raise HTTPException(404, f"robot {rid} not found")
    return rid


# ------------------------------------------------------------------ missions
@router.post("/missions", status_code=201)
async def create_mission(body: MissionRequest, request: Request):
    st = S(request)
    try:
        mission = st.orch.submit_mission(body.command)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    await st.push()
    return {
        "mission": mission.model_dump(mode="json", exclude={"plan"}),
        "plan": mission.plan.model_dump(mode="json") if mission.plan else None,
        "tasks": [st.orch.tasks[t].model_dump(mode="json") for t in mission.task_ids],
    }


@router.get("/missions")
async def list_missions(request: Request):
    o = S(request).orch
    return [
        m.model_dump(mode="json", exclude={"plan"}) | {
            "summary": m.plan.summary if m.plan else "",
            "source": m.plan.source if m.plan else "",
            "warnings": m.plan.warnings if m.plan else [],
            "tasks": [o.tasks[t].model_dump(mode="json") for t in m.task_ids],
        }
        for m in o.missions.values()
    ]


@router.get("/tasks")
async def list_tasks(request: Request):
    return [t.model_dump(mode="json") for t in S(request).orch.tasks.values()]


# -------------------------------------------------------------------- robots
@router.get("/robots")
async def list_robots(request: Request):
    return S(request).orch.telemetry(history=True)["robots"]


@router.get("/robots/{robot_id}")
async def get_robot(robot_id: str, request: Request):
    st = S(request)
    rid = _robot_or_404(st, robot_id)
    robot = next(
        r for r in st.orch.telemetry(history=True)["robots"]
        if r["id"] == rid
    )
    robot["history"] = [
        list(p) for p in st.orch.engine.robots[rid].history[-200:]
    ]
    robot["completed_tasks"] = st.orch.robots[rid].completed
    return robot


@router.post("/robots", status_code=201)
async def add_robot(body: RobotCreateRequest, request: Request):
    st = S(request)

    try:
        robot = st.orch.add_robot(body.robot_id)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    await st.push()
    return {"robot": robot}


@router.post("/robots/{robot_id}/disable")
async def disable_robot(robot_id: str, request: Request):
    st = S(request)
    rid = _robot_or_404(st, robot_id)

    if not st.orch.disable_robot(rid):
        raise HTTPException(409, f"{rid} is already disabled")

    await st.push()
    return {"robot": rid, "status": "FAILED"}


@router.post("/robots/{robot_id}/restore")
async def restore_robot(robot_id: str, request: Request):
    st = S(request)
    rid = _robot_or_404(st, robot_id)

    if not st.orch.restore_robot(rid):
        raise HTTPException(409, f"{rid} is not disabled")

    await st.push()
    return {"robot": rid, "status": "IDLE"}


# ---------------------------------------------------------------- simulation
@router.post("/simulation/start")
async def sim_start(request: Request, body: StartRequest | None = None):
    st = S(request)
    st.start(body.speed if body else None)
    return {"running": True, "speed": st.orch.engine.clock.speed}


@router.post("/simulation/stop")
async def sim_stop(request: Request):
    st = S(request)
    await st.stop()
    await st.push()
    return {"running": False, "tick": st.orch.engine.clock.tick}


@router.post("/simulation/step")
async def sim_step(request: Request, body: StepRequest | None = None):
    st = S(request)

    if st.orch.engine.clock.running:
        raise HTTPException(409, "simulation is running; stop it before stepping")

    st.orch.run((body or StepRequest()).ticks)
    await st.push()
    return {"tick": st.orch.engine.clock.tick}


@router.post("/simulation/reset")
async def sim_reset(request: Request, body: ResetRequest | None = None):
    st = S(request)
    await st.reset(body.seed if body else None, body.mode if body else None)
    await st.push()
    return {"tick": 0, "seed": st.orch.seed, "mode": st.orch.mode}


@router.post("/simulation/obstacle")
async def sim_obstacle(body: ObstacleRequest, request: Request):
    st = S(request)
    wh = st.orch.engine.warehouse
    p = (body.x, body.y)

    if not wh.in_bounds(p):
        raise HTTPException(
            422,
            f"({body.x},{body.y}) is outside the {wh.width}x{wh.height} grid",
        )

    ok = (
        st.orch.inject_obstacle(p)
        if body.action == "add"
        else st.orch.clear_obstacle(p)
    )

    if not ok:
        raise HTTPException(
            409,
            "cell cannot hold an obstacle (shelf, wall, station, robot, or already blocked)"
            if body.action == "add"
            else "no obstacle at that cell",
        )

    await st.push()
    return {
        "action": body.action,
        "x": body.x,
        "y": body.y,
        "obstacles": sorted(wh.dynamic_obstacles),
    }


# ---------------------------------------------------------------------- demo
@router.post("/demo/start")
async def demo_start(request: Request, body: DemoRequest | None = None):
    """Reset to a fresh world and run the narrated live demo."""
    st = S(request)
    await st.start_demo((body or DemoRequest()).speed)
    return {"demo": st.orch.demo.to_dict(), "running": True}


@router.post("/demo/stop")
async def demo_stop(request: Request):
    st = S(request)
    st.stop_demo()
    await st.stop()
    await st.push()
    return {"demo": st.orch.demo.to_dict(), "running": False}


# ----------------------------------------------------------------- read-only
@router.get("/warehouse/map")
async def warehouse_map(request: Request):
    return S(request).orch.engine.warehouse.to_dict()


@router.get("/metrics")
async def metrics(request: Request):
    return S(request).orch.metrics()


@router.get("/events")
async def events(
    request: Request,
    limit: int = Query(100, ge=1, le=1000),
    kind: str | None = None,
):
    """Historical events from SQLite (flushes pending writes first)."""
    st = S(request)
    st.recorder.flush()

    q = select(WarehouseEventRow).where(
        WarehouseEventRow.run_id == st.recorder.run_id
    )

    if kind:
        q = q.where(WarehouseEventRow.kind == kind)

    q = q.order_by(WarehouseEventRow.pk.desc()).limit(limit)

    with st.db.session() as s:
        rows = s.scalars(q).all()

    return [
        {
            "tick": r.tick,
            "agent": r.agent,
            "kind": r.kind,
            "message": r.message,
            "data": r.data,
        }
        for r in reversed(rows)
    ]


@router.get("/experiments")
async def experiments(
    request: Request,
    limit: int = Query(200, ge=1, le=5000),
):
    with S(request).db.session() as s:
        rows = s.scalars(
            select(ExperimentResultRow)
            .order_by(ExperimentResultRow.pk.desc())
            .limit(limit)
        ).all()

    return [
        {
            "experiment": r.experiment,
            "system": r.system,
            "episode": r.episode,
            "seed": r.seed,
            "scenario": r.scenario,
            "metrics": r.metrics,
        }
        for r in rows
    ]


@router.get("/health")
async def health():
    return {"status": "ok"}


# ----------------------------------------------------------------- websocket
@router.websocket("/ws/telemetry")
async def ws_telemetry(ws: WebSocket):
    st: AppState = ws.app.state.wfo
    await ws.accept()
    st.sockets.add(ws)

    try:
        await ws.send_json(st.orch.telemetry(history=True))

        while True:
            await ws.receive_text()

    except WebSocketDisconnect:
        pass

    finally:
        st.sockets.discard(ws)
