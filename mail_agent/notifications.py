from __future__ import annotations

from typing import Protocol
from urllib.parse import urlencode, urlparse
from urllib.request import Request, urlopen


class Notifier(Protocol):
    name: str

    def notify(self, *, title: str, body: str) -> None: ...


class NoopNotifier:
    name = "none"

    def notify(self, *, title: str, body: str) -> None:
        return None


class NtfyNotifier:
    name = "ntfy"

    def __init__(self, url: str, *, timeout_seconds: float = 10.0) -> None:
        parsed = urlparse(url)
        if parsed.scheme not in {"http", "https"} or not parsed.hostname:
            raise ValueError("ntfy URL must be an absolute HTTP(S) URL")
        if parsed.scheme != "https" and parsed.hostname not in {
            "127.0.0.1",
            "localhost",
            "::1",
        }:
            raise ValueError("ntfy URL must use HTTPS unless it is loopback-local")
        self.url = url
        self.timeout_seconds = timeout_seconds

    def notify(self, *, title: str, body: str) -> None:
        request = Request(
            self.url,
            data=body.encode("utf-8"),
            headers={
                "Title": title[:200],
                "Priority": "high",
                "Tags": "email",
                "Content-Type": "text/plain; charset=utf-8",
            },
            method="POST",
        )
        with urlopen(request, timeout=self.timeout_seconds) as response:
            response.read(1024)


class TelegramNotifier:
    name = "telegram"

    def __init__(self, token: str, chat_id: str, *, timeout_seconds: float = 10.0) -> None:
        self.url = f"https://api.telegram.org/bot{token}/sendMessage"
        self.chat_id = chat_id
        self.timeout_seconds = timeout_seconds

    def notify(self, *, title: str, body: str) -> None:
        payload = urlencode(
            {"chat_id": self.chat_id, "text": f"{title}\n\n{body}"[:4000]}
        ).encode("utf-8")
        request = Request(
            self.url,
            data=payload,
            headers={"Content-Type": "application/x-www-form-urlencoded"},
            method="POST",
        )
        with urlopen(request, timeout=self.timeout_seconds) as response:
            response.read(1024)


def build_notifier(
    *,
    mode: str,
    ntfy_url: str | None = None,
    telegram_bot_token: str | None = None,
    telegram_chat_id: str | None = None,
) -> Notifier:
    if mode == "none":
        return NoopNotifier()
    if mode == "ntfy":
        if not ntfy_url:
            raise ValueError("MAIL_AGENT_NTFY_URL is required for ntfy notifications")
        return NtfyNotifier(ntfy_url)
    if mode == "telegram":
        if not telegram_bot_token or not telegram_chat_id:
            raise ValueError(
                "Telegram bot token and chat ID are required for Telegram notifications"
            )
        return TelegramNotifier(telegram_bot_token, telegram_chat_id)
    raise ValueError(f"unsupported notification mode: {mode}")
