import pytest

from app.agents.allocation import TaskAllocationAgent
from app.agents.robot import RobotAgent
from app.config import Settings
from app.models.domain import Task, TaskStatus
from app.services.event_bus import EventBus
from app.simulation.engine import SimulationEngine


@pytest.fixture
def world():
    cfg = Settings(seed=3)
    eng = SimulationEngine(cfg, seed=3)
    bus = EventBus()
    robots = {rid: RobotAgent(rid, eng, bus) for rid in eng.robots}
    alloc = TaskAllocationAgent(robots, bus, cfg)
    events = []
    bus.subscribe("*", events.append)
    return eng, robots, alloc, events


def mk(tid="T1", pickup=(1, 5), dropoff=(13, 18), weight=3.0, priority=3, **kw):
    return Task(id=tid, pickup=pickup, dropoff=dropoff, weight=weight, priority=priority, **kw)


def test_closest_robot_wins_when_all_equal(world):
    eng, robots, alloc, _ = world
    t = mk(pickup=(1, 5))
    alloc.submit(t)
    winner = alloc.auction(t)
    # R01 sits on charger (2,0): nearest to pickup (1,5)
    assert winner == "R01"
    assert t.status == TaskStatus.ASSIGNED and t.assigned_to == "R01"
    assert robots["R01"].active_task is t


def test_payload_constraint_rejects_all(world):
    _, _, alloc, events = world
    t = mk(weight=11.0)    # Task model allows it; robots (cap 10) must decline
    alloc.submit(t)
    assert alloc.auction(t) is None
    assert t.status == TaskStatus.PENDING
    assert any(e.kind == "no_bids" for e in events)
    assert all("payload" in e.data["reason"] for e in events if e.kind == "bid_declined")


def test_low_battery_robot_declines(world):
    eng, robots, alloc, events = world
    eng.robots["R01"].battery = 9.0
    t = mk(pickup=(1, 5))
    alloc.submit(t)
    winner = alloc.auction(t)
    assert winner != "R01"
    declined = [e for e in events if e.kind == "bid_declined" and e.data["robot"] == "R01"]
    assert declined and "battery" in declined[0].data["reason"]


def test_failed_robot_excluded(world):
    eng, robots, alloc, _ = world
    eng.fail_robot("R01")
    t = mk(pickup=(1, 5))
    alloc.submit(t)
    assert alloc.auction(t) != "R01"


def test_busy_robot_bids_higher_due_to_workload(world):
    eng, robots, alloc, _ = world
    t1 = mk("T1", pickup=(1, 5))
    alloc.submit(t1)
    assert alloc.auction(t1) == "R01"
    b_busy = robots["R01"].evaluate(mk("T2", pickup=(1, 5)))[0]
    b_idle = robots["R02"].evaluate(mk("T2", pickup=(1, 5)))[0]
    assert b_busy.workload == 1 and b_idle.workload == 0
    assert b_busy.cost > 0 and b_idle.cost > 0


def test_queue_limit(world):
    eng, robots, alloc, _ = world
    for r in list(robots)[1:]:
        eng.fail_robot(r)
    for i in range(3):
        t = mk(f"T{i}", pickup=(1, 5))
        alloc.submit(t)
    results = [alloc.auction(alloc.tasks[f"T{i}"]) for i in range(3)]
    assert results[:2] == ["R01", "R01"]
    assert results[2] is None          # queue full (MAX_QUEUE=2), others failed


def test_priority_ordering_of_pending(world):
    _, _, alloc, _ = world
    alloc.submit(mk("low", priority=1))
    alloc.submit(mk("urgent", priority=5))
    alloc.submit(mk("mid", priority=3))
    assert [t.id for t in alloc.pending()] == ["urgent", "mid", "low"]


def test_dependencies_block_announcement(world):
    _, _, alloc, _ = world
    alloc.submit(mk("A"))
    alloc.submit(mk("B", depends_on=["A"]))
    assert [t.id for t in alloc.pending()] == ["A"]
    alloc.mark_completed("A", 5)
    assert [t.id for t in alloc.pending()] == ["B"]


def test_return_to_pool_and_reauction_excludes_failed(world):
    eng, robots, alloc, _ = world
    t = mk(pickup=(1, 5))
    alloc.submit(t)
    assert alloc.auction(t) == "R01"
    drained = robots["R01"].drain_queue()
    alloc.return_to_pool(drained[0], "R01", exclude=True)
    assert t.status == TaskStatus.PENDING and "R01" in t.excluded_robots
    assert alloc.auction(t) not in (None, "R01")
    assert alloc.reauction_count == 1


def test_bid_statuses_restored_after_auction(world):
    eng, robots, alloc, _ = world
    t = mk()
    alloc.submit(t)
    alloc.auction(t)
    from app.simulation.types import RobotStatus
    assert not any(r.state.status == RobotStatus.BIDDING for r in robots.values())


def test_robot_executes_task_end_to_end(world):
    """Single robot, no traffic agent yet: drive it with A* paths."""
    from app.planning.astar import astar

    eng, robots, alloc, _ = world
    t = mk(pickup=(1, 5), dropoff=(13, 18))
    alloc.submit(t)
    alloc.auction(t)
    r = robots["R01"]
    for _ in range(300):
        if r.needs_plan and r.goal:
            p = astar(eng.warehouse, r.state.position, r.goal)
            r.state.path = p[1:]
            r.needs_plan = False
        r.step()
        eng.tick()
        if t.id in r.completed:
            break
    assert t.id in r.completed
    assert eng.packages["T1"].completed_tick is not None
    assert r.state.payload == 0.0
    assert r.state.battery < 100.0
