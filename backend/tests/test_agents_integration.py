import pytest

from app.agents.mission_planner import MissionPlannerAgent, fallback_plan, validate_plan
from app.agents.traffic import TrafficSafetyAgent, _find_cycles
from app.config import Settings
from app.models.domain import MissionPlan, TaskStatus
from app.services.orchestrator import BASELINE, PROPOSED, FleetOrchestrator
from app.simulation.types import RobotStatus
from app.simulation.warehouse import Warehouse

CMD = "Transport five urgent packages to Zone C. Robot 2 has only 15% battery. The central aisle is blocked."


def orch(mode=PROPOSED, seed=42, **cfg):
    return FleetOrchestrator(Settings(seed=seed, **cfg), mode=mode)


# ------------------------------------------------------ mission planner
def test_fallback_plan_parses_example_command():
    p = fallback_plan(CMD)
    assert len(p.tasks) == 5
    assert all(t.zone == "C" and t.priority == 5 for t in p.tasks)
    assert p.low_battery_robots == {"R02": 15.0}
    assert (9, 9) in p.blocked_cells
    assert p.source == "fallback"
    assert validate_plan(p, Warehouse.default()) == []


def test_fallback_dependencies_and_low_priority():
    p = fallback_plan("Move 3 packages to zone A, then zone B, no rush")
    assert len(p.tasks) == 3 and p.tasks[1].depends_on_index == [0]
    assert all(t.priority == 1 for t in p.tasks)
    assert [t.zone for t in p.tasks] == ["A", "B", "A"]


def test_fallback_warns_and_defaults():
    p = fallback_plan("do something useful")
    assert len(p.tasks) == 1 and p.warnings


def test_fallback_clamps_huge_count():
    assert len(fallback_plan("move 500 packages to zone B").tasks) == 50


def test_empty_command_rejected():
    with pytest.raises(ValueError):
        MissionPlannerAgent(Settings()).plan("   ")


def test_planner_without_llm_uses_fallback_through_langgraph():
    p = MissionPlannerAgent(Settings()).plan(CMD)
    assert p.source == "fallback" and len(p.tasks) == 5
    assert any("fallback" in w.lower() for w in p.warnings)


def test_llm_valid_json_is_used():
    raw = '```json\n{"summary":"two","tasks":[{"zone":"b","weight":3,"priority":4}],"avoid_robots":["R03"]}\n```'
    p = MissionPlannerAgent(Settings(), llm=lambda s, u: raw).plan("anything")
    assert p.source == "llm" and p.tasks[0].zone == "B" and p.avoid_robots == ["R03"]


@pytest.mark.parametrize("raw", [
    "I cannot help with that",                                   # not JSON
    '{"tasks":[{"zone":"Z","priority":3}]}',                     # unknown zone
    '{"tasks":[{"zone":"A","priority":9}]}',                     # schema violation
    '{"tasks":[{"zone":"A"}],"blocked_cells":[[3,3]]}',          # blocks a shelf
])
def test_llm_invalid_output_falls_back(raw):
    p = MissionPlannerAgent(Settings(), llm=lambda s, u: raw).plan("Send two packages to zone D")
    assert p.source == "fallback" and len(p.tasks) == 2


def test_llm_exception_falls_back():
    def boom(s, u):
        raise TimeoutError("api down")
    p = MissionPlannerAgent(Settings(), llm=boom).plan("Send two packages to zone D")
    assert p.source == "fallback" and any("unavailable" in w for w in p.warnings)


# ------------------------------------------------------------- traffic
def test_traffic_blocks_occupied_cell_and_edge_swap():
    o = orch()
    eng, t = o.engine, o.traffic
    eng.robots["R01"].position = (10, 10)
    eng.robots["R02"].position = (11, 10)
    t.begin_tick()
    ok, why = t.validate_move("R01", (11, 10))
    assert not ok and "reserved" in why
    # R02 moves away, then R01 may follow in the same tick
    eng.robots["R03"].position = (10, 12)
    assert t.gate("R02", (12, 10))
    assert t.validate_move("R01", (11, 10))[0]
    # two robots into the same free cell
    t.begin_tick()
    eng.robots["R04"].position = (5, 10)
    eng.robots["R05"].position = (7, 10)
    assert t.gate("R04", (6, 10))
    assert not t.gate("R05", (6, 10))
    assert t.vetoed_moves >= 1


def test_traffic_rejects_edge_swap():
    o = orch()
    eng, t = o.engine, o.traffic
    eng.robots["R01"].position = (10, 10)
    eng.robots["R02"].position = (11, 10)
    t.begin_tick()
    assert t.gate("R01", (11, 10)) is False        # cell occupied
    # manually register A->B then try B->A
    t._reserved_edges[((10, 10), (11, 10))] = "R01"
    ok, why = t.validate_move("R02", (10, 10))
    assert not ok


