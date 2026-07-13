from __future__ import annotations

import unittest
from email.message import EmailMessage
from unittest.mock import patch

from mail_agent.bridge import ProtonBridgeClient


def raw_message(subject: str) -> bytes:
    message = EmailMessage()
    message["From"] = "Sender <sender@example.com>"
    message["To"] = "owner@example.net"
    message["Subject"] = subject
    message.set_content("Body")
    return message.as_bytes()


class FakeIMAP:
    def __init__(self, *args, **kwargs) -> None:
        self.calls: list[tuple] = []
        self.move_status = "OK"

    def starttls(self, *, ssl_context):
        self.calls.append(("starttls", ssl_context.verify_mode))
        return "OK", []

    def login(self, username, password):
        self.calls.append(("login", username, password))
        return "OK", []

    def logout(self):
        self.calls.append(("logout",))
        return "BYE", []

    def list(self):
        return "OK", [b'(\\HasNoChildren) "/" "INBOX"']

    def select(self, mailbox, readonly=False):
        self.calls.append(("select", mailbox, readonly))
        return "OK", [b"2"]

    def uid(self, command, *args):
        self.calls.append(("uid", command, *args))
        if command == "SEARCH":
            return "OK", [b"1 2"]
        if command == "FETCH":
            uid = args[0]
            return "OK", [(f"{uid} FETCH".encode(), raw_message(f"Message {uid}")), b")"]
        if command == "MOVE":
            return self.move_status, []
        if command in {"COPY", "STORE"}:
            return "OK", []
        raise AssertionError(f"unexpected UID command {command}")

    def expunge(self):
        self.calls.append(("expunge",))
        return "OK", []


class ProtonBridgeClientTests(unittest.TestCase):
    def test_insecure_tls_is_restricted_to_loopback(self) -> None:
        with self.assertRaisesRegex(ValueError, "loopback"):
            ProtonBridgeClient(
                host="bridge.example.com",
                port=1143,
                username="user",
                password="pass",
                verify_tls=False,
            )

    def test_connect_uses_starttls_and_generated_credentials(self) -> None:
        fake = FakeIMAP()
        with patch("mail_agent.bridge.imaplib.IMAP4", return_value=fake):
            client = ProtonBridgeClient(
                host="127.0.0.1",
                port=1143,
                username="bridge-user",
                password="bridge-pass",
            ).connect()
            client.close()

        self.assertEqual(fake.calls[0][0], "starttls")
        self.assertIn(("login", "bridge-user", "bridge-pass"), fake.calls)
        self.assertEqual(fake.calls[-1], ("logout",))

    def test_fetch_unseen_uses_readonly_bounded_peek_and_oldest_first(self) -> None:
        fake = FakeIMAP()
        client = ProtonBridgeClient(
            host="127.0.0.1",
            port=1143,
            username="user",
            password="pass",
        )
        client._imap = fake

        messages = client.fetch_unseen(limit=1)

        self.assertEqual([item.uid for item in messages], ["1"])
        self.assertEqual(messages[0].subject, "Message 1")
        self.assertIn(("select", '"INBOX"', True), fake.calls)
        self.assertIn(
            ("uid", "FETCH", "1", "(BODY.PEEK[]<0.1000000>)"), fake.calls
        )

    def test_move_prefers_imap_move(self) -> None:
        fake = FakeIMAP()
        client = ProtonBridgeClient(
            host="127.0.0.1", port=1143, username="user", password="pass"
        )
        client._imap = fake

        client.move_message("2", "Marketing")

        self.assertIn(("uid", "MOVE", "2", '"Marketing"'), fake.calls)
        self.assertFalse(any(call[0] == "expunge" for call in fake.calls))

    def test_move_refuses_unsafe_copy_expunge_fallback(self) -> None:
        fake = FakeIMAP()
        fake.move_status = "BAD"
        client = ProtonBridgeClient(
            host="127.0.0.1", port=1143, username="user", password="pass"
        )
        client._imap = fake

        with self.assertRaisesRegex(RuntimeError, "unsafe COPY/EXPUNGE"):
            client.move_message("2", "Marketing")

        self.assertFalse(
            any(
                call[1] in {"COPY", "STORE"}
                for call in fake.calls
                if call[0] == "uid"
            )
        )
        self.assertFalse(any(call[0] == "expunge" for call in fake.calls))

    def test_rejects_invalid_uid_and_mailbox_controls(self) -> None:
        fake = FakeIMAP()
        client = ProtonBridgeClient(
            host="127.0.0.1", port=1143, username="user", password="pass"
        )
        client._imap = fake

        with self.assertRaisesRegex(ValueError, "decimal"):
            client.fetch_messages(["1 CRLF"])
        with self.assertRaisesRegex(ValueError, "control"):
            client.move_message("2", "Bad\r\nMailbox")


if __name__ == "__main__":
    unittest.main()
