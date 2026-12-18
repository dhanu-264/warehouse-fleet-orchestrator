
from __future__ import annotations

import logging
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles

from .api.routes import router
from .api.state import AppState
from .config import Settings, settings

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(name)s: %(message)s",
)

logger = logging.getLogger(__name__)


def create_app(
    cfg: Settings | None = None,
    database_url: str | None = None,
) -> FastAPI:
    cfg = cfg or settings

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        logger.info("Starting Warehouse Fleet Orchestrator")

        app.state.wfo = AppState(cfg, database_url)

        yield

        logger.info("Shutting down Warehouse Fleet Orchestrator")
        await app.state.wfo.shutdown()

    app = FastAPI(
        title="Autonomous Multi-Robot Warehouse Fleet Orchestrator",
        version="1.0.0",
        lifespan=lifespan,
    )

    app.add_middleware(
        CORSMiddleware,
        allow_origins=[
            "http://localhost:5173",
            "http://127.0.0.1:5173",
        ],
        allow_methods=["*"],
        allow_headers=["*"],
    )

    # Register API routes.
    app.include_router(router)

    # Log robot endpoint registration.
    robot_routes = [
        route for route in app.routes
        if getattr(route, "path", None) == "/robots"
    ]

    for route in robot_routes:
        logger.info(
            "Registered endpoint: %s %s",
            ",".join(sorted(route.methods or [])),
            route.path,
        )

    if not any("POST" in (route.methods or set()) for route in robot_routes):
        logger.error("POST /robots endpoint is NOT registered!")

    # Serve the production frontend if it has been built.
    dist = Path(__file__).resolve().parents[2] / "frontend" / "dist"

    if dist.is_dir():
        app.mount(
            "/",
            StaticFiles(directory=dist, html=True),
            name="frontend",
        )

    return app


app = create_app()

