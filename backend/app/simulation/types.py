"""Shared primitive types for the simulation layer."""
from __future__ import annotations

from enum import Enum

# (x, y) with x = column, y = row; origin top-left.
Position = tuple[int, int]

DIRECTIONS_4: tuple[Position, ...] = ((0, -1), (1, 0), (0, 1), (-1, 0))


class CellType(str, Enum):
    FLOOR = "floor"
    SHELF = "shelf"
    WALL = "wall"
    PICKUP = "pickup"
    DELIVERY = "delivery"
    CHARGER = "charger"


class RobotStatus(str, Enum):
    IDLE = "IDLE"
    BIDDING = "BIDDING"
    ASSIGNED = "ASSIGNED"
    MOVING = "MOVING"
    PICKING = "PICKING"
    DELIVERING = "DELIVERING"
    CHARGING = "CHARGING"
    FAILED = "FAILED"


def manhattan(a: Position, b: Position) -> int:
    return abs(a[0] - b[0]) + abs(a[1] - b[1])
