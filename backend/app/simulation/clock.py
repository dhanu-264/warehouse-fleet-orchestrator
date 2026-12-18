"""Tick-based simulation clock with configurable speed.

Simulation time is *logical* (integer ticks) so runs are fully deterministic.
``speed`` only controls how fast ticks are paced against wall-clock time when
the clock is driven asynchronously; benchmarks call ``advance`` directly and
run as fast as the CPU allows.
"""
from __future__ import annotations

import asyncio


class SimulationClock:
    def __init__(self, tick_seconds: float = 1.0, speed: float = 1.0) -> None:
        if tick_seconds <= 0:
            raise ValueError("tick_seconds must be positive")
        self.tick_seconds = tick_seconds
        self.tick = 0
        self.speed = speed
        self._running = False

    @property
    def sim_time(self) -> float:
        return self.tick * self.tick_seconds

    @property
    def running(self) -> bool:
        return self._running

    def set_speed(self, speed: float) -> None:
        if speed <= 0:
            raise ValueError("speed must be positive")
        self.speed = speed

    def advance(self, n: int = 1) -> int:
        self.tick += n
        return self.tick

    def reset(self) -> None:
        self.tick = 0
        self._running = False

    def stop(self) -> None:
        self._running = False

    async def run(self, on_tick, max_ticks: int | None = None) -> None:
        """Drive ``on_tick(tick)`` (sync or async) at ``speed`` ticks / second."""
        self._running = True
        count = 0
        while self._running and (max_ticks is None or count < max_ticks):
            result = on_tick(self.advance())
            if asyncio.iscoroutine(result):
                await result
            count += 1
            await asyncio.sleep(1.0 / self.speed)
        self._running = False
