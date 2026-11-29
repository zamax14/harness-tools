from functools import lru_cache

from pydantic import PostgresDsn, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Read once from env vars (prefix APP_) and an optional .env file."""

    model_config = SettingsConfigDict(env_prefix="APP_", env_file=".env", extra="ignore")

    database_url: PostgresDsn = PostgresDsn("postgresql+psycopg://app:app@localhost:5432/app")
    jwt_secret: SecretStr = SecretStr("change-me")
    cors_origins: list[str] = []
    debug: bool = False


@lru_cache
def get_settings() -> Settings:
    return Settings()
