"""Static + dynamic warehouse grid.

Layout (20x20, x = column, y = row)::

    row 0        charging stations (6)
    rows 3-4     shelf blocks  x 3-7  and x 11-15
    rows 7-8     shelf blocks
    rows 11-12   shelf blocks
    col 1        pickup stations (left aisle)  + col 18 (right aisle)
    row 18       delivery zones A, B, C, D (3 slots each)
    cols 8-10    central aisle
"""
from __future__ import annotations

from dataclasses import dataclass, field

from .types import DIRECTIONS_4, CellType, Position

SHELF_ROWS = ((3, 4), (7, 8), (11, 12))
SHELF_COLS = ((3, 7), (11, 15))

CHARGER_POSITIONS: tuple[Position, ...] = ((2, 0), (5, 0), (8, 0), (11, 0), (14, 0), (17, 0))
PICKUP_POSITIONS: tuple[Position, ...] = ((1, 5), (1, 9), (1, 13), (18, 5), (18, 9), (18, 13))
DELIVERY_ZONES: dict[str, tuple[Position, ...]] = {   # each zone = 3 drop slots
    "A": ((2, 18), (3, 18), (4, 18)),
    "B": ((7, 18), (8, 18), (9, 18)),
    "C": ((12, 18), (13, 18), (14, 18)),
    "D": ((16, 18), (17, 18), (18, 18)),
}
FIXED_WALLS: tuple[Position, ...] = ((13, 15), (14, 15), (5, 15), (16, 9), (17, 9))


@dataclass
class Warehouse:
    width: int = 20
    height: int = 20
    cells: dict[Position, CellType] = field(default_factory=dict)
    dynamic_obstacles: set[Position] = field(default_factory=set)
    dead_robot_cells: set[Position] = field(default_factory=set)   # cells held by failed robots
    delivery_zones: dict[str, tuple[Position, ...]] = field(default_factory=dict)

    # ------------------------------------------------------------------ build
    @classmethod
    def default(cls, width: int = 20, height: int = 20) -> "Warehouse":
        wh = cls(width=width, height=height)
        for y in range(height):
            for x in range(width):
                wh.cells[(x, y)] = CellType.FLOOR
        for (y0, y1) in SHELF_ROWS:
            for (x0, x1) in SHELF_COLS:
                for y in range(y0, y1 + 1):
                    for x in range(x0, x1 + 1):
                        wh.cells[(x, y)] = CellType.SHELF
        for p in FIXED_WALLS:
            wh.cells[p] = CellType.WALL
        for p in PICKUP_POSITIONS:
            wh.cells[p] = CellType.PICKUP
        for p in CHARGER_POSITIONS:
            wh.cells[p] = CellType.CHARGER
        wh.delivery_zones = dict(DELIVERY_ZONES)
        for slots in DELIVERY_ZONES.values():
            for p in slots:
                wh.cells[p] = CellType.DELIVERY
        return wh

    # ---------------------------------------------------------------- queries
    def in_bounds(self, p: Position) -> bool:
        return 0 <= p[0] < self.width and 0 <= p[1] < self.height

    def cell(self, p: Position) -> CellType:
        return self.cells[p]

    def is_static_free(self, p: Position) -> bool:
        """Free of shelves/walls (ignores dynamic obstacles)."""
        return self.in_bounds(p) and self.cells[p] not in (CellType.SHELF, CellType.WALL)

    def is_free(self, p: Position) -> bool:
        return self.is_static_free(p) and p not in self.dynamic_obstacles and p not in self.dead_robot_cells

    def neighbors(self, p: Position, *, ignore_dynamic: bool = False) -> list[Position]:
        check = self.is_static_free if ignore_dynamic else self.is_free
        out = []
        for dx, dy in DIRECTIONS_4:
            q = (p[0] + dx, p[1] + dy)
            if check(q):
                out.append(q)
        return out

    def stations(self, kind: CellType) -> list[Position]:
        return sorted(p for p, c in self.cells.items() if c == kind)

    @property
    def chargers(self) -> list[Position]:
        return self.stations(CellType.CHARGER)

    @property
    def pickups(self) -> list[Position]:
        return self.stations(CellType.PICKUP)

    @property
    def deliveries(self) -> list[Position]:
        return sorted(p for slots in self.delivery_zones.values() for p in slots)

    def zone_of(self, p: Position) -> str | None:
        for name, slots in self.delivery_zones.items():
            if p in slots:
                return name
        return None

    # --------------------------------------------------------- dynamic edits
    def add_obstacle(self, p: Position) -> bool:
        """Place a dynamic obstacle. Stations and static blocks are protected."""
        if not self.is_static_free(p) or p in self.dynamic_obstacles or p in self.dead_robot_cells:
            return False
        if self.cells[p] in (CellType.CHARGER, CellType.PICKUP, CellType.DELIVERY):
            return False
        self.dynamic_obstacles.add(p)
        return True

    def remove_obstacle(self, p: Position) -> bool:
        if p in self.dynamic_obstacles:
            self.dynamic_obstacles.discard(p)
            return True
        return False

    def reachable(self, start: Position, *, ignore_dynamic: bool = False) -> set[Position]:
        seen = {start}
        stack = [start]
        while stack:
            cur = stack.pop()
            for n in self.neighbors(cur, ignore_dynamic=ignore_dynamic):
                if n not in seen:
                    seen.add(n)
                    stack.append(n)
        return seen

    # ------------------------------------------------------------ serialising
    def to_dict(self) -> dict:
        return {
            "width": self.width,
            "height": self.height,
            "shelves": sorted(p for p, c in self.cells.items() if c == CellType.SHELF),
            "walls": sorted(p for p, c in self.cells.items() if c == CellType.WALL),
            "pickups": self.pickups,
            "deliveries": {k: [list(p) for p in v] for k, v in self.delivery_zones.items()},
            "chargers": self.chargers,
            "obstacles": sorted(self.dynamic_obstacles),
        }
