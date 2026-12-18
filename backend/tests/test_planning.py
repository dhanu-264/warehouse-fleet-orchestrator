import pytest

from app.planning.astar import Constraints, PlanningTimeout, astar, shortest_path
from app.planning.cbs import Conflict, cbs_plan, find_conflicts, sum_of_costs
from app.simulation.types import CellType, manhattan
from app.simulation.warehouse import Warehouse


@pytest.fixture
def wh():
    return Warehouse.default()


def open_grid(w=7, h=7):
    g = Warehouse(width=w, height=h)
    for y in range(h):
        for x in range(w):
            g.cells[(x, y)] = CellType.FLOOR
    return g


def corridor(length=7):
    """1-wide corridor with a side pocket in the middle: (3,1) is a pocket."""
    g = Warehouse(width=length, height=3)
    for y in range(3):
        for x in range(length):
            g.cells[(x, y)] = CellType.WALL
    for x in range(length):
        g.cells[(x, 0)] = CellType.FLOOR
    g.cells[(3, 1)] = CellType.FLOOR
    return g


# ----------------------------------------------------------------- A*
def test_astar_optimal_on_open_grid():
    g = open_grid()
    p = astar(g, (0, 0), (6, 4))
    assert p[0] == (0, 0) and p[-1] == (6, 4)
    assert len(p) - 1 == manhattan((0, 0), (6, 4))


def test_astar_steps_are_adjacent_or_wait(wh):
    p = shortest_path(wh, (2, 0), (13, 18))
    assert p is not None
    for a, b in zip(p, p[1:]):
        assert manhattan(a, b) <= 1


def test_astar_avoids_shelves_and_walls(wh):
    p = shortest_path(wh, (1, 5), (18, 5))
    assert p is not None
    assert all(wh.is_free(c) for c in p)


def test_astar_avoids_dynamic_obstacle():
    g = open_grid()
    for y in range(7):
        if y != 3:
            g.dynamic_obstacles.add((3, y))
    p = astar(g, (0, 0), (6, 0))
    assert p is not None and (3, 3) in p
    assert all(c not in g.dynamic_obstacles for c in p)


def test_astar_no_path_returns_none():
    g = open_grid()
    for y in range(7):
        g.dynamic_obstacles.add((3, y))
    assert astar(g, (0, 0), (6, 0)) is None


def test_astar_blocked_goal_returns_none():
    g = open_grid()
    g.dynamic_obstacles.add((5, 5))
    assert astar(g, (0, 0), (5, 5)) is None


def test_astar_respects_vertex_constraint():
    g = open_grid()
    c = Constraints(vertex={((1, 0), 1)})
    p = astar(g, (0, 0), (2, 0), c)
    assert p[1] != (1, 0)


def test_astar_respects_edge_constraint():
    g = open_grid()
    c = Constraints(edge={((0, 0), (1, 0), 0)})
    p = astar(g, (0, 0), (2, 0), c)
    assert not (p[0] == (0, 0) and p[1] == (1, 0))


def test_astar_waits_when_forced():
    g = corridor()
    c = Constraints(vertex={((1, 0), 1)})
    p = astar(g, (0, 0), (2, 0), c)
    assert p[1] == (0, 0)           # had to wait (only route)
    assert p[-1] == (2, 0)


def test_astar_timeout_raises():
    g = open_grid(40, 40)
    with pytest.raises(PlanningTimeout):
        astar(g, (0, 0), (39, 39), Constraints(vertex={((39, 39), 500)}), max_t=2000, timeout_s=0.0)


# -------------------------------------------------- conflict detection
def test_detects_vertex_conflict():
    paths = {"A": [(0, 0), (1, 0), (2, 0)], "B": [(2, 0), (1, 0), (0, 0)]}
    cs = find_conflicts(paths)
    assert any(c.kind == "vertex" and c.t == 1 and c.pos_a == (1, 0) for c in cs)


def test_detects_edge_swap_conflict():
    paths = {"A": [(0, 0), (1, 0)], "B": [(1, 0), (0, 0)]}
    cs = find_conflicts(paths)
    assert len(cs) == 1
    assert cs[0].kind == "edge" and cs[0].t == 0


def test_detects_conflict_with_parked_agent():
    paths = {"A": [(0, 0), (1, 0)], "B": [(3, 0), (2, 0), (1, 0), (0, 0)]}
    cs = find_conflicts(paths)
    assert any(c.kind == "vertex" and c.pos_a == (1, 0) for c in cs)


def test_no_conflict_for_disjoint_paths():
    paths = {"A": [(0, 0), (1, 0)], "B": [(0, 2), (1, 2)]}
    assert find_conflicts(paths) == []


# ---------------------------------------------------------------- CBS
def assert_valid(res, wh):
    assert res.success, res.reason
    assert find_conflicts(res.paths) == []
    for p in res.paths.values():
        assert all(wh.is_free(c) for c in p)
        for a, b in zip(p, p[1:]):
            assert manhattan(a, b) <= 1


def test_cbs_resolves_head_on_swap():
    g = open_grid(5, 3)
    res = cbs_plan(g, {"A": (0, 1), "B": (4, 1)}, {"A": (4, 1), "B": (0, 1)})
    assert_valid(res, g)
    assert res.paths["A"][-1] == (4, 1) and res.paths["B"][-1] == (0, 1)


def test_cbs_corridor_with_pocket():
    g = corridor()
    res = cbs_plan(g, {"A": (0, 0), "B": (6, 0)}, {"A": (6, 0), "B": (0, 0)})
    assert_valid(res, g)
    # one of them must have used the pocket
    assert any((3, 1) in p for p in res.paths.values())


def test_cbs_matches_independent_when_no_conflict():
    g = open_grid()
    res = cbs_plan(g, {"A": (0, 0), "B": (0, 6)}, {"A": (6, 0), "B": (6, 6)})
    assert_valid(res, g)
    assert res.expanded == 1
    assert sum_of_costs(res.paths) == 12


def test_cbs_six_robots_in_warehouse(wh):
    starts = dict(zip([f"R0{i}" for i in range(1, 7)], wh.chargers))
    goals = dict(zip(starts, wh.deliveries + [(10, 10), (9, 10)]))
    res = cbs_plan(wh, starts, goals, timeout_s=10, max_nodes=20000)
    assert_valid(res, wh)


def test_cbs_unsolvable_reports_failure_not_exception():
    g = corridor()   # corridor with no pocket use: block pocket
    g.dynamic_obstacles.add((3, 1))
    res = cbs_plan(g, {"A": (0, 0), "B": (6, 0)}, {"A": (6, 0), "B": (0, 0)}, timeout_s=1, max_nodes=200)
    assert not res.success and res.paths is None


def test_cbs_timeout_is_safe():
    g = open_grid(20, 20)
    starts = {f"R{i}": (i, 0) for i in range(6)}
    goals = {f"R{i}": (5 - i, 19) for i in range(6)}
    res = cbs_plan(g, starts, goals, timeout_s=0.0)
    assert not res.success and res.reason in ("timeout",)


def test_cbs_rejects_shared_goal():
    g = open_grid()
    res = cbs_plan(g, {"A": (0, 0), "B": (1, 0)}, {"A": (5, 5), "B": (5, 5)})
    assert not res.success
