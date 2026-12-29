from functools import lru_cache

from pydantic import Field, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    app_name: str = "Thanthrajnana Unified API"
    api_prefix: str = "/api/v1"
    database_url: str = "sqlite:///./thantrajnana.db"
    secret_key: str = "change-this-secret-before-production"
    access_token_expire_minutes: int = 1440

    frontend_url: str = "http://localhost:3000"
    student_frontend_url: str = "http://localhost:3003"
    teacher_frontend_url: str = "http://localhost:3001"
    cors_origins: str = "http://localhost:3000,http://127.0.0.1:3000,http://localhost:3001,http://127.0.0.1:3001,http://localhost:3002,http://127.0.0.1:3002,http://localhost:3003,http://127.0.0.1:3003"
    environment: str = "development"
    # Demo accounts with published passwords. Never created in production.
    seed_demo_data: bool = True

    # Licensing. New accounts start on a trial of this length; set to 0 to
    # issue perpetual licences instead (used for site-wide installs).
    trial_period_days: int = Field(default=14, ge=0, le=3650)
    license_purchase_url: str = "https://thantrajnana.com/pricing"

    arduino_cli_path: str = "arduino-cli"
    arduino_cli_timeout_seconds: int = Field(default=180, ge=10, le=900)
    enable_device_upload: bool = True
    # Unprivileged account that runs the compiler, so a sketch cannot read the
    # server's files or settings. Set by the Docker image; needs a root API process.
    arduino_compile_user: str | None = None

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore",
    )

    @property
    def is_production(self) -> bool:
        return self.environment.strip().lower() == "production"

    @property
    def demo_data_enabled(self) -> bool:
        return self.seed_demo_data and not self.is_production

    @model_validator(mode="after")
    def refuse_unsafe_production_settings(self):
        if not self.is_production:
            return self
        key = self.secret_key
        if len(key) < 32 or key.startswith(("change-this", "replace-with")):
            raise ValueError("Set SECRET_KEY to a random value of at least 32 characters in production.")
        if self.database_url.startswith("sqlite"):
            raise ValueError("Set DATABASE_URL to a PostgreSQL database in production.")
        return self

    @property
    def cors_origin_list(self) -> list[str]:
        values = [self.frontend_url, self.student_frontend_url, self.teacher_frontend_url]
        values.extend(item.strip() for item in self.cors_origins.split(","))
        return list(dict.fromkeys(item for item in values if item))


@lru_cache
def get_settings() -> Settings:
    return Settings()


settings = get_settings()
