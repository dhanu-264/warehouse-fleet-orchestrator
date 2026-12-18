from app.config import Settings
from app.simulation.engine import SimulationEngine
from app.simulation.types import CellType, RobotStatus
from app.simulation.warehouse import Warehouse


def make_engine(seed=1) -> SimulationEngine:
    return SimulationEngine(Settings(seed=seed), seed=seed)


def test_warehouse_dimensions_and_stations():
    wh = Warehouse.default()
    assert (wh.width, wh.height) == (20, 20)
    assert len(wh.chargers) == 6
    assert len(wh.pickups) == 6
    assert set(wh.delivery_zones) == {"A", "B", "C", "D"}
    assert any(c == CellType.SHELF for c in wh.cells.values())


def test_all_stations_mutually_reachable():
    wh = Warehouse.default()
    start = wh.chargers[0]
    reach = wh.reachable(start)
    for p in wh.chargers + wh.pickups + wh.deliveries:
        assert p in reach, f"{p} unreachable"


def test_six_robots_initialised_on_chargers():
    eng = make_engine()
    assert list(eng.robots) == ["R01", "R02", "R03", "R04", "R05", "R06"]
    assert {r.position for r in eng.robots.values()} == set(eng.warehouse.chargers)
    assert all(r.battery == 100.0 for r in eng.robots.values())


def test_move_valid_and_battery_drain():
    eng = make_engine()
    r = eng.robots["R01"]
    x, y = r.position
    res = eng.move_robot("R01", (x, y + 1))
    assert res.ok
    assert r.position == (x, y + 1)
    assert r.battery == 100.0 - eng.cfg.battery_move_cost
    assert r.history[-1] == (x, y + 1)


def test_move_rejects_non_adjacent_and_out_of_bounds():
    eng = make_engine()
    x, y = eng.robots["R01"].position
    assert not eng.move_robot("R01", (x + 3, y)).ok
    assert not eng.move_robot("R01", (x, y - 1)).ok  # y=0 row -> out of bounds


def test_move_rejects_shelf_and_dynamic_obstacle():
    eng = make_engine()
    shelf = next(p for p, c in eng.warehouse.cells.items() if c == CellType.SHELF)
    eng.robots["R01"].position = (shelf[0], shelf[1] - 1)
    assert eng.warehouse.is_static_free(eng.robots["R01"].position)
    assert "static" in eng.move_robot("R01", shelf).reason
    eng.robots["R02"].position = (10, 10)
    assert eng.add_obstacle((10, 11)).ok
    assert "dynamic" in eng.move_robot("R02", (10, 11)).reason


def test_move_rejects_occupied_cell():
    eng = make_engine()
    eng.robots["R01"].position = (10, 10)
    eng.robots["R02"].position = (10, 11)
    res = eng.move_robot("R01", (10, 11))
    assert not res.ok and "occupied" in res.reason


def test_failed_robot_cannot_move():
    eng = make_engine()
    eng.fail_robot("R01")
    x, y = eng.robots["R01"].position
    assert not eng.move_robot("R01", (x, y + 1)).ok
    assert eng.restore_robot("R01").ok
    assert eng.robots["R01"].status == RobotStatus.IDLE


def test_obstacle_injection_rules():
    eng = make_engine()
    assert eng.add_obstacle((10, 10)).ok
    assert (10, 10) in eng.warehouse.dynamic_obstacles
    assert not eng.add_obstacle(eng.warehouse.chargers[0]).ok     # protected station
    assert not eng.add_obstacle((3, 3)).ok                        # shelf
    robot_pos = eng.robots["R03"].position
    assert not eng.add_obstacle(robot_pos).ok
    assert eng.remove_obstacle((10, 10)).ok
    assert not eng.remove_obstacle((10, 10)).ok


def test_pickup_and_delivery_cycle():
    eng = make_engine()
    pkg = eng.spawn_package("T1", 4.0, eng.warehouse.pickups[0], eng.warehouse.deliveries[0])
    r = eng.robots["R01"]
    assert not eng.pick_up("R01", "T1").ok      # not at pickup
    r.position = pkg.pickup
    assert eng.pick_up("R01", "T1").ok
    assert r.payload == 4.0
    assert not eng.deliver("R01", "T1").ok      # not at dropoff
    r.position = pkg.dropoff
    assert eng.deliver("R01", "T1").ok
    assert r.payload == 0.0
    assert pkg.completed_tick is not None


def test_payload_capacity_enforced():
    eng = make_engine()
    r = eng.robots["R01"]
    pk = eng.warehouse.pickups[0]
    eng.spawn_package("A", 8.0, pk, eng.warehouse.deliveries[0])
    eng.spawn_package("B", 5.0, pk, eng.warehouse.deliveries[0])
    r.position = pk
    assert eng.pick_up("R01", "A").ok
    res = eng.pick_up("R01", "B")
    assert not res.ok and "capacity" in res.reason


def test_charging_cycle():
    eng = make_engine()
    r = eng.robots["R01"]
    r.battery = 30.0
    assert eng.start_charging("R01").ok
    for _ in range(40):
        eng.tick()
        if r.status == RobotStatus.IDLE:
            break
    assert r.status == RobotStatus.IDLE
    assert r.battery >= eng.cfg.battery_resume_threshold
    assert any(e["kind"] == "charging_done" for e in eng.events)


def test_cannot_charge_off_station():
    eng = make_engine()
    eng.robots["R01"].position = (10, 10)
    assert not eng.start_charging("R01").ok


def test_collision_safety_net_counts():
    eng = make_engine()
    eng.robots["R01"].position = (10, 10)
    eng.robots["R02"].position = (10, 10)   # forced illegal state
    eng.tick()
    assert eng.collision_count == 1


def test_determinism_with_seed():
    def run(seed):
        e = make_engine(seed)
        return [
            (p.pickup, p.dropoff, p.weight, p.priority)
            for p in (e.random_package(f"T{i}") for i in range(10))
        ]

    assert run(5) == run(5)
    assert run(5) != run(6)


def test_reset_restores_initial_state():
    eng = make_engine()
    eng.add_obstacle((10, 10))
    eng.tick()
    eng.reset()
    assert eng.clock.tick == 0
    assert not eng.warehouse.dynamic_obstacles
    assert all(r.battery == 100.0 for r in eng.robots.values())


def test_clock_speed_validation():
    import pytest

    eng = make_engine()
    with pytest.raises(ValueError):
        eng.clock.set_speed(0)
    eng.clock.set_speed(5)
    assert eng.clock.speed == 5
