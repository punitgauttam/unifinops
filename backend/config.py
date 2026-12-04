"""Application settings from environment variables (never from committed secrets)."""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict

REPO_ROOT = Path(__file__).resolve().parent.parent


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    app_env: str = "local"
    log_level: str = "INFO"
    database_url: str = "postgresql+psycopg://unifinops:unifinops_dev@127.0.0.1:5432/unifinops"
    synthetic_data_dir: Path = REPO_ROOT / "data" / "synthetic"
    policy_config_path: Path = REPO_ROOT / "config" / "policy_thresholds.yaml"
    document_storage_path: Path = REPO_ROOT / "data" / "uploads"


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()
