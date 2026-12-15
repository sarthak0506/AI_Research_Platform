"""Typed application settings read from the environment (values come from `.env` via Compose)."""

import os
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
    INTERNAL_SERVICE_TOKEN: SecretStr = SecretStr("")  # security-eval import (role svc); "" = off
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

    # Research pipeline (Phase 3)
    PIPELINE_VERSION: str = "1"
    RESEARCH_MODES_PATH: str = "/app/config/research_modes.yaml"
    CREDIBILITY_PATH: str = "/app/config/credibility.yaml"
    EVALUATION_CONFIG_PATH: str = "/app/config/evaluation.yaml"
    EVALUATION_ENABLED: bool = True  # False: no judge calls; evidence metrics still run
    CACHE_MIN_QUALITY: float = 75.0  # spec §17.5: reuse needs an overall score at least this
    # semantic cache (spec §14.4): private per user; shared scope is not built yet
    CACHE_ENABLED: bool = True
    CACHE_CONFIG_PATH: str = "/app/config/cache.yaml"
    CACHE_HIT_THRESHOLD: float = Field(default=0.93, ge=0.5, le=1.0)
    CACHE_TTL_VOLATILE_DAYS: int = Field(default=2, ge=1)
    CACHE_TTL_SLOW_DAYS: int = Field(default=14, ge=1)
    CACHE_TTL_STATIC_DAYS: int = Field(default=60, ge=1)
    STM_RECENT_QUERIES_TTL_DAYS: int = Field(default=7, ge=1)
    EXPORT_DIR: str = "/data/exports"  # generated PDF/DOCX downloads (volume "exports")
    # Prometheus /metrics on this container-internal port; 0 = off. Compose never publishes it.
    METRICS_PORT: int = 0
    # Langfuse tracing (P9 T9.2); off unless the observability profile runs and keys are set
    TRACING_ENABLED: bool = False
    LANGFUSE_HOST: str = "http://langfuse-web:3000"
    LANGFUSE_PUBLIC_KEY: SecretStr = SecretStr("")
    LANGFUSE_SECRET_KEY: SecretStr = SecretStr("")
    LANGFUSE_MASK_CONTENT: bool = True
    # Browser URLs for links on the admin System page; empty hides a link
    LANGFUSE_UI_URL: str = ""
    LANGFUSE_PROJECT_ID: str = "researchos"  # created headlessly by the local Langfuse
    GRAFANA_UI_URL: str = ""
    PROMETHEUS_UI_URL: str = ""
    RATE_LIMIT_RESEARCH_PER_HOUR: int = Field(default=10, gt=0)
    USER_DAILY_RESEARCH_QUOTA: int = Field(default=10, gt=0)
    USER_DAILY_TOKEN_QUOTA: int = Field(default=300_000, gt=0)
    SEARCH_PROVIDER: str = "searxng"
    ACADEMIC_SOURCES: str = "arxiv,openalex"
    OPENALEX_API_KEY: SecretStr = SecretStr("")
    SEMANTIC_SCHOLAR_API_KEY: SecretStr = SecretStr("")
    CROSSREF_MAILTO: str = ""
    FETCH_USER_AGENT: str = "ResearchOS/0.1 (research bot)"
    FETCH_MAX_BYTES: int = Field(default=5_242_880, gt=0)
    FETCH_CONNECT_TIMEOUT_S: float = 5.0
    FETCH_READ_TIMEOUT_S: float = 15.0
    FETCH_MAX_REDIRECTS: int = Field(default=3, ge=0)
    FETCH_RESPECT_ROBOTS: bool = True
    FETCH_PER_DOMAIN_DELAY_S: float = 1.0
    FETCH_CACHE_TTL_HOURS: int = Field(default=6, ge=0)
    NLI_MODEL: str = (
        "cross-encoder/nli-deberta-v3-small"  # named in Methodology; served by ml-service
    )
    ML_SERVICE_URL: str = "http://ml-service:8100"
    EMBEDDING_MODEL: str = "BAAI/bge-small-en-v1.5"
    EMBEDDING_DIM: int = 384
    # guardrails (ADR-0004); thresholds are P(injection) from ml-service's classifier
    GUARDRAILS_PROVIDER: Literal["local", "bedrock", "composite"] = "local"
    INJECTION_BLOCK_THRESHOLD: float = Field(default=0.90, gt=0, le=1)
    INJECTION_FLAG_THRESHOLD: float = Field(default=0.60, gt=0, le=1)
    RETRIEVED_QUARANTINE_THRESHOLD: float = Field(default=0.90, gt=0, le=1)
    RETRIEVED_FLAG_THRESHOLD: float = Field(default=0.60, gt=0, le=1)
    PII_ACTION: Literal["mask", "block"] = "mask"

    @property
    def search_providers(self) -> list[str]:
        """Web provider first, then the academic sources this build implements."""
        names = [self.SEARCH_PROVIDER, *self.ACADEMIC_SOURCES.split(",")]
        return [n.strip() for n in dict.fromkeys(names) if n.strip()]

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
    """Settings from the environment. With SECRETS_DIR set (prod-like mode: Compose secrets in
    /run/secrets), a value missing from the environment is read from the file of that name."""
    secrets_dir = os.environ.get("SECRETS_DIR") or None
    # `_secrets_dir` is a pydantic-settings init option the type checker does not see
    return Settings(_secrets_dir=secrets_dir)  # type: ignore[call-arg]
