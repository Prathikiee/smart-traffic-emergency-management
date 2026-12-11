"""Application configuration and canonical city topology loader."""

import json
from functools import lru_cache
from pathlib import Path

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict

from traffic_contracts import CityTopology, DataSourceMode


REPO_ROOT = Path(__file__).resolve().parents[2]


class Settings(BaseSettings):
    """Environment-driven backend settings."""

    model_config = SettingsConfigDict(
        env_file=str(REPO_ROOT / ".env"),
        env_file_encoding="utf-8",
        extra="ignore",
    )

    app_name: str = "AI Adaptive Traffic & Emergency Priority API"
    app_version: str = "0.1.0"
    app_env: str = "development"
    backend_host: str = "0.0.0.0"
    backend_port: int = 8000
    data_source_mode: DataSourceMode = DataSourceMode.MOCK
    topology_path: Path = REPO_ROOT / "config" / "city_grid.json"
    cors_origins: list[str] = Field(
        default_factory=lambda: [
            "http://localhost:5173",
            "http://127.0.0.1:5173",
            "http://localhost:3000",
        ]
    )

    # Adaptive signal & safety transition defaults
    default_cycle_sec: int = 70
    min_green_sec: int = 15
    max_green_sec: int = 45
    yellow_sec: float = 3.0
    all_red_sec: float = 2.0
    pedestrian_clearance_sec: float = 4.0
    preemption_hold_sec: float = 45.0
    signal_tick_interval_sec: float = 0.5
    ema_alpha: float = 0.4

    # CV emergency sighting validation & deduplication defaults
    emergency_min_confidence: float = 0.65
    emergency_max_sighting_age_sec: float = 30.0
    emergency_max_future_skew_sec: float = 60.0
    emergency_untracked_cooldown_sec: float = 10.0


@lru_cache
def get_settings() -> Settings:
    """Return cached application settings instance."""
    return Settings()


def load_topology(topology_path: Path | None = None) -> CityTopology:
    """Load and validate the canonical city grid topology JSON."""
    path = topology_path or get_settings().topology_path
    data = json.loads(path.read_text(encoding="utf-8"))
    return CityTopology.model_validate(data)
