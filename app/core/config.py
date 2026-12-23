from functools import lru_cache
from typing import Literal

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    ENV: Literal["dev", "prod"] = "dev"
    GIT_SHA: str = "dev"
    ALLOWED_ORIGINS: str = "http://localhost:8000,http://127.0.0.1:8000"

    DATABASE_URL: str = "sqlite:///./twiggy_genie.db"
    SECRET_KEY: str = "dev-secret-change-in-prod"

    LLM_BASE_URL: str = "https://api.openai.com/v1"
    LLM_MODEL: str = "gpt-4o-mini"
    LLM_API_KEY: str = ""
    LLM_PRICE_IN_PER_M: float = 0.15
    LLM_PRICE_OUT_PER_M: float = 0.60
    LLM_MAX_TOKENS: int = 2048
    GENIE_TRACE_PATH: str = "traces/genie_traces.jsonl"

    TIMEZONE: str = "Asia/Kolkata"
    ETA_SPEED_KMPH: float = 25.0
    ETA_HANDOVER_MIN: int = 0
    FROZEN_NOW: str | None = None
    SIM_SPEED: float = 1.0
    HIGH_VALUE_THRESHOLD: int = 2000
    CONFIRMATION_TTL_MIN: int = 10
    TOKEN_EXPIRES_AT: str = "2027-02-15"
    SEED_DEMO_PASSWORD: str = "twiggy-demo-123"

    @property
    def effective_frozen_now(self) -> str | None:
        if self.ENV == "prod":
            return None
        return self.FROZEN_NOW or None


@lru_cache
def get_settings() -> Settings:
    return Settings()
