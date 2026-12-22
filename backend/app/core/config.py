from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_prefix="ORBIT_", extra="ignore")

    app_name: str = "Orbit"
    database_url: str = "sqlite:///./orbit.db"
    jwt_secret: str = "orbit-dev-secret-change-me-please-0123456789"
    jwt_algorithm: str = "HS256"
    access_token_minutes: int = 60 * 24
    fernet_secret: str = "orbit-dev-fernet-secret-change-me-0123456789"
    sim_autostart: bool = True
    sim_tick_seconds: float = 1.0
    seed_demo: bool = True
    cors_origins: str = "*"
    frontend_dist: str = ""
    llm_timeout_seconds: float = 45.0
    llm_max_retries: int = 1
    llm_retry_backoff_seconds: float = 0.5


@lru_cache
def get_settings() -> Settings:
    return Settings()
