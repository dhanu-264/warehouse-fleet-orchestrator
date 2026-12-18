"""Central configuration. Every value can be overridden via environment variables
prefixed with ``WFO_`` (e.g. ``WFO_SEED=7``) or a ``.env`` file."""
from __future__ import annotations

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="WFO_", env_file=".env", extra="ignore")

    # --- simulation -------------------------------------------------------
    grid_width: int = 20
    grid_height: int = 20
    num_robots: int = 6
    seed: int | None = 42
    tick_seconds: float = 1.0          # simulated seconds per tick
    sim_speed: float = 1.0             # real-time multiplier (ticks per second)

    # --- robot physics ----------------------------------------------------
    robot_payload_capacity: float = 10.0       # kg
    battery_move_cost: float = 0.5             # % per move
    battery_idle_cost: float = 0.01            # % per idle tick
    battery_action_cost: float = 0.2           # % per pick / deliver
    battery_charge_rate: float = 3.0           # % per tick on a charger
    battery_low_threshold: float = 20.0        # triggers recovery -> charging
    battery_resume_threshold: float = 90.0     # leave charger above this

    # --- planning ---------------------------------------------------------
    planning_timeout_s: float = 2.0
    cbs_max_nodes: int = 5000
    max_path_horizon: int = 200

    # --- LLM (optional) ---------------------------------------------------
    llm_provider: str = "none"                 # "none" | "anthropic"
    llm_model: str = "claude-sonnet-5-5"
    anthropic_api_key: str | None = None

    # --- persistence ------------------------------------------------------
    database_url: str = "sqlite:///./warehouse.db"


settings = Settings()
