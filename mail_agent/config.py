from __future__ import annotations

import json
import os
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlparse


def load_env_file(path: Path = Path(".env")) -> None:
    """Load a small dotenv subset without executing shell syntax.

    Existing environment variables always win. The parser intentionally avoids
    interpolation so generated Bridge passwords are handled as literal strings.
    """

    if not path.is_file():
        return
    for raw_line in path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] == '"':
            try:
                value = json.loads(value)
            except json.JSONDecodeError as exc:
                raise ValueError(f"invalid quoted value for {key}") from exc
        elif len(value) >= 2 and value[0] == value[-1] == "'":
            value = value[1:-1]
        if key:
            os.environ.setdefault(key, value)


def _bool(name: str, default: bool) -> bool:
    raw = os.getenv(name)
    if raw is None:
        return default
    normalized = raw.strip().casefold()
    if normalized in {"1", "true", "yes", "on"}:
        return True
    if normalized in {"0", "false", "no", "off"}:
        return False
    raise ValueError(f"{name} must be a boolean")


def _float(name: str, default: float) -> float:
    raw = os.getenv(name)
    return default if raw is None else float(raw)


def _int(name: str, default: int) -> int:
    raw = os.getenv(name)
    return default if raw is None else int(raw)


def _optional(name: str) -> str | None:
    value = os.getenv(name, "").strip()
    return value or None


def validate_http_endpoint(name: str, value: str) -> None:
    parsed = urlparse(value)
    if parsed.scheme not in {"http", "https"} or not parsed.hostname:
        raise ValueError(f"{name} must be an absolute HTTP(S) URL")
    loopback_hosts = {"127.0.0.1", "localhost", "::1"}
    if parsed.scheme != "https" and parsed.hostname not in loopback_hosts:
        raise ValueError(f"{name} must use HTTPS unless it is loopback-local")


@dataclass(frozen=True, slots=True)
class Settings:
    db_path: str
    imap_host: str
    imap_port: int
    imap_security: str
    imap_verify_tls: bool
    imap_user: str | None
    imap_password: str | None
    imap_mailbox: str
    max_message_bytes: int
    classifier: str
    ollama_url: str
    ollama_model: str
    ollama_timeout_seconds: float
    dry_run: bool
    allowed_destinations: frozenset[str]
    important_threshold: float
    route_threshold: float
    trash_spam: bool
    trash_destination: str
    notification_mode: str
    ntfy_url: str | None
    telegram_bot_token: str | None
    telegram_chat_id: str | None

    @classmethod
    def from_env(cls, *, env_file: Path = Path(".env")) -> "Settings":
        load_env_file(env_file)
        destinations = frozenset(
            item.strip()
            for item in os.getenv("MAIL_AGENT_ALLOWED_DESTINATIONS", "").split(",")
            if item.strip()
        )
        settings = cls(
            db_path=os.getenv("MAIL_AGENT_DB_PATH", "data/mail-agent.sqlite3"),
            imap_host=os.getenv("MAIL_AGENT_IMAP_HOST", "127.0.0.1"),
            imap_port=_int("MAIL_AGENT_IMAP_PORT", 1143),
            imap_security=os.getenv("MAIL_AGENT_IMAP_SECURITY", "starttls").casefold(),
            imap_verify_tls=_bool("MAIL_AGENT_IMAP_VERIFY_TLS", False),
            imap_user=_optional("MAIL_AGENT_IMAP_USER"),
            imap_password=_optional("MAIL_AGENT_IMAP_PASSWORD"),
            imap_mailbox=os.getenv("MAIL_AGENT_IMAP_MAILBOX", "INBOX"),
            max_message_bytes=_int("MAIL_AGENT_MAX_MESSAGE_BYTES", 1_000_000),
            classifier=os.getenv("MAIL_AGENT_CLASSIFIER", "heuristic").casefold(),
            ollama_url=os.getenv("MAIL_AGENT_OLLAMA_URL", "http://127.0.0.1:11434"),
            ollama_model=os.getenv("MAIL_AGENT_OLLAMA_MODEL", "gemma4:e4b-it-qat"),
            ollama_timeout_seconds=_float("MAIL_AGENT_OLLAMA_TIMEOUT_SECONDS", 90.0),
            dry_run=_bool("MAIL_AGENT_DRY_RUN", True),
            allowed_destinations=destinations,
            important_threshold=_float("MAIL_AGENT_IMPORTANT_THRESHOLD", 0.78),
            route_threshold=_float("MAIL_AGENT_ROUTE_THRESHOLD", 0.85),
            trash_spam=_bool("MAIL_AGENT_TRASH_SPAM", False),
            trash_destination=os.getenv("MAIL_AGENT_TRASH_DESTINATION", "Trash"),
            notification_mode=os.getenv("MAIL_AGENT_NOTIFICATION_MODE", "none").casefold(),
            ntfy_url=_optional("MAIL_AGENT_NTFY_URL"),
            telegram_bot_token=_optional("MAIL_AGENT_TELEGRAM_BOT_TOKEN"),
            telegram_chat_id=_optional("MAIL_AGENT_TELEGRAM_CHAT_ID"),
        )
        settings.validate()
        return settings

    def validate(self) -> None:
        if self.imap_security not in {"plain", "starttls", "ssl"}:
            raise ValueError("MAIL_AGENT_IMAP_SECURITY must be plain, starttls, or ssl")
        if self.classifier not in {"heuristic", "ollama"}:
            raise ValueError("MAIL_AGENT_CLASSIFIER must be heuristic or ollama")
        if self.notification_mode not in {"none", "ntfy", "telegram"}:
            raise ValueError("MAIL_AGENT_NOTIFICATION_MODE must be none, ntfy, or telegram")
        if not 0.0 <= self.important_threshold <= 1.0:
            raise ValueError("MAIL_AGENT_IMPORTANT_THRESHOLD must be between 0 and 1")
        if not 0.0 <= self.route_threshold <= 1.0:
            raise ValueError("MAIL_AGENT_ROUTE_THRESHOLD must be between 0 and 1")
        if self.max_message_bytes < 16_384:
            raise ValueError("MAIL_AGENT_MAX_MESSAGE_BYTES must be at least 16384")
        validate_http_endpoint("MAIL_AGENT_OLLAMA_URL", self.ollama_url)

    def require_imap_credentials(self) -> tuple[str, str]:
        if not self.imap_user or not self.imap_password:
            raise ValueError(
                "Bridge IMAP credentials are missing. Copy .env.example to .env "
                "and enter the generated username/password shown by Proton Bridge."
            )
        return self.imap_user, self.imap_password
