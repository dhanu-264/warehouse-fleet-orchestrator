"""Request/response schemas for the REST API (Pydantic validation)."""
from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field


class MissionRequest(BaseModel):
    command: str = Field(min_length=1, max_length=1000, description="Natural-language warehouse instruction")


class ObstacleRequest(BaseModel):
    x: int = Field(ge=0, lt=1000)
    y: int = Field(ge=0, lt=1000)
    action: Literal["add", "remove"] = "add"


class StartRequest(BaseModel):
    speed: float | None = Field(default=None, gt=0, le=100, description="ticks per second")


class DemoRequest(BaseModel):
    speed: float = Field(default=4.0, gt=0, le=50, description="ticks per second")


class StepRequest(BaseModel):
    ticks: int = Field(default=1, ge=1, le=1000)


class ResetRequest(BaseModel):
    seed: int | None = None
    mode: Literal["proposed", "baseline"] | None = None

class RobotCreateRequest(BaseModel):
    robot_id: str | None = Field(default=None, max_length=12)