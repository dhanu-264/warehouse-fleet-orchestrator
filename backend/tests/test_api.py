import time

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select

from app.config import Settings
from app.database.models import MissionRow, TaskAssignmentRow, TaskRow, WarehouseEventRow
from app.main import create_app

CMD = "Transport five urgent packages to Zone C. Robot 2 has only 15% battery. The central aisle is blocked."


@pytest.fixture
def client():
    app = create_app(Settings(seed=42), database_url="sqlite://")
    with TestClient(app) as c:
        yield c


def test_health_and_map(client):
    assert client.get("/health").json() == {"status": "ok"}
    m = client.get("/warehouse/map").json()
    assert m["width"] == 20 and m["height"] == 20
    assert len(m["chargers"]) == 6 and set(m["deliveries"]) == {"A", "B", "C", "D"}
    assert m["shelves"] and m["pickups"]


def test_robots_endpoints(client):
    robots = client.get("/robots").json()
    assert [r["id"] for r in robots] == ["R01", "R02", "R03", "R04", "R05", "R06"]
    r = client.get("/robots/r02").json()           # case-insensitive id
    assert r["id"] == "R02" and r["battery"] == 100.0 and r["status"] == "IDLE"
    assert client.get("/robots/R99").status_code == 404


def test_create_mission_returns_validated_plan_and_tasks(client):
    r = client.post("/missions", json={"command": CMD})
    assert r.status_code == 201
    body = r.json()
    assert body["mission"]["id"] == "M001" and len(body["tasks"]) == 5
    assert body["plan"]["low_battery_robots"] == {"R02": 15.0}
    assert all(t["priority"] == 5 and t["zone"] == "C" for t in body["tasks"])
    assert client.get("/missions").json()[0]["summary"]


@pytest.mark.parametrize("payload", [{}, {"command": ""}, {"command": "x" * 1001}, {"cmd": "x"}])
def test_mission_validation_errors(client, payload):
    assert client.post("/missions", json=payload).status_code == 422


def test_step_runs_simulation_and_updates_metrics(client):
    client.post("/missions", json={"command": "Transport two packages to zone A"})
    assert client.post("/simulation/step", json={"ticks": 120}).json()["tick"] == 120
    m = client.get("/metrics").json()
    assert m["tasks_completed"] == 2 and m["collision_count"] == 0
    assert m["avg_completion_time"] > 0 and 0 < m["fleet_utilization"] <= 1
    assert client.post("/simulation/step", json={"ticks": 0}).status_code == 422


def test_obstacle_endpoint(client):
    assert client.post("/simulation/obstacle", json={"x": 10, "y": 10}).status_code == 200
    assert [10, 10] in client.get("/warehouse/map").json()["obstacles"]
    assert client.post("/simulation/obstacle", json={"x": 10, "y": 10}).status_code == 409       # duplicate
    assert client.post("/simulation/obstacle", json={"x": 3, "y": 3}).status_code == 409         # shelf
    assert client.post("/simulation/obstacle", json={"x": 99, "y": 3}).status_code == 422        # out of grid
    assert client.post("/simulation/obstacle", json={"x": 10, "y": 10, "action": "remove"}).status_code == 200
    assert client.post("/simulation/obstacle", json={"x": 10, "y": 10, "action": "remove"}).status_code == 409
    assert client.post("/simulation/obstacle", json={"x": 1, "y": 1, "action": "explode"}).status_code == 422


def test_disable_and_restore_robot(client):
    assert client.post("/robots/R03/disable").json()["status"] == "FAILED"
    assert client.get("/robots/R03").json()["status"] == "FAILED"
    assert client.post("/robots/R03/disable").status_code == 409
    assert client.post("/robots/R03/restore").status_code == 200
    assert client.post("/robots/R03/restore").status_code == 409
    assert client.post("/robots/R42/disable").status_code == 404


def test_failure_during_mission_recovers_via_api(client):
    client.post("/missions", json={"command": "Transport six packages to zone B"})
    # fail a robot that is mid-route in an aisle (not parked on a station cell)
    stations = {tuple(p) for k in ("pickups", "chargers") for p in client.get("/warehouse/map").json()[k]}
    victim = None
    for _ in range(60):
        client.post("/simulation/step", json={"ticks": 1})
        for r in client.get("/robots").json():
            if r["current_task"] and tuple(r["position"]) not in stations and r["status"] == "MOVING":
                victim = r["id"]
                break
        if victim:
            break
    assert victim, "no robot found mid-route"
    client.post(f"/robots/{victim}/disable")
    client.post("/simulation/step", json={"ticks": 500})
    assert all(t["status"] == "DONE" for t in client.get("/tasks").json())
    assert client.get("/metrics").json()["failure_recovery_time"] >= 0
    assert client.get("/metrics").json()["collision_count"] == 0


