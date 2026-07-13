from __future__ import annotations

import unittest
from unittest.mock import patch

from mail_agent.notifications import NtfyNotifier, TelegramNotifier, build_notifier


class FakeResponse:
    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, traceback):
        return None

    def read(self, limit=None):
        return b"ok"


class NotificationTests(unittest.TestCase):
    def test_ntfy_requires_https_outside_loopback(self) -> None:
        with self.assertRaisesRegex(ValueError, "HTTPS"):
            NtfyNotifier("http://ntfy.example/topic")
        with self.assertRaisesRegex(ValueError, "HTTPS"):
            NtfyNotifier("http://localhost.evil.example/topic")

    def test_ntfy_posts_minimal_notification(self) -> None:
        captured = {}

        def fake_urlopen(request, timeout):
            captured["url"] = request.full_url
            captured["body"] = request.data.decode("utf-8")
            captured["title"] = request.headers["Title"]
            return FakeResponse()

        notifier = NtfyNotifier("https://ntfy.example/topic")
        with patch("mail_agent.notifications.urlopen", side_effect=fake_urlopen):
            notifier.notify(title="Important mail", body="Sender and rationale")

        self.assertEqual(captured["url"], "https://ntfy.example/topic")
        self.assertEqual(captured["body"], "Sender and rationale")
        self.assertEqual(captured["title"], "Important mail")

    def test_telegram_posts_to_configured_chat(self) -> None:
        captured = {}

        def fake_urlopen(request, timeout):
            captured["url"] = request.full_url
            captured["body"] = request.data.decode("utf-8")
            return FakeResponse()

        notifier = TelegramNotifier("token", "chat-id")
        with patch("mail_agent.notifications.urlopen", side_effect=fake_urlopen):
            notifier.notify(title="Title", body="Body")

        self.assertTrue(captured["url"].endswith("/bottoken/sendMessage"))
        self.assertIn("chat_id=chat-id", captured["body"])
        self.assertIn("Title", captured["body"])

    def test_builder_fails_closed_when_credentials_are_missing(self) -> None:
        with self.assertRaisesRegex(ValueError, "required"):
            build_notifier(mode="telegram")
        with self.assertRaisesRegex(ValueError, "required"):
            build_notifier(mode="ntfy")


if __name__ == "__main__":
    unittest.main()
