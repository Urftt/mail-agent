"""Configuration loaded from environment / .env file."""

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Runtime settings. Values come from the environment or a local .env file."""

    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    imap_host: str = "127.0.0.1"
    imap_port: int = 1143
    imap_username: str
    imap_password: str


def load_settings() -> Settings:
    """Load settings, raising a clear error if required values are missing."""
    return Settings()  # type: ignore[call-arg]