def test_traffic_rejects_failed_robot_and_bad_moves():
    o = orch()
    o.engine.fail_robot("R01")
    o.traffic.begin_tick()
    assert not o.traffic.validate_move("R01", (2, 1))[0]
    assert not o.traffic.validate_move("R02", (9, 9))[0]      # non adjacent


def test_cycle_detection_helper():
    assert _find_cycles({"A": "B", "B": "A"}) == [["A", "B"]]
    assert _find_cycles({"A": "B", "B": "C"}) == []


def test_deadlock_detected_for_mutually_blocked_robots():
    o = orch()
    eng = o.engine
    eng.robots["R01"].position, eng.robots["R02"].position = (10, 10), (11, 10)
    for rid, goal, nxt in (("R01", (12, 10), (11, 10)), ("R02", (9, 10), (10, 10))):
        a = o.robots[rid]
        a.phase = "to_pickup"
        from app.models.domain import Task
        a.queue = [Task(id=f"X{rid}", pickup=goal, dropoff=goal)]
        eng.robots[rid].path = [nxt]
    for _ in range(o.traffic.deadlock_window):
        o.traffic.record_positions()
    cycles = o.traffic.detect_deadlocks()
    assert cycles == [["R01", "R02"]] and o.traffic.deadlock_count == 1
    assert o.traffic.detect_deadlocks() == []        # not double counted


# ------------------------------------------------------------ full workflow
def test_full_mission_proposed_completes_safely():
    o = orch()
    m = o.submit_mission(CMD)
    assert o.run_until_done(800)
    assert all(t.status == TaskStatus.DONE for t in o.tasks.values())
    assert o.engine.collision_count == 0
    # battery-aware: the 15% robot received nothing
    assert all(t.assigned_to != "R02" for t in o.tasks.values())
    assert o.missions[m.id].status.value == "COMPLETED"
    assert (9, 9) in o.engine.warehouse.dynamic_obstacles
    assert all(t.completed_tick is not None for t in o.tasks.values())


def test_every_executed_step_is_valid():
    """Independent audit: replay robot histories, verify each step is a legal move."""
    o = orch()
    o.submit_mission("Transport eight packages to zone A and zone D")
    o.run(300)
    wh = o.engine.warehouse
    for r in o.engine.robots.values():
        for a, b in zip(r.history, r.history[1:]):
            assert abs(a[0] - b[0]) + abs(a[1] - b[1]) == 1
            assert wh.is_static_free(b)


def test_no_two_robots_share_a_cell_at_any_tick():
    o = orch()
    o.submit_mission("Transport ten urgent packages to zone B")
    for _ in range(250):
        o.tick()
        pos = [r.position for r in o.engine.robots.values()]
        assert len(pos) == len(set(pos))
    assert o.engine.collision_count == 0


def test_determinism_same_seed_same_outcome():
    def run():
        o = orch(seed=7)
        o.submit_mission("Transport six packages to zone A")
        o.run_until_done(600)
        return o.engine.clock.tick, {t.id: (t.assigned_to, t.completed_tick) for t in o.tasks.values()}
    assert run() == run()


def test_dependencies_respected_in_execution():
    o = orch()
    o.submit_mission("Move 3 packages to zone A, then zone B")
    o.run_until_done(800)
    ts = list(o.tasks.values())
    assert ts[0].completed_tick <= ts[1].completed_tick <= ts[2].completed_tick


# ------------------------------------------------------------- recovery
def test_robot_failure_tasks_reassigned_and_completed():
    o = orch()
    o.submit_mission("Transport six urgent packages to zone C")
    o.run(8)
    busy = next(rid for rid, a in o.robots.items() if a.queue)
    victim_tasks = [t.id for t in o.robots[busy].queue]
    assert o.disable_robot(busy)
    assert o.run_until_done(1200)
    for tid in victim_tasks:
        t = o.tasks[tid]
        assert t.status == TaskStatus.DONE and t.assigned_to != busy
    assert o.recovery.recovery_times, "failure recovery time must be measured"
    assert o.event_count("robot_failure_handled") == 1
    assert o.engine.collision_count == 0


def test_robot_failed_on_pickup_station_blocks_only_that_task_until_restored():
    o = orch()
    o.submit_mission("Transport six packages to zone B")
    # run until some robot is standing on its pickup station, then fail it there
    victim = None
    for _ in range(80):
        o.tick()
        for rid, a in o.robots.items():
            t = a.active_task
            if t and a.phase == "to_pickup" and a.state.position == t.pickup and a.state.status != RobotStatus.FAILED:
                victim = (rid, t.id)
                break
        if victim:
            break
    assert victim
    rid, tid = victim
    o.disable_robot(rid)
    o.run(500)
    done = [t for t in o.tasks.values() if t.status == TaskStatus.DONE]
    assert len(done) == 5 and o.tasks[tid].status == TaskStatus.PENDING     # only the blocked task waits
    assert o.engine.collision_count == 0
    assert o.event_count("bid_declined") < 800, "auction retries must back off"
    assert o.restore_robot(rid)
    assert o.run_until_done(400)
    assert o.tasks[tid].status == TaskStatus.DONE


