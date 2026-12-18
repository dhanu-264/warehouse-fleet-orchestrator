"""Persists history from the live in-memory orchestrator into SQLite.

Writes are batched (events buffered, state upserted every ``flush_every``
ticks) so the simulation loop is never blocked by per-event commits.
"""
from __future__ import annotations

import logging
import uuid

from ..services.event_bus import AgentEvent
from ..services.orchestrator import FleetOrchestrator
from .models import (MissionRow, RobotRow, TaskAssignmentRow, TaskRow, WarehouseEventRow)
from .session import Database

log = logging.getLogger(__name__)


class Recorder:
    def __init__(self, db: Database, flush_every: int = 10) -> None:
        self.db = db
        self.flush_every = flush_every
        self.run_id = ""
        self._events: list[WarehouseEventRow] = []
        self._assignments: list[TaskAssignmentRow] = []
        self._orch: FleetOrchestrator | None = None
        self._ticks = 0

    def attach(self, orch: FleetOrchestrator) -> None:
        self.flush()
        self._orch = orch
        self.run_id = uuid.uuid4().hex[:12]
        self._ticks = 0
        orch.bus.subscribe("*", self._on_event)

    def _on_event(self, ev: AgentEvent) -> None:
        self._events.append(WarehouseEventRow(run_id=self.run_id, tick=ev.tick, agent=ev.agent, kind=ev.kind,
                                              message=ev.message, data=_jsonable(ev.data)))
        if ev.kind == "task_assigned":
            d = ev.data
            self._assignments.append(TaskAssignmentRow(
                run_id=self.run_id, task_id=d["task"], robot_id=d["robot"], tick=ev.tick,
                cost=d.get("cost"), n_bids=d.get("n_bids", 0), bids=_jsonable(d.get("bids", {}))))

    def on_tick(self) -> None:
        self._ticks += 1
        if self._ticks % self.flush_every == 0:
            self.flush()

    def flush(self) -> None:
        if self._orch is None:
            return
        try:
            with self.db.session() as s:
                s.add_all(self._events)
                s.add_all(self._assignments)
                for rid, r in self._orch.engine.robots.items():
                    s.merge(RobotRow(id=rid, run_id=self.run_id, battery=r.battery, status=r.status.value,
                                     pos_x=r.position[0], pos_y=r.position[1],
                                     distance_travelled=r.distance_travelled, busy_ticks=r.busy_ticks,
                                     idle_ticks=r.idle_ticks, updated_tick=self._orch.engine.clock.tick))
                for m in self._orch.missions.values():
                    s.merge(MissionRow(id=m.id, run_id=self.run_id, command=m.command, status=m.status.value,
                                       source=m.plan.source if m.plan else "",
                                       plan=m.plan.model_dump(mode="json") if m.plan else {},
                                       created_tick=m.created_tick, completed_tick=m.completed_tick))
                for t in self._orch.tasks.values():
                    s.merge(TaskRow(id=t.id, run_id=self.run_id, mission_id=t.mission_id,
                                    pickup_x=t.pickup[0], pickup_y=t.pickup[1],
                                    dropoff_x=t.dropoff[0], dropoff_y=t.dropoff[1], zone=t.zone,
                                    weight=t.weight, priority=t.priority, depends_on=t.depends_on,
                                    status=t.status.value, assigned_to=t.assigned_to, attempts=t.attempts,
                                    created_tick=t.created_tick, started_tick=t.started_tick,
                                    completed_tick=t.completed_tick))
            self._events, self._assignments = [], []
        except Exception:
            log.exception("persisting simulation history failed; will retry on next flush")


def _jsonable(d):
    import json

    return json.loads(json.dumps(d, default=str))
