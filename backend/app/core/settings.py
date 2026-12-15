"""Typed application settings read from the environment (values come from `.env` via Compose)."""

from functools import lru_cache
from typing import Literal

from pydantic import Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(extra="ignore", case_sensitive=True)

    APP_ENV: Literal["dev", "test", "prod_like", "security_eval"] = "dev"
    APP_NAME: str = "ResearchOS"
    LOG_LEVEL: str = "INFO"
    LOG_FORMAT: Literal["json", "console"] = "json"
    API_DOCS_ENABLED: bool = True
    CORS_ALLOWED_ORIGINS: str = ""

    JWT_SECRET: SecretStr = SecretStr("")
    JWT_ALGORITHM: Literal["HS256", "HS384", "HS512"] = "HS256"
    JWT_ACCESS_TTL_MINUTES: int = Field(default=15, gt=0)
    JWT_REFRESH_TTL_DAYS: int = Field(default=7, gt=0)
    REGISTRATION_ENABLED: bool = True
    INITIAL_ADMIN_EMAIL: str = ""
    INITIAL_ADMIN_PASSWORD: SecretStr = SecretStr("")

    LOGIN_MAX_FAILURES: int = 5
    LOGIN_LOCKOUT_MINUTES: int = 15
    RATE_LIMIT_REQUESTS_PER_MINUTE: int = 60
    RATE_LIMIT_AUTH_PER_MINUTE: int = 10

    WORKER_CONCURRENCY: int = Field(default=1, ge=1)
    JOB_STREAM: str = "jobs:research"
    JOB_CONSUMER_GROUP: str = "workers"
    JOB_HEARTBEAT_SECONDS: int = Field(default=30, gt=0)
    JOB_CLAIM_IDLE_SECONDS: int = Field(default=120, gt=0)
    JOB_MAX_DELIVERIES: int = Field(default=3, ge=1)

    POSTGRES_HOST: str = "postgres"
    POSTGRES_PORT: int = 5432
    POSTGRES_DB: str = "researchos"
    POSTGRES_APP_PASSWORD: SecretStr = SecretStr("")
    POSTGRES_MIGRATOR_PASSWORD: SecretStr = SecretStr("")
    DB_POOL_SIZE: int = 10
    DB_POOL_MAX_OVERFLOW: int = 5

    VALKEY_HOST: str = "valkey"
    VALKEY_PORT: int = 6379
    VALKEY_PASSWORD: SecretStr = SecretStr("")
    VALKEY_DB_APP: int = 0

    GATEWAY_BASE_URL: str = "http://gateway:8080/v1"
    GATEWAY_API_KEY: SecretStr = SecretStr("")
    LLM_CONFIG_PATH: str = "/app/config/llm.yaml"
    SEARXNG_URL: str = "http://searxng:8080"

    def require(self, *names: str) -> None:
        """Fail fast at startup when a required secret is empty."""
        missing = [n for n in names if not getattr(self, n).get_secret_value()]
        if missing:
            raise RuntimeError("missing required settings: " + ", ".join(missing))

    @property
    def cors_origins(self) -> list[str]:
        return [o.strip() for o in self.CORS_ALLOWED_ORIGINS.split(",") if o.strip()]

    @property
    def secure_cookies(self) -> bool:
        return self.APP_ENV not in ("dev", "test")

    def database_url(self, role: Literal["app_rw", "app_migrator"] = "app_rw") -> str:
        secret = self.POSTGRES_APP_PASSWORD if role == "app_rw" else self.POSTGRES_MIGRATOR_PASSWORD
        password = secret.get_secret_value()
        return (
            f"postgresql+psycopg://{role}:{password}@{self.POSTGRES_HOST}:{self.POSTGRES_PORT}"
            f"/{self.POSTGRES_DB}"
        )


@lru_cache
def get_settings() -> Settings:
    return Settings()