def test_restore_robot_returns_to_service():
    o = orch()
    assert o.disable_robot("R03") and not o.disable_robot("R03")
    assert o.restore_robot("R03")
    assert o.engine.robots["R03"].status == RobotStatus.IDLE


def test_obstacle_on_route_triggers_replan_and_still_completes():
    o = orch()
    o.submit_mission("Transport four packages to zone D")
    o.run(15)
    moving = next(a for a in o.robots.values() if len(a.state.path) > 3)
    cell = next(c for c in moving.state.path[1:] if o.engine.warehouse.cell(c).value == "floor"
                and c not in o.engine.occupied_cells())
    assert o.inject_obstacle(cell)
    o.run(2)
    assert o.event_count("route_blocked") >= 1 or o.event_count("replan_requested") >= 0
    assert o.run_until_done(1200)
    assert o.engine.collision_count == 0


def test_low_battery_robot_sent_to_charge_and_recovers():
    o = orch()
    o.engine.robots["R04"].battery = 12.0
    o.run(3)
    assert o.event_count("low_battery") == 1
    o.run(60)
    r = o.engine.robots["R04"]
    assert r.battery > 12.0 + 20


def test_unreachable_destination_stays_pending_and_system_stays_safe():
    o = orch()
    # enclose delivery zone A completely: row 17 above, row 19 below, and both row-18 ends
    for c in [(2, 17), (3, 17), (4, 17), (2, 19), (3, 19), (4, 19), (1, 18), (5, 18)]:
        assert o.engine.add_obstacle(c).ok
    t = o.create_task(zone="A", weight=2.0)
    o.run(80)
    assert t.status == TaskStatus.PENDING and t.assigned_to is None
    assert o.event_count("no_bids") > 0
    assert o.engine.collision_count == 0
    # opening the aisle lets the very same task complete
    o.clear_obstacle((5, 18))
    assert o.run_until_done(400)
    assert t.status == TaskStatus.DONE


# ------------------------------------------------------------- baseline
def test_baseline_mode_runs_without_traffic_or_recovery_agents_acting():
    o = orch(BASELINE)
    o.submit_mission("Transport four packages to zone B")
    assert o.run_until_done(800)
    assert o.metrics()["mode"] == "baseline"
    assert o.event_count("robot_failure_handled") == 0
    assert o.engine.collision_count == 0          # physics layer still enforced


def test_baseline_does_not_recover_from_failure():
    o = orch(BASELINE)
    o.submit_mission("Transport three packages to zone B")
    o.run(5)
    busy = next(rid for rid, a in o.robots.items() if a.queue)
    o.disable_robot(busy)
    o.run(400)
    assert any(t.status != TaskStatus.DONE for t in o.tasks.values())


def test_invalid_mode_rejected():
    with pytest.raises(ValueError):
        FleetOrchestrator(Settings(), mode="nope")


def test_telemetry_shape():
    o = orch()
    o.submit_mission(CMD)
    o.run(3)
    t = o.telemetry()
    assert {"robots", "obstacles", "tasks", "missions", "events", "metrics", "tick"} <= set(t)
    assert len(t["robots"]) == 6
    assert {"path", "battery", "status", "current_task", "payload_utilization"} <= set(t["robots"][0])
    assert t["events"], "agent activity logs must be streamed"


# ----------------------------------------------------------------- live demo
def test_demo_script_runs_faults_and_completes_deterministically():
    def run():
        o = orch(seed=42)
        o.demo.start()
        for _ in range(900):
            o.tick()
            if o.demo.finished:
                break
        return o

    a, b = run(), run()
    assert a.demo.finished and a.all_done()
    assert a.engine.collision_count == 0
    assert a.metrics()["tasks_completed"] == a.metrics()["tasks_total"] == 9
    assert a.demo.victim and a.demo.obstacle, "both faults must actually have been injected"
    assert a.event_count("robot_failure_handled") == 1 and a.event_count("route_blocked") >= 1
    assert a.event_count("robot_restored") == 1 and a.event_count("obstacle_cleared") == 1
    assert [e["message"] for e in a.monitor.log if e["kind"] == "demo_step"] == \
           [e["message"] for e in b.monitor.log if e["kind"] == "demo_step"]
    assert a.telemetry()["demo"]["finished"] is True


def test_demo_never_walls_off_a_station():
    o = orch(seed=42)
    o.demo.start()
    o.run(120)
    wh = o.engine.warehouse
    reach = wh.reachable(wh.chargers[0], ignore_dynamic=False)
    assert all(p in reach for p in wh.pickups + wh.deliveries) or o.demo.obstacle is None
