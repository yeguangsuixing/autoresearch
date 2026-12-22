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
    # 真实 Agent 角色调用：新建/修改项目对话、新建目标、协调者派发、实验 Agent 回报
    llm_agents_enabled: bool = True
    # 模拟线程里的模型调用（派发任务书、实验回报）超时上限，避免卡住调度
    llm_sim_timeout_seconds: float = 20.0
    # 上下文预算：模型窗口估计值、自动压缩触发比例、压缩后保留的最近消息条数
    llm_context_tokens: int = 32000
    llm_compact_ratio: float = 0.75
    llm_compact_keep_messages: int = 8


@lru_cache
def get_settings() -> Settings:
    return Settings()
