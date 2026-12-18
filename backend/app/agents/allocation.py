"""Agent 2 - Task Allocation Agent (Contract Net Protocol).

Round for each pending task (highest priority, then oldest, first):
  1. announce  - task is broadcast to every robot agent
  2. bid       - each robot returns a Bid or declines (infeasible bids never reach us)
  3. evaluate  - re-validate every bid, discard infeasible ones, pick lowest cost
  4. award     - winner receives the task; losers are notified

Tasks with unmet dependencies are not announced. Tasks nobody can serve stay
pending and are re-auctioned on a later tick.
"""
from __future__ import annotations

from ..config import Settings
from ..models.domain import Bid, Task, TaskStatus
from ..services.event_bus import EventBus
from ..simulation.types import RobotStatus
from .robot import RobotAgent

NAME = "TaskAllocation"
MAX_BACKOFF_TICKS = 5


class TaskAllocationAgent:
    def __init__(self, robots: dict[str, RobotAgent], bus: EventBus, cfg: Settings) -> None:
        self.robots = robots
        self.bus = bus
        self.cfg = cfg
        self.tasks: dict[str, Task] = {}
        self.auction_count = 0
        self.reauction_count = 0
        self._no_bid_streak: dict[str, int] = {}
        self._retry_at: dict[str, int] = {}

    # ---------------------------------------------------------- intake
    def submit(self, task: Task) -> None:
        self.tasks[task.id] = task
        self.bus.publish(NAME, "task_received", f"Task {task.id} received (P{task.priority}, {task.weight}kg)",
                         task=task.id, priority=task.priority)

    def dependencies_met(self, task: Task) -> bool:
        return all(
            (d in self.tasks and self.tasks[d].status == TaskStatus.DONE) for d in task.depends_on
        )

    def pending(self) -> list[Task]:
        now = self.bus.tick
        ready = [t for t in self.tasks.values()
                 if t.status == TaskStatus.PENDING and self.dependencies_met(t)
                 and self._retry_at.get(t.id, 0) <= now]
        return sorted(ready, key=lambda t: (-t.priority, t.created_tick, t.id))

    # --------------------------------------------------------- auction
    def collect_bids(self, task: Task) -> list[Bid]:
        bids: list[Bid] = []
        for agent in self.robots.values():
            b = agent.bid(task)
            if b is None:
                continue
            if self._feasible(b, agent, task):
                bids.append(b)
            else:  # defence in depth: reject anything that slipped past the robot
                self.bus.publish(NAME, "bid_rejected", f"Rejected infeasible bid from {b.robot_id} on {task.id}",
                                 robot=b.robot_id, task=task.id)
        return bids

    @staticmethod
    def _feasible(bid: Bid, agent: RobotAgent, task: Task) -> bool:
        return (
            bid.battery_after >= 0
            and task.weight <= agent.state.payload_capacity
            and agent.state.status != RobotStatus.FAILED
            and bid.cost == bid.cost            # not NaN
        )

    def auction(self, task: Task) -> str | None:
        """Run one Contract Net round. Returns the winning robot id (or None)."""
        self.auction_count += 1
        self.bus.publish(NAME, "task_announced", f"Announcing {task.id} (P{task.priority}) to {len(self.robots)} robots",
                         task=task.id)
        previous: dict[str, RobotStatus] = {}
        for rid, a in self.robots.items():
            if a.available:
                previous[rid] = a.state.status
                if a.state.status == RobotStatus.IDLE:
                    a.state.status = RobotStatus.BIDDING
        try:
            bids = self.collect_bids(task)
        finally:
            for rid, st in previous.items():
                a = self.robots[rid]
                if a.state.status == RobotStatus.BIDDING:
                    a.state.status = st
        if not bids:
            n = self._no_bid_streak.get(task.id, 0) + 1
            self._no_bid_streak[task.id] = n
            backoff = min(n, MAX_BACKOFF_TICKS)       # 1,2,3,4,5,5,... ticks: avoids log/CPU spam
            self._retry_at[task.id] = self.bus.tick + backoff
            self.bus.publish(NAME, "no_bids", f"No feasible bids for {task.id}; retry in {backoff} tick(s)",
                             task=task.id, backoff=backoff)
            return None
        self._no_bid_streak.pop(task.id, None)
        self._retry_at.pop(task.id, None)
        # lowest cost wins; ties broken by robot id for determinism
        winner = min(bids, key=lambda b: (b.cost, b.robot_id))
        task.status = TaskStatus.ASSIGNED
        task.assigned_to = winner.robot_id
        task.attempts += 1
        self.robots[winner.robot_id].assign(task)
        self.bus.publish(NAME, "task_assigned",
                         f"{task.id} -> {winner.robot_id} (cost {winner.cost}, {len(bids)} bids)",
                         task=task.id, robot=winner.robot_id, cost=winner.cost, n_bids=len(bids),
                         bids={b.robot_id: b.cost for b in bids})
        return winner.robot_id

    def run_round(self) -> list[tuple[str, str]]:
        """Auction every ready pending task once. Returns [(task, robot)]."""
        awarded = []
        for task in self.pending():
            rid = self.auction(task)
            if rid:
                awarded.append((task.id, rid))
        return awarded

    # -------------------------------------------------------- lifecycle
    def mark_started(self, task_id: str, tick: int) -> None:
        t = self.tasks.get(task_id)
        if t and t.status == TaskStatus.ASSIGNED:
            t.status = TaskStatus.IN_PROGRESS
            t.started_tick = tick

    def mark_completed(self, task_id: str, tick: int) -> None:
        t = self.tasks.get(task_id)
        if t:
            t.status = TaskStatus.DONE
            t.completed_tick = tick

    def return_to_pool(self, task: Task, failed_robot: str | None = None, *, exclude: bool = False) -> None:
        """Recovery path: unassign and re-auction later."""
        task.status = TaskStatus.PENDING
        task.assigned_to = None
        self._retry_at.pop(task.id, None)
        self._no_bid_streak.pop(task.id, None)
        if exclude and failed_robot and failed_robot not in task.excluded_robots:
            task.excluded_robots.append(failed_robot)
        self.reauction_count += 1
        self.bus.publish(NAME, "task_returned", f"{task.id} returned to pool (was {failed_robot})",
                         task=task.id, robot=failed_robot)

    def cancel(self, task_id: str, reason: str = "") -> bool:
        t = self.tasks.get(task_id)
        if not t or t.status in (TaskStatus.DONE, TaskStatus.CANCELLED):
            return False
        t.status = TaskStatus.CANCELLED
        if t.assigned_to:
            self.robots[t.assigned_to].cancel_task(task_id)
        self.bus.publish(NAME, "task_cancelled", f"{task_id} cancelled {reason}", task=task_id)
        return True


class GreedyAllocationAgent(TaskAllocationAgent):
    """BASELINE allocator: nearest idle robot wins. No bidding, no battery or
    workload awareness (only the physical payload limit, which is a hard
    requirement for the robot to be able to pick the package at all)."""

    def auction(self, task: Task) -> str | None:
        self.auction_count += 1
        best: tuple[int, str] | None = None
        for rid, a in self.robots.items():
            s = a.state
            if (s.status in (RobotStatus.FAILED, RobotStatus.CHARGING) or a.queue or a.phase != "idle"
                    or rid in task.excluded_robots or task.weight > s.payload_capacity):
                continue
            d = abs(s.position[0] - task.pickup[0]) + abs(s.position[1] - task.pickup[1])
            if best is None or (d, rid) < best:
                best = (d, rid)
        if best is None:
            return None            # baseline retries every tick (cheap: no bidding)
        rid = best[1]
        task.status = TaskStatus.ASSIGNED
        task.assigned_to = rid
        task.attempts += 1
        self.robots[rid].assign(task)
        self.bus.publish(NAME, "task_assigned", f"{task.id} -> {rid} (greedy nearest, d={best[0]})",
                         task=task.id, robot=rid, cost=best[0], n_bids=0)
        return rid
