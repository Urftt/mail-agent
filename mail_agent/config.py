"""Environment-driven configuration. All secrets live in .env, never in code."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv


@dataclass(frozen=True)
class Config:
    imap_host: str
    imap_port: int
    imap_username: str
    imap_password: str
    ollama_url: str
    ollama_model: str
    db_path: Path
    ntfy_url: str
    ntfy_topic: str
    ntfy_token: str

    @classmethod
    def from_env(cls, dotenv_path: str | None = None) -> Config:
        load_dotenv(dotenv_path)
        missing = [k for k in ("IMAP_HOST", "IMAP_PORT", "IMAP_USERNAME", "IMAP_PASSWORD") if not os.getenv(k)]
        if missing:
            raise SystemExit(
                f"Missing required env vars: {', '.join(missing)}. "
                "Copy .env.example to .env and fill in your Bridge credentials."
            )
        return cls(
            imap_host=os.environ["IMAP_HOST"],
            imap_port=int(os.environ["IMAP_PORT"]),
            imap_username=os.environ["IMAP_USERNAME"],
            imap_password=os.environ["IMAP_PASSWORD"],
            ollama_url=os.getenv("OLLAMA_URL", "http://localhost:11434"),
            ollama_model=os.getenv("OLLAMA_MODEL", "gemma4:e4b-it-qat"),
            db_path=Path(os.getenv("DB_PATH", "data/agent.db")),
            ntfy_url=os.getenv("NTFY_URL", "https://ntfy.sh"),
            ntfy_topic=os.getenv("NTFY_TOPIC", ""),
            ntfy_token=os.getenv("NTFY_TOKEN", ""),
        )
