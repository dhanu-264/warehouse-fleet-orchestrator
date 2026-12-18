"""SQLAlchemy ORM tables. Live state stays in memory; these hold history."""
from __future__ import annotations

from datetime import datetime, timezone

from sqlalchemy import JSON, DateTime, Float, ForeignKey, Integer, String, Text
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


def _now() -> datetime:
    return datetime.now(timezone.utc)


class Base(DeclarativeBase):
    pass


class RobotRow(Base):
    __tablename__ = "robots"
    id: Mapped[str] = mapped_column(String(8), primary_key=True)
    run_id: Mapped[str] = mapped_column(String(32), primary_key=True)
    battery: Mapped[float] = mapped_column(Float)
    status: Mapped[str] = mapped_column(String(16))
    pos_x: Mapped[int] = mapped_column(Integer)
    pos_y: Mapped[int] = mapped_column(Integer)
    distance_travelled: Mapped[int] = mapped_column(Integer, default=0)
    busy_ticks: Mapped[int] = mapped_column(Integer, default=0)
    idle_ticks: Mapped[int] = mapped_column(Integer, default=0)
    updated_tick: Mapped[int] = mapped_column(Integer, default=0)


class MissionRow(Base):
    __tablename__ = "missions"
    id: Mapped[str] = mapped_column(String(16), primary_key=True)
    run_id: Mapped[str] = mapped_column(String(32), primary_key=True)
    command: Mapped[str] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(16))
    source: Mapped[str] = mapped_column(String(16), default="fallback")
    plan: Mapped[dict] = mapped_column(JSON, default=dict)
    created_tick: Mapped[int] = mapped_column(Integer, default=0)
    completed_tick: Mapped[int | None] = mapped_column(Integer, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)


class TaskRow(Base):
    __tablename__ = "tasks"
    id: Mapped[str] = mapped_column(String(16), primary_key=True)
    run_id: Mapped[str] = mapped_column(String(32), primary_key=True)
    mission_id: Mapped[str] = mapped_column(String(16))
    pickup_x: Mapped[int] = mapped_column(Integer)
    pickup_y: Mapped[int] = mapped_column(Integer)
    dropoff_x: Mapped[int] = mapped_column(Integer)
    dropoff_y: Mapped[int] = mapped_column(Integer)
    zone: Mapped[str | None] = mapped_column(String(4), nullable=True)
    weight: Mapped[float] = mapped_column(Float)
    priority: Mapped[int] = mapped_column(Integer)
    depends_on: Mapped[list] = mapped_column(JSON, default=list)
    status: Mapped[str] = mapped_column(String(16))
    assigned_to: Mapped[str | None] = mapped_column(String(8), nullable=True)
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    created_tick: Mapped[int] = mapped_column(Integer, default=0)
    started_tick: Mapped[int | None] = mapped_column(Integer, nullable=True)
    completed_tick: Mapped[int | None] = mapped_column(Integer, nullable=True)


class TaskAssignmentRow(Base):
    __tablename__ = "task_assignments"
    pk: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    run_id: Mapped[str] = mapped_column(String(32), index=True)
    task_id: Mapped[str] = mapped_column(String(16), index=True)
    robot_id: Mapped[str] = mapped_column(String(8))
    tick: Mapped[int] = mapped_column(Integer)
    cost: Mapped[float | None] = mapped_column(Float, nullable=True)
    n_bids: Mapped[int] = mapped_column(Integer, default=0)
    bids: Mapped[dict] = mapped_column(JSON, default=dict)


class WarehouseEventRow(Base):
    __tablename__ = "warehouse_events"
    pk: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    run_id: Mapped[str] = mapped_column(String(32), index=True)
    tick: Mapped[int] = mapped_column(Integer)
    agent: Mapped[str] = mapped_column(String(32))
    kind: Mapped[str] = mapped_column(String(48), index=True)
    message: Mapped[str] = mapped_column(Text, default="")
    data: Mapped[dict] = mapped_column(JSON, default=dict)


class ExperimentResultRow(Base):
    __tablename__ = "experiment_results"
    pk: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    experiment: Mapped[str] = mapped_column(String(64), index=True)
    system: Mapped[str] = mapped_column(String(16), index=True)      # baseline | proposed
    episode: Mapped[int] = mapped_column(Integer)
    seed: Mapped[int] = mapped_column(Integer)
    scenario: Mapped[str] = mapped_column(String(64), default="")
    metrics: Mapped[dict] = mapped_column(JSON, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)
