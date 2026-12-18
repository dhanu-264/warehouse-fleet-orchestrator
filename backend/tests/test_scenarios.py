import pytest

from app.utils.scenario_runner import SCENARIO_DIR, load, run_scenario

NAMES = sorted(p.stem for p in SCENARIO_DIR.glob("*.json"))


def test_scenarios_exist():
    assert {"example_mission", "robot_failure", "aisle_blockage", "rush_hour"} <= set(NAMES)


@pytest.mark.parametrize("name", NAMES)
def test_scenario_meets_its_expectations(name):
    res = run_scenario(load(name))
    assert res["collisions"] == 0
    assert all(e["ok"] for e in res["events_applied"] if e["type"] in ("mission", "disable_robot")), res["events_applied"]
    assert res["passed"], res


def test_robot_failure_scenario_blocked_station_waits_for_restore():
    """Without the restore event the two tasks at the blocked station must stay incomplete (6/8)."""
    spec = load("robot_failure")
    spec["events"] = [e for e in spec["events"] if e["type"] != "restore_robot"]
    res = run_scenario(spec)
    assert res["tasks_completed"] == 6 and res["collisions"] == 0


def test_scenario_is_deterministic():
    a = run_scenario(load("rush_hour"))
    b = run_scenario(load("rush_hour"))
    assert (a["ticks"], a["tasks_completed"], a["avg_completion_time"]) == (b["ticks"], b["tasks_completed"], b["avg_completion_time"])


def test_unknown_event_type_rejected():
    with pytest.raises(ValueError):
        run_scenario({"name": "x", "events": [{"tick": 0, "type": "meteor"}], "max_ticks": 5})
