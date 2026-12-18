"""Agent 7 - Monitoring Agent.

Passive observer: subscribes to the event bus, keeps the activity log, and
computes every metric from raw counters. Nothing here is hard-coded.
"""
from __future__ import annotations

import statistics
from collections import deque

from ..models.domain import Mission, MissionStatus, Task, TaskStatus
from ..services.event_bus import AgentEvent, EventBus
from ..simulation.engine import SimulationEngine
from ..simulation.types import RobotStatus

NAME = "Monitoring"

BUSY_STATUSES = (RobotStatus.MOVING, RobotStatus.PICKING, RobotStatus.DELIVERING, RobotStatus.ASSIGNED)


class MonitoringAgent:
    def __init__(self, engine: SimulationEngine, bus: EventBus, log_size: int = 500) -> None:
        self.engine = engine
        self.bus = bus
        self.log: deque[dict] = deque(maxlen=log_size)
        self.new_events: list[dict] = []            # drained by the telemetry broadcaster
        self.event_counts: dict[str, int] = {}
        self.busy_ticks: dict[str, int] = {rid: 0 for rid in engine.robots}
        self.total_ticks = 0
        bus.subscribe("*", self._on_event)

    def reset(self) -> None:
        self.log.clear()
        self.new_events.clear()
        self.event_counts.clear()
        self.busy_ticks = {rid: 0 for rid in self.engine.robots}
        self.total_ticks = 0

    def _on_event(self, ev: AgentEvent) -> None:
        d = ev.to_dict()
        self.log.append(d)
        self.new_events.append(d)
        self.event_counts[ev.kind] = self.event_counts.get(ev.kind, 0) + 1

    def observe_tick(self) -> None:
        self.total_ticks += 1
        for rid, r in self.engine.robots.items():
            if r.status in BUSY_STATUSES:
                self.busy_ticks[rid] += 1

    def drain_events(self) -> list[dict]:
        out, self.new_events = self.new_events, []
        return out

    # ------------------------------------------------------------ metrics
    def metrics(self, tasks: dict[str, Task], missions: dict[str, Mission], *, traffic, planner, recovery, alloc) -> dict:
        done = [t for t in tasks.values() if t.status == TaskStatus.DONE]
        pending = [t for t in tasks.values() if t.status in (TaskStatus.PENDING, TaskStatus.ASSIGNED,
                                                             TaskStatus.IN_PROGRESS)]
        durations = [t.completed_tick - t.created_tick for t in done if t.completed_tick is not None]
        n = max(1, self.total_ticks)
        util = {rid: round(b / n, 4) for rid, b in self.busy_ticks.items()}
        lat = planner.latencies_ms
        return {
            "tick": self.engine.clock.tick,
            "tasks_total": len(tasks),
            "tasks_completed": len(done),
            "tasks_pending": len(pending),
            "avg_completion_time": round(statistics.fmean(durations), 2) if durations else 0.0,
            "throughput_per_100_ticks": round(100.0 * len(done) / n, 3),
            "fleet_utilization": round(sum(util.values()) / max(1, len(util)), 4),
            "robot_utilization": util,
            "idle_ticks": {rid: r.idle_ticks for rid, r in self.engine.robots.items()},
            "collision_count": self.engine.collision_count,
            "deadlock_count": traffic.deadlock_count,
            "vetoed_moves": traffic.vetoed_moves,
            "replans": len(lat),
            "replanning_latency_ms": round(statistics.fmean(lat), 3) if lat else 0.0,
            "replanning_latency_p95_ms": round(sorted(lat)[int(0.95 * (len(lat) - 1))], 3) if lat else 0.0,
            "plan_failures": planner.plan_failures,
            "recovery_actions": recovery.actions,
            "failure_recovery_time": round(statistics.fmean(recovery.recovery_times), 2)
            if recovery.recovery_times else 0.0,
            "reauctions": alloc.reauction_count,
            "auctions": alloc.auction_count,
            "missions": {
                m.id: {"status": m.status.value,
                       "done": sum(1 for tid in m.task_ids if tasks[tid].status == TaskStatus.DONE),
                       "total": len(m.task_ids)}
                for m in missions.values()
            },
        }

    def update_missions(self, tasks: dict[str, Task], missions: dict[str, Mission]) -> None:
        for m in missions.values():
            if m.status in (MissionStatus.COMPLETED, MissionStatus.FAILED):
                continue
            states = [tasks[t].status for t in m.task_ids]
            if states and all(s == TaskStatus.DONE for s in states):
                m.status = MissionStatus.COMPLETED
                m.completed_tick = self.engine.clock.tick
                self.bus.publish(NAME, "mission_completed", f"Mission {m.id} completed", mission=m.id)
            elif any(s in (TaskStatus.IN_PROGRESS, TaskStatus.ASSIGNED) for s in states):
                m.status = MissionStatus.RUNNING

    def register_robot(self, robot_id: str) -> None:
        self.busy_ticks[robot_id] = 0