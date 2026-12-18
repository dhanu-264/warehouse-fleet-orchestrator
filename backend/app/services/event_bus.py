"""Tiny synchronous publish/subscribe bus used to decouple the seven agents.

Agents publish events (``bid``, ``task_assigned``, ``replan`` ...) and the
Monitoring Agent subscribes to everything. Synchronous dispatch keeps the
simulation deterministic; WebSocket fan-out happens outside the bus.
"""
from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field
from typing import Callable

Handler = Callable[["AgentEvent"], None]


@dataclass
class AgentEvent:
    tick: int
    agent: str
    kind: str
    message: str = ""
    data: dict = field(default_factory=dict)

    def to_dict(self) -> dict:
        return {"tick": self.tick, "agent": self.agent, "kind": self.kind,
                "message": self.message, "data": self.data}


class EventBus:
    def __init__(self) -> None:
        self._subs: dict[str, list[Handler]] = defaultdict(list)
        self.tick = 0

    def subscribe(self, kind: str, handler: Handler) -> None:
        """``kind='*'`` subscribes to everything."""
        self._subs[kind].append(handler)

    def publish(self, agent: str, kind: str, message: str = "", **data) -> AgentEvent:
        ev = AgentEvent(self.tick, agent, kind, message, data)
        for h in (*self._subs.get(kind, ()), *self._subs.get("*", ())):
            try:
                h(ev)
            except Exception:  # a faulty subscriber must never break the sim loop
                import logging

                logging.getLogger(__name__).exception("event handler failed for %s", kind)
        return ev
