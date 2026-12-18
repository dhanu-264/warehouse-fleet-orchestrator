"""Process-wide application state: one orchestrator, one DB, WebSocket hub."""
from __future__ import annotations

import asyncio
import logging

from fastapi import WebSocket

from ..config import Settings
from ..database.recorder import Recorder
from ..database.session import Database
from ..services.orchestrator import FleetOrchestrator

log = logging.getLogger(__name__)


class AppState:
    def __init__(self, cfg: Settings, database_url: str | None = None) -> None:
        self.cfg = cfg
        self.db = Database(database_url or cfg.database_url)
        self.orch = FleetOrchestrator(cfg)
        self.recorder = Recorder(self.db)
        self.recorder.attach(self.orch)
        self.orch.tick_hooks.append(self.recorder.on_tick)
        self.orch.listeners.append(self._broadcast)
        self.sockets: set[WebSocket] = set()
        self._loop_task: asyncio.Task | None = None

    # ---------------------------------------------------------- sockets
    async def _broadcast(self, frame: dict) -> None:
        dead = []
        for ws in list(self.sockets):
            try:
                await ws.send_json(frame)
            except Exception:
                dead.append(ws)
        for ws in dead:
            self.sockets.discard(ws)

    async def push(self) -> None:
        """Broadcast one frame right now (after a REST action while paused)."""
        if self.sockets:
            await self._broadcast(self.orch.telemetry())

    # ------------------------------------------------------- simulation
    def start(self, speed: float | None = None) -> None:
        if speed:
            self.orch.engine.clock.set_speed(speed)
        if self._loop_task and not self._loop_task.done():
            return
        self.orch.engine.clock._running = True
        self._loop_task = asyncio.create_task(self.orch._loop())

    async def stop(self) -> None:
        self.orch.stop()
        t = self._loop_task
        if t and not t.done():
            try:
                await asyncio.wait_for(t, timeout=5)
            except Exception:
                t.cancel()
        self._loop_task = None
        self.recorder.flush()

    async def reset(self, seed: int | None = None, mode: str | None = None) -> None:
        await self.stop()
        if mode and mode != self.orch.mode:
            self.orch.set_mode(mode)
        self.orch.reset(seed)
        self.recorder.attach(self.orch)

    async def start_demo(self, speed: float = 4.0) -> None:
        """Fresh proposed-mode world, then run the narrated scripted scenario live."""
        await self.reset(seed=42, mode="proposed")
        self.orch.demo.start()
        self.start(speed)

    def stop_demo(self) -> None:
        self.orch.demo.stop()

    async def shutdown(self) -> None:
        await self.stop()
        self.recorder.flush()
