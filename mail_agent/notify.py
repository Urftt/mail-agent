"""Pluggable notifications. NtfyNotifier when NTFY_TOPIC is set, console otherwise."""

from __future__ import annotations

from typing import Protocol

import httpx

from .config import Config


class Notifier(Protocol):
    def send(self, title: str, message: str, priority: str = "default") -> None: ...


class ConsoleNotifier:
    def send(self, title: str, message: str, priority: str = "default") -> None:
        print(f"  🔔 [{priority}] {title} — {message}")


class NtfyNotifier:
    def __init__(self, url: str, topic: str, token: str = ""):
        self._endpoint = f"{url.rstrip('/')}/{topic}"
        self._token = token

    def send(self, title: str, message: str, priority: str = "default") -> None:
        headers = {
            # ntfy headers must be latin-1; mail subjects often aren't.
            "Title": title.encode("utf-8").decode("latin-1"),
            "Priority": priority,
        }
        if self._token:
            headers["Authorization"] = f"Bearer {self._token}"
        try:
            httpx.post(self._endpoint, content=message.encode(), headers=headers, timeout=10)
        except httpx.HTTPError as e:
            print(f"  ⚠ ntfy notification failed: {e}")


def notifier_from_config(cfg: Config) -> Notifier:
    if cfg.ntfy_topic:
        return NtfyNotifier(cfg.ntfy_url, cfg.ntfy_topic, cfg.ntfy_token)
    return ConsoleNotifier()