def test_reset_clears_state_and_accepts_seed_and_mode(client):
    client.post("/missions", json={"command": "Transport two packages to zone A"})
    client.post("/simulation/step", json={"ticks": 10})
    r = client.post("/simulation/reset", json={"seed": 7, "mode": "baseline"}).json()
    assert r == {"tick": 0, "seed": 7, "mode": "baseline"}
    assert client.get("/missions").json() == [] and client.get("/metrics").json()["tick"] == 0
    assert client.post("/simulation/reset", json={"mode": "bogus"}).status_code == 422


def test_reset_to_baseline_really_swaps_the_agents(client):
    from app.agents.allocation import GreedyAllocationAgent, TaskAllocationAgent
    o = client.app.state.wfo.orch
    assert type(o.alloc) is TaskAllocationAgent and o.planner.mode == "cbs"
    client.post("/simulation/reset", json={"mode": "baseline"})
    o = client.app.state.wfo.orch
    assert type(o.alloc) is GreedyAllocationAgent and o.planner.mode == "astar"
    assert o.components["traffic"] is False and o.components["recovery"] is False
    client.post("/simulation/reset", json={"mode": "proposed"})
    o = client.app.state.wfo.orch
    assert type(o.alloc) is TaskAllocationAgent and o.components["recovery"] is True


def test_start_stop_runs_async_loop(client):
    client.post("/missions", json={"command": "Transport two packages to zone A"})
    assert client.post("/simulation/start", json={"speed": 100}).json()["running"] is True
    deadline = time.time() + 5
    while time.time() < deadline and client.get("/metrics").json()["tick"] < 20:
        time.sleep(0.05)
    assert client.get("/metrics").json()["tick"] >= 20
    assert client.post("/simulation/step", json={"ticks": 1}).status_code == 409    # cannot step while running
    stopped = client.post("/simulation/stop").json()
    assert stopped["running"] is False
    t = client.get("/metrics").json()["tick"]
    time.sleep(0.2)
    assert client.get("/metrics").json()["tick"] == t                                # really stopped


def test_websocket_streams_telemetry(client):
    with client.websocket_connect("/ws/telemetry") as ws:
        first = ws.receive_json()
        assert first["type"] == "telemetry" and len(first["robots"]) == 6
        client.post("/missions", json={"command": "Transport two packages to zone A"})
        frame = ws.receive_json()                                   # pushed after the REST action
        assert frame["tasks"] and any(e["agent"] == "MissionPlanner" for e in frame["events"])
        client.post("/simulation/step", json={"ticks": 5})
        frame = ws.receive_json()
        assert frame["tick"] == 5
        for key in ("robots", "obstacles", "tasks", "missions", "events", "metrics"):
            assert key in frame
        r0 = frame["robots"][0]
        assert {"id", "position", "battery", "status", "current_task", "path"} <= set(r0)


def test_websocket_receives_frames_while_running(client):
    with client.websocket_connect("/ws/telemetry") as ws:
        ws.receive_json()
        client.post("/simulation/start", json={"speed": 100})
        ticks = [ws.receive_json()["tick"] for _ in range(3)]
        client.post("/simulation/stop")
        assert ticks == sorted(ticks) and ticks[-1] > ticks[0]


def test_history_persisted_to_sqlite(client):
    client.post("/missions", json={"command": "Transport three packages to zone D"})
    client.post("/simulation/step", json={"ticks": 100})
    ev = client.get("/events", params={"limit": 500}).json()          # flushes
    assert any(e["kind"] == "task_assigned" for e in ev)
    assert client.get("/events", params={"kind": "task_completed"}).json()
    db = client.app.state.wfo.db
    with db.session() as s:
        assert s.scalar(select(func.count()).select_from(MissionRow)) == 1
        assert s.scalar(select(func.count()).select_from(TaskRow)) == 3
        assert s.scalar(select(func.count()).select_from(TaskAssignmentRow)) >= 3
        assert s.scalar(select(func.count()).select_from(WarehouseEventRow)) > 10
        assert {t.status for t in s.scalars(select(TaskRow))} == {"DONE"}


def test_demo_endpoint_runs_narrated_scenario_to_completion(client):
    r = client.post("/demo/start", json={"speed": 50})
    assert r.status_code == 200 and r.json()["demo"]["active"] is True
    deadline = time.time() + 30
    demo = {}
    while time.time() < deadline:
        with client.websocket_connect("/ws/telemetry") as ws:
            demo = ws.receive_json()["demo"]
        if demo["finished"]:
            break
        time.sleep(0.2)
    assert demo["finished"], demo
    assert "Demo complete" in demo["message"]
    m = client.get("/metrics").json()
    assert m["tasks_total"] == 9 and m["tasks_completed"] == 9 and m["collision_count"] == 0
    steps = [e["message"] for e in client.get("/events", params={"kind": "demo_step", "limit": 50}).json()]
    assert any("FAULT 1" in s and "Recovery returns" in s for s in steps)
    assert any("FAULT 2" in s and "replan" in s for s in steps)
    client.post("/demo/stop")


def test_demo_stop_is_safe_when_idle(client):
    r = client.post("/demo/stop")
    assert r.status_code == 200 and r.json()["demo"]["active"] is False
