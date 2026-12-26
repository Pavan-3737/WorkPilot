
from functools import lru_cache
from pathlib import Path

from pydantic import Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict
from sqlalchemy.engine import URL


PROJECT_ROOT = Path(__file__).resolve().parents[3]


class Settings(BaseSettings):
    app_name: str = "WorkPilot"
    app_version: str = "3.0.0"
    environment: str = "development"

    db_host: str = "localhost"
    db_port: int = 5432
    db_name: str = "workpilot_v3"
    db_user: str = "postgres"
    db_password: SecretStr

    jwt_secret_key: SecretStr
    resend_api_key: SecretStr | None = None
    quotation_scheduler_secret: SecretStr | None = None
    email_from: str | None = None
    app_base_url: str = "http://localhost:8000"
    email_verification_expire_minutes: int = Field(default=30, ge=5, le=1440)
    password_reset_expire_minutes: int = Field(default=30, ge=5, le=1440)
    access_token_expire_minutes: int = Field(
        default=30,
        ge=5,
        le=1440,
    )

    customer_session_expire_days: int = Field(default=30, ge=1, le=90)

    model_config = SettingsConfigDict(
        env_file=PROJECT_ROOT / ".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    def get_database_url(self) -> URL:
        return URL.create(
            drivername="postgresql+psycopg",
            username=self.db_user,
            password=self.db_password.get_secret_value(),
            host=self.db_host,
            port=self.db_port,
            database=self.db_name,
        )


@lru_cache
def get_settings() -> Settings:
    return Settings()

