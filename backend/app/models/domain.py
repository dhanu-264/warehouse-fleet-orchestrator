"""Domain models shared by all agents (Pydantic for validation)."""
from __future__ import annotations

from enum import Enum

from pydantic import BaseModel, Field, field_validator

from ..simulation.types import Position


class TaskStatus(str, Enum):
    PENDING = "PENDING"
    ASSIGNED = "ASSIGNED"
    IN_PROGRESS = "IN_PROGRESS"
    DONE = "DONE"
    FAILED = "FAILED"
    CANCELLED = "CANCELLED"


class Task(BaseModel):
    id: str
    mission_id: str = "M000"
    pickup: tuple[int, int]
    dropoff: tuple[int, int]
    zone: str | None = None
    weight: float = Field(default=2.0, gt=0, le=50)
    priority: int = Field(default=3, ge=1, le=5)
    depends_on: list[str] = Field(default_factory=list)
    status: TaskStatus = TaskStatus.PENDING
    assigned_to: str | None = None
    created_tick: int = 0
    started_tick: int | None = None
    completed_tick: int | None = None
    attempts: int = 0
    excluded_robots: list[str] = Field(default_factory=list)

    @property
    def pickup_pos(self) -> Position:
        return self.pickup

    @property
    def dropoff_pos(self) -> Position:
        return self.dropoff


class Bid(BaseModel):
    robot_id: str
    task_id: str
    cost: float
    travel_distance: int
    estimated_completion: float
    battery_after: float
    workload: int


class MissionStatus(str, Enum):
    PLANNED = "PLANNED"
    RUNNING = "RUNNING"
    COMPLETED = "COMPLETED"
    FAILED = "FAILED"


class MissionTaskSpec(BaseModel):
    """What the Mission Planner emits (LLM or fallback) before validation."""

    pickup: tuple[int, int] | None = None
    zone: str | None = None
    weight: float = Field(default=2.0, gt=0, le=50)
    priority: int = Field(default=3, ge=1, le=5)
    depends_on_index: list[int] = Field(default_factory=list)

    @field_validator("zone")
    @classmethod
    def _zone_upper(cls, v: str | None) -> str | None:
        return v.upper() if v else v


class MissionPlan(BaseModel):
    summary: str = ""
    tasks: list[MissionTaskSpec] = Field(default_factory=list, max_length=50)
    blocked_cells: list[tuple[int, int]] = Field(default_factory=list)
    low_battery_robots: dict[str, float] = Field(default_factory=dict)
    avoid_robots: list[str] = Field(default_factory=list)
    source: str = "fallback"       # "llm" | "fallback"
    warnings: list[str] = Field(default_factory=list)


class Mission(BaseModel):
    id: str
    command: str
    status: MissionStatus = MissionStatus.PLANNED
    task_ids: list[str] = Field(default_factory=list)
    plan: MissionPlan | None = None
    created_tick: int = 0
    completed_tick: int | None = None
