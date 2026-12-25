"""Application settings loaded from environment variables."""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import List

from pydantic_settings import BaseSettings, SettingsConfigDict

PROJECT_ROOT = Path(__file__).resolve().parent.parent


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=str(PROJECT_ROOT / ".env"),
        env_file_encoding="utf-8",
        extra="ignore",
    )

    app_name: str = "Dellivery NDR Rescue"
    app_version: str = "1.0.0"

    # TMS sandbox configuration
    tms_base_url: str = "https://d2fx6o52qv8n2b.cloudfront.net"
    tms_api_key: str = ""
    tms_rate_limit_rpm: int = 28
    tms_max_retries: int = 3
    tms_timeout_seconds: float = 12.0
    pincode_cache_ttl_seconds: int = 86400

    # Database configuration
    database_url: str = f"sqlite:///{(PROJECT_ROOT / 'ndr_rescue.db').as_posix()}"

    # LLM configuration
    gemini_api_key: str = ""
    gemini_model: str = "gemini-2.5-flash"
    groq_api_key: str = ""
    groq_model: str = "llama-3.3-70b-versatile"

    # Evaluation hooks flag
    enable_eval_hooks: bool = True

    # CORS / Frontend
    frontend_url: str = "http://localhost:5173"
    cors_origins: str = "http://localhost:5173,http://127.0.0.1:5173"

    # Business metrics
    rto_cost_inr: float = 175.0
    ops_support_contact: str = "support@dellivery.in"

    # Optional Twilio voice escalation
    twilio_account_sid: str = ""
    twilio_auth_token: str = ""
    twilio_from_number: str = ""
    voice_escalation_enabled: bool = False

    # Seed behavior
    auto_seed_on_startup: bool = True

    @property
    def normalized_database_url(self) -> str:
        url = self.database_url.strip()
        if url.startswith("postgres://"):
            return "postgresql://" + url[len("postgres://") :]
        return url

    @property
    def cors_origin_list(self) -> List[str]:
        origins = [o.strip() for o in self.cors_origins.split(",") if o.strip()]
        if self.frontend_url and self.frontend_url not in origins:
            origins.append(self.frontend_url.strip())
        return origins


@lru_cache
def get_settings() -> Settings:
    return Settings()
